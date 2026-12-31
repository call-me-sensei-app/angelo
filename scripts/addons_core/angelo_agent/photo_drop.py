# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A photo dropped on the 3D view from Finder or Explorer (1.0.8): Angelo's drop card, and what each choice does.

Contract: doc/angelo/photo_drop.rst. Blender's file drop (``WM_OT_drop_import_file``) runs the one file handler whose
``poll_drop`` takes the 3D view: ``ANGELO_FH_photo_drop`` for every image Blender reads, in a perspective or
orthographic view (a camera view keeps Blender's camera background drop). Blender's own image handler there
(``VIEW3D_FH_empty_image``, a stock two-item menu) is set aside while Angelo is enabled: its job is the card's **Add as
a picture**, movies keep it (``ANGELO_FH_movie_empty``), and disabling Angelo gives it back.

The card (``photo_drop_card``) stands at the drop point. Its choices (Make a 3D model through ``studio_ops`` and
``photo_drop_jobs``; Use as a reference; Use as a material and Add as a picture through ``media_place``; Use as decals
through ``decal_picture_ops.place_dropped``) reuse what Media Studio's drops already do, each one Undo step; the
contract lists what each does.

The chat bar's + menu offers the same card for a picked file (**Photo to 3D model…**), standing at the 3D cursor.
"""

import contextlib
import functools
import hashlib
from pathlib import Path

import bpy
from bpy.props import CollectionProperty, StringProperty
from bpy.types import FileHandler, Operator, OperatorFileListElement

from . import connection_access, photo_drop_choices as choices
from .studio_state import error_text
from .ui_text import n_

MENU_LABEL = n_("Photo to 3D model…")
MENU_WHY = n_("Pick a photo: Angelo makes it a 3D model where you are working")
PREVIEW_SIZE = 256
UNDO_MATERIAL, UNDO_PBR, UNDO_PICTURE = n_("Photo as material"), n_("Photo to PBR material"), n_("Photo as picture")
_last_model = []   # The last photo drop's model key: the next card offers it first after Media Studio's choice.
_stock = None      # Blender's VIEW3D_FH_empty_image while Angelo stands in for it.


def _movie_extensions(): return ";".join(sorted(set(bpy.path.extensions_movie) - set(bpy.path.extensions_image)))
def _image_extensions(): return ";".join(sorted(bpy.path.extensions_image))


def _view_takes_drop(context):
    space = context.space_data
    return bool(space and space.type == 'VIEW_3D' and space.region_3d
                and space.region_3d.view_perspective in {'PERSP', 'ORTHO'})


class ANGELO_FH_photo_drop(FileHandler):
    bl_idname = "ANGELO_FH_photo_drop"
    bl_label = "Angelo Photo Drop"
    bl_import_operator = "angelo.photo_drop"
    bl_file_extensions = _image_extensions()

    @classmethod
    def poll_drop(cls, context):
        return _view_takes_drop(context)


# Blender's own 3D view drop for movies (an image empty playing it), unchanged while Angelo takes images.
class ANGELO_FH_movie_empty(FileHandler):
    bl_idname = "ANGELO_FH_movie_empty"
    bl_label = "Add empty image"
    bl_import_operator = "OBJECT_OT_empty_image_add"
    bl_file_extensions = _movie_extensions()

    @classmethod
    def poll_drop(cls, context):
        return _view_takes_drop(context)


class ANGELO_OT_photo_drop(Operator):
    bl_idname = "angelo.photo_drop"
    bl_label = "Photo to 3D Model"
    bl_description = ("Choose what a photo becomes: a 3D model, chat reference, material, 5-map PBR material, decals "
                      "or picture in the scene")
    bl_options = {'INTERNAL'}   # The card's choices make their own Undo steps; opening it changes nothing.

    filepath: StringProperty(subtype='FILE_PATH', options={'SKIP_SAVE'})
    directory: StringProperty(subtype='DIR_PATH', options={'SKIP_SAVE'})
    files: CollectionProperty(type=OperatorFileListElement, options={'SKIP_SAVE'})
    filter_glob: StringProperty(default="*.png;*.jpg;*.jpeg;*.webp", options={'HIDDEN', 'SKIP_SAVE'})

    def _paths(self):
        return [str(Path(self.directory) / item.name) for item in self.files if item.name] or (
            [self.filepath] if self.filepath else [])

    def invoke(self, context, event):
        paths = self._paths()
        if not paths:   # The + menu: pick a file first.
            context.window_manager.fileselect_add(self)
            return {'RUNNING_MODAL'}
        return self._open(context, paths, event)

    def execute(self, context):
        paths = self._paths()
        if not paths:
            return {'CANCELLED'}
        return self._open(context, paths, None)

    def _open(self, context, paths, event):
        try:
            open_card(context, paths, event)
        except (OSError, ValueError, RuntimeError) as error:
            self.report({'ERROR'}, error_text(error))
            return {'CANCELLED'}
        return {'FINISHED'}


def open_card(context, paths, event):
    """The card for ``paths`` over the 3D view dropped on (``event``), or for a picked file over the window's
    largest 3D view at the 3D cursor."""
    from bpy_extras import view3d_utils
    from . import card_host, card_scene, launch_view, live_windows, media_place as place
    from .photo_drop_card import PhotoDropCard
    window = context.window
    scope = card_scene.resolve(context)   # The scene its 3D view draws; a drop's point is picked from what that view
    layer = scope.view_layer()            # shows, so it must show this layer too (Refused: a ValueError, reported).
    if event is not None:
        launch_view.require(window, layer)
    else:   # A picked file stands at the 3D cursor: no ray cast, its scene's window is enough.
        scope.shown_in(window)
    area = context.area
    if event is None or area is None or area.type != 'VIEW_3D':
        areas = [a for a in live_windows.areas(window) if a.type == 'VIEW_3D']
        area = max(areas, key=lambda a: a.width * a.height, default=None)
    region = _window_region(area, event)
    if area is None or region is None:
        raise RuntimeError(n_("Open a 3D view to place the photo"))
    path = Path(paths[0])
    if not path.is_file():
        raise ValueError(n_("Drop a photo file, not a folder"))
    rv3d = region.data
    shown_in = next(r for r in area.regions if r.type == 'WINDOW')   # The one region card_host draws and hit-tests.
    with context.temp_override(window=window, area=area, region=region), \
            context.temp_override(scene=scope.scene, view_layer=layer):
        if event is not None:
            point, across, rotation, hit = place.view3d_hit(bpy.context, event)
            spot = (event.mouse_x - region.x, event.mouse_y - region.y)
        else:   # A picked file: at the 3D cursor, on the active object when it is selected.
            point, across, rotation, _hit = place.view3d_hit(bpy.context, None)
            active = scope.active()   # The resolved scene's, never a window override's own view layer's.
            hit = active if active is not None and active.select_get(view_layer=scope.view_layer()) else None
            spot = view3d_utils.location_3d_to_region_2d(region, rv3d, point) or (region.width / 2, region.height / 2)
    if rotation is None:
        rotation = rv3d.view_rotation.to_euler()
    if region.session_uid != shown_in.session_uid:   # Quad View: the card stands in the first quadrant, unmarked.
        spot = None
    scope.take([hit])
    drop = Drop(path, window, area, region, scope.scene, point, across, rotation, hit, paths, layer=layer)
    preview = Preview(path)
    card = PhotoDropCard(facts(path, hit, paths, scene=scope.scene), tuple(spot) if spot is not None else None, drop.run, len(paths),
                         area.session_uid, preview.painter, preview.release, busy=_chat_busy,
                         scope_of=connection_access.scope_of)   # The key its model row shows (start_job checks it).
    card_host.request(card, scope=scope)
    card_host.pump(lambda: True)
    if card_host.active_card() is not card:   # Behind a dialog that must be answered first: never later, elsewhere.
        card_host.withdraw(card.kind)
        raise RuntimeError(n_("Finish what is on screen, then drop the photo again"))
    return card


def _chat_busy():
    from . import ui
    return bool(ui.get_controller().busy)


def _window_region(area, event):
    """The 3D view's main region under the pointer (one of four in Quad View), else its largest."""
    regions = [r for r in area.regions if r.type == 'WINDOW'] if area else []
    if event is not None:
        x, y = event.mouse_x, event.mouse_y
        under = next((r for r in regions if r.x <= x < r.x + r.width and r.y <= y < r.y + r.height), None)
        if under is not None:
            return under
    return max(regions, key=lambda r: r.width * r.height, default=None)


def _target(obj):
    """The object's name when it can take a picture material (``media_place.apply_picture_materials``), else ""."""
    usable = (obj is not None and obj.type == 'MESH' and obj.library is None and obj.data is not None
              and obj.data.library is None)
    return obj.name if usable else ""


def photo_type(path):
    """The file's MIME type when the chat takes it (PNG, JPEG or WebP, by its bytes), else ""."""
    from .references import MIME, image_type
    try:
        with open(path, "rb") as handle:
            return MIME[image_type(handle.read(16))]
    except (OSError, ValueError):
        return ""


def _decal_target(obj):
    """The mesh a decal dropped on ``obj`` sits on (a decal's host), or ""."""
    if obj is not None and getattr(obj, "angelo_decal", None) is not None and obj.angelo_decal.is_decal:
        obj = obj.angelo_decal.host
    return obj.name if obj is not None and obj.type == 'MESH' else ""


def _decal_pictures(paths):
    from .decal_sources import EXTENSIONS
    return bool(paths) and all(Path(p).suffix.lower() in EXTENSIONS for p in paths)


def _pose_armature(obj, scene=None):
    """Find the rigged character armature for ``obj`` (direct ARMATURE, Armature modifier, or parent), else None."""
    if obj is not None:
        if obj.type == 'ARMATURE':
            return obj
        if obj.type == 'MESH':
            for mod in getattr(obj, "modifiers", ()):
                if mod.type == 'ARMATURE' and getattr(mod, "object", None) is not None:
                    return mod.object
            if getattr(obj, "parent", None) is not None and obj.parent.type == 'ARMATURE':
                return obj.parent
    if scene is not None:
        act = getattr(bpy.context, "active_object", None)
        if act is not None and act != obj:
            return _pose_armature(act, scene=None)
    return None


def facts(path, obj, paths=(), scene=None):
    from . import studio, ui
    from .studio_generation import MODEL_REFERENCE_MIMES
    from .studio_state import model_options
    models = model_options("3D", ui.generation_connections(), ui.generation_health())
    preferred = [_studio_choice(studio)] + list(_last_model)
    mime = photo_type(path)
    p_arm = _pose_armature(obj, scene=scene)
    return choices.Facts(name=Path(path).name, model_photo=mime in MODEL_REFERENCE_MIMES, chat_photo=bool(mime),
                         models=models, model=choices.choose(models, [k for k in preferred if k]),
                         chat_busy=_chat_busy(), target=_target(obj), decal_target=_decal_target(obj),
                         decal_photo=_decal_pictures(paths or [path]), several=len(paths) > 1,
                         pose_target=(p_arm.name if p_arm is not None else ""))


def _studio_choice(studio):
    """Media Studio's chosen 3D model in any open Studio, as a ``choices.key``."""
    for state in list(studio._views.values()):
        chosen = (state.get("models") or {}).get("3D")
        if chosen:
            return "%s|%s" % tuple(chosen)
    return ""


def photo_id(path):
    """The photo's identity in the file it lands in (``studio_assets_landing``): the same bytes land, and are packed,
    once however often they are dropped."""
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return "photo-" + digest.hexdigest()[:24]


class Drop:
    """Where one photo landed, and the card's choices for it (``run``)."""

    def __init__(self, path, window, area, region, scene, point, across, rotation, hit, paths=(), layer=None):
        self.paths = [Path(p) for p in paths] or [path]
        self.decal_target = _decal_target(hit)
        host = hit.angelo_decal.host if hit is not None and getattr(hit, "angelo_decal", None) is not None \
            and hit.angelo_decal.is_decal else hit
        # The mesh itself, taken from the hit (never by name: a linked mesh may share a local one's name).
        self.decal_host = host.session_uid if self.decal_target and host is not None else 0
        self.path, self.point, self.across, self.rotation = path, point.copy(), across.copy(), rotation.copy()
        self.window, self.area, self.region = window.session_uid, area.session_uid, region.session_uid
        self.scene_name, self.scene_uid = scene.name, int(scene.session_uid)
        self.target = _target(hit)
        p_arm = _pose_armature(hit, scene=scene)
        self.pose_arm_uid = p_arm.session_uid if p_arm is not None else 0
        from . import live_target
        self.target_held = live_target.object_ref(hit) if self.target else (lambda: None)   # By identity (W-20).
        self.layer_held = live_target.view_layer_ref(layer or window.view_layer)   # Every choice acts there (W-20).

    def run(self, action, card):
        """Do ``action`` for the card; an error text for the card, or None."""
        from .studio_generation import GenerationError
        try:
            if action == choices.CONNECT:
                bpy.ops.angelo.flow_connect()
            elif action == choices.MAKE_3D:
                self.make_model(card.facts.model, card.scope)
            elif action == choices.REFERENCE:
                self.attach()
            elif action == choices.DECAL:
                self.decals(card)
            elif action == choices.POSE_RIG:
                self.pose_rig()
            else:
                self.in_scene(action)
        except (OSError, ValueError, RuntimeError, KeyError, GenerationError) as error:
            return error_text(error)
        return None

    def decals(self, card):
        """Use as decals: every dropped picture on the mesh it landed on, in the view it landed in. Edit Mode is left
        only once the pictures are read (a refused one leaves everything as it was); some placed and some not is
        said on the card, which keeps that row done."""
        from . import decal_picture_ops
        window, area, region = self._drop_view()
        layer = self._layer(window)
        host = next((o for o in layer.objects if o.session_uid == self.decal_host), None)
        if host is None or host.type != 'MESH':
            raise ValueError(n_("Drop it on a mesh to stick it there as a decal"))
        status, text = decal_picture_ops.place_dropped(window, [str(p) for p in self.paths], host, tuple(self.point),
                                                       area, region, self._leave_edit_mode, layer)
        if status == decal_picture_ops.PARTLY_PLACED:
            card.warning = text   # The placed ones stay (one Undo step): the card says how many, the row is done.

    def pose_rig(self):
        """Lift a 3D body & hand pose from the dropped photo onto the target rigged character."""
        from . import v260_card_ctx
        from .studios.mocap_studio.blender.ops import apply_mocap_studio_ops

        window, area, region = self._drop_view()
        layer = self._layer(window)
        arm = next((o for o in layer.objects if o.session_uid == self.pose_arm_uid and o.type == 'ARMATURE'), None)
        if arm is None:
            arm = next((o for o in layer.objects if o.type == 'ARMATURE'), None)
        if arm is None:
            raise ValueError(n_("Select or drop onto a rigged character to lift a pose from this photo"))
        live_ctx = v260_card_ctx.LiveCardContext(window.scene, layer)
        rec = apply_mocap_studio_ops(
            live_ctx,
            {"kind": "mocap_studio_ops", "target": None, "parameters": {
                "operation": "PHOTO_TO_POSE",
                "args": {"filepath": str(self.path), "target": arm.name, "include_hands": True, "lock_ground": True},
            }},
        )
        if not rec.get("ok"):
            raise RuntimeError(str(rec.get("message") or rec.get("error") or n_("Could not lift pose from photo")))
        v260_card_ctx.push_undo(n_("Pose character from photo"))

    def _drop_view(self):
        """The window, 3D view and region the photo was dropped in, found again by identity, still showing the scene
        it was dropped in; else RuntimeError saying which of those changed."""
        from . import card_scene, live_windows
        from .ui_text import iface_
        window = live_windows.find(bpy.context.window_manager, live_windows.session(self.window))
        area = next((a for a in live_windows.areas(window) if a.session_uid == self.area), None) if window else None
        region = next((r for r in area.regions if r.session_uid == self.region), None) if area else None
        if region is None:
            raise RuntimeError(n_("The 3D view the photo was dropped on has closed"))
        if window.scene.session_uid != self.scene_uid:   # Already translated, with the scene named (card_scene).
            gone = not any(scene.session_uid == self.scene_uid for scene in bpy.data.scenes)
            raise RuntimeError(iface_(card_scene.SCENE_GONE) if gone else
                               iface_(card_scene.SCENE_CHANGED, scene=self.scene_name))
        return window, area, region

    def _layer(self, window):
        """The drop's view layer, or RuntimeError once it is gone (never the window's other one; W-20 r2 MUST-3)."""
        layer = self.layer_held()
        from . import card_scene, launch_view, ui_text
        if layer is None:
            raise RuntimeError(ui_text.iface_(launch_view.LAYER_GONE))
        if getattr(layer, "id_data", None) != window.scene:   # Live, but this window shows another scene.
            raise RuntimeError(ui_text.iface_(card_scene.NOT_SHOWN, scene=layer.id_data.name))
        return layer

    @contextlib.contextmanager
    def _in_drop(self, window, area, region):
        """The drop's window, view and region outside; its scene, layer and that layer's active and edit object inside."""
        layer = self._layer(window)
        active = layer.objects.active
        with bpy.context.temp_override(window=window, area=area, region=region), bpy.context.temp_override(
                scene=window.scene, view_layer=layer, active_object=active, object=active,
                edit_object=active if active is not None and active.mode == 'EDIT' else None):
            yield

    def _leave_edit_mode(self):
        """Object Mode in the drop's view, as Blender's own Add leaves Edit Mode (called once the pictures are read);
        returns what puts the earlier mode back should the placement be refused, or None."""
        window, area, region = self._drop_view()
        with self._in_drop(window, area, region):
            active = bpy.context.active_object
            if bpy.context.mode == 'OBJECT' or active is None:
                return None
            mode = active.mode
            bpy.ops.object.mode_set(mode='OBJECT')
        return functools.partial(self._back_to_mode, active.session_uid, mode)

    def _back_to_mode(self, active_uid, mode):
        window, area, region = self._drop_view()
        layer = self._layer(window)
        active = next((o for o in layer.objects if o.session_uid == active_uid), None)
        if active is None or layer.objects.active != active:
            return
        with self._in_drop(window, area, region):
            bpy.ops.object.mode_set(mode=mode)

    def make_model(self, model, scope):
        from . import photo_drop_jobs, studio, studio_ops
        from .studio_agent import generation_options
        from .studio_generation import validate_generation
        if model is None:
            raise ValueError(n_("Connect Meshy or Tripo in AI Providers first"))
        self._drop_view()   # The drop's view still shows its scene, or nothing is billed or started.
        studio.library()
        references = studio._references.import_images([str(self.path)], [])
        options = generation_options(model["mode"], model["id"], {})   # Media Studio's 3D defaults.
        validate_generation(model["mode"], model["id"], "", options, references)
        from .flow_prices import estimate   # The price the card showed, kept on the record as Studio's are.
        asset = studio_ops.start_job("3D", "", model, "", options, references, scope=scope,
                                     price=estimate(model["mode"], model["id"], options, len(references)))
        _last_model[:] = [choices.key(model)]
        photo_drop_jobs.track(photo_drop_jobs.Placement(asset["id"], self.scene_name, self.scene_uid, tuple(self.point),
                                                        tuple(self.across), self.path.name))

    def attach(self):
        from . import chat_toggle, live_windows, ui
        controller = ui.get_controller()
        if controller.busy:
            raise ValueError(n_("Wait for the chat's turn to finish"))
        controller.attachments.extend(controller.references.import_images([str(self.path)], controller.attachments))
        controller.version += 1

        def show(window):   # A hidden chat is shown so the attachment is where the message is written. Once the
            # card has closed: its modal operator would make the dock refuse ("finish the active tool").
            if window is not None and chat_toggle.chat_state(
                    window, live_windows.every_window(bpy.context.window_manager))[0] == "hidden":
                chat_toggle.show(window)
            return None
        step = live_windows.deferred(lambda: bpy.context.window_manager, live_windows.session(self.window), show, settle=True)
        bpy.app.timers.register(step, first_interval=0.1)

    def in_scene(self, action):
        from . import media_place as place
        window, area, region = self._drop_view()
        item = place.Item("IMAGE", photo_id(self.path), "", name=self.path.stem, picture=str(self.path))
        obj = None
        if action in (choices.MATERIAL, choices.PBR_MATERIAL):   # Checked before anything changes (W-20 r1).
            obj = self.target_held() if self.target else None
            if obj is None or not any(o == obj for o in window.scene.objects):
                raise ValueError(n_("Drop it on an object to make it that object's material"))
        restore = self._leave_edit_mode()
        try:
            with self._in_drop(window, area, region):
                if action == choices.PBR_MATERIAL:
                    from .image_to_pbr_ops import apply_photo_drop_pbr
                    apply_photo_drop_pbr(obj, self.path)
                    message = UNDO_PBR
                elif action == choices.MATERIAL:
                    if not place.apply_picture_materials([obj], [item]):
                        raise ValueError(n_("Drop it on an object to make it that object's material"))
                    message = UNDO_MATERIAL
                else:
                    place.add_references(bpy.context, [item], self.point, self.rotation, self.across)
                    message = UNDO_PICTURE
                bpy.ops.ed.undo_push(message=message)
        except Exception:
            if restore: restore()
            raise


class Preview:
    """The card's thumbnail: a private, downscaled copy of the photo, freed when the card closes or a choice runs."""

    def __init__(self, path):
        self.path, self.entry = path, None

    def painter(self):
        import gpu
        try:
            image = bpy.data.images.load(str(self.path), check_existing=False)
        except RuntimeError:   # Not an image Blender reads: the card says so when a choice needs it.
            return None
        try:
            width, height = image.size
            if not width or not height or width * height > 64 * 1024 * 1024:
                raise ValueError
            if max(width, height) > PREVIEW_SIZE:
                factor = PREVIEW_SIZE / max(width, height)
                image.scale(max(1, int(width * factor)), max(1, int(height * factor)))
            self.entry = (image, gpu.texture.from_image(image), (width, height))
        except (ValueError, RuntimeError):
            bpy.data.images.remove(image)
            return None
        return self.paint

    def paint(self, rect):
        from . import canvas_rtl
        if self.entry is None:
            return
        _image, texture, (width, height) = self.entry
        x, y, w, h = rect
        fit = min(w / width, h / height)
        dw, dh = width * fit, height * fit
        with canvas_rtl.upright(x + (w - dw) / 2, dw) as left:
            _draw_texture(texture, (left, y + (h - dh) / 2, dw, dh))

    def release(self):
        from .studio_previews import release_preview
        entry, self.entry = self.entry, None
        release_preview(entry, bpy.data.images)


_shader = None


def _draw_texture(texture, rect):
    global _shader
    import gpu
    from gpu_extras.batch import batch_for_shader
    if _shader is None:   # The texture samples linear (an sRGB picture is decoded): back to sRGB as it is drawn.
        _shader = gpu.shader.from_builtin('IMAGE_SCENE_LINEAR_TO_REC709_SRGB')
    x, y, w, h = rect
    batch = batch_for_shader(_shader, 'TRIS', {"pos": [(x, y), (x + w, y), (x + w, y + h), (x, y + h)],
                                               "texCoord": [(0, 0), (1, 0), (1, 1), (0, 1)]},
                             indices=[(0, 1, 2), (0, 2, 3)])
    gpu.state.blend_set('ALPHA')
    _shader.bind()
    _shader.uniform_sampler("image", texture)
    batch.draw(_shader)


CLASSES = (ANGELO_OT_photo_drop, ANGELO_FH_photo_drop, ANGELO_FH_movie_empty)


def register():
    global _stock
    from . import chat_destinations, photo_drop_jobs
    _stock = getattr(bpy.types, "VIEW3D_FH_empty_image", None)
    if _stock is not None: bpy.utils.unregister_class(_stock)
    for cls in CLASSES: bpy.utils.register_class(cls)
    photo_drop_jobs.register()
    chat_destinations.register(chat_destinations.Feature(
        "photo_to_3d", MENU_LABEL, MENU_WHY, glyph="photo_3d", order=12, section=chat_destinations.CREATE,
        operator="angelo.photo_drop", owner="photo_drop", opens="files"))

def unregister():
    global _stock
    from . import chat_destinations, photo_drop_jobs
    chat_destinations.unregister("photo_to_3d"); photo_drop_jobs.unregister()
    for cls in reversed(CLASSES): bpy.utils.unregister_class(cls)
    if _stock is not None and getattr(bpy.types, "VIEW3D_FH_empty_image", None) is None: bpy.utils.register_class(_stock)
    _stock = None; _last_model.clear()
