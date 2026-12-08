# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Export a Pixel Art texture as whole-texel PNG and an optional GIMP palette (``doc/angelo/pixel_art.rst``)."""

import os
import secrets
import threading
from contextlib import contextmanager, nullcontext

import bpy
import numpy as np
from bpy_extras.io_utils import ExportHelper

from . import bake_maps_encode, grant_guard, owned_paths, pixel_art, pixel_art_colour, pixel_art_math, pixel_art_ops
from . import shared_replace, sibling_files
from .ui_text import iface_, n_, rpt_

MAX_SIDE = 16384     # Scaled PNG side, in pixels.
MAX_SOURCE = 8192    # Unscaled side. The area limit also bounds the full read.
MAX_SOURCE_TEXELS = pixel_art_math.MAX_TEXTURE ** 2
MAX_SCALE = 32
COLOUR_BAND = 1 << 16

TOO_LARGE = n_("At Scale {scale} the picture would be {width} x {height} px, and the most is {most} px a side: "
               "use Scale {fits} or less")
SOURCE_TOO_LARGE = n_("The texture is {width} x {height} px, and Angelo exports textures of at most {most} px a side")
SOURCE_AREA = n_("The texture is {width} x {height} px. Angelo can read at most {most} texels per export.")
MOST_SCALE = n_("Scale {fits} at most for this texture")
NO_SOURCE = n_("Choose a mesh with a Pixel Art texture to export.")
CHANGED_SOURCE = n_("The mesh or its Pixel Art texture changed. Open Export again from the mesh you want to save.")
UNREADABLE = n_("The texture has no readable RGBA pixels to export.")
PALETTE_IN_THE_WAY = n_("A folder or a link is where the palette file would go, and Angelo never replaces one: move "
                       "or rename it ({name})")
PICTURE_IN_THE_WAY = n_("Choose a filename for the PNG that is free or names a regular file ({name}).")
HARD_LINKED = n_("Cannot replace {name} because it has multiple hard links.")
PALETTE_EXISTS = n_("{name} is already there: tick Replace Palette File in the export browser, or untick Palette "
                    "File")
DESTINATION_CHANGED = n_("The export destination changed. Review the files and try again ({name}).")
NOT_ALLOWED = n_("Angelo writes only where you chose or where it made the file: {name}")
NOT_SAVED = n_("Couldn't save the Pixel Art export for {name}.")
PALETTE_NOT_SAVED = n_("Saved {png}, but couldn't save {palette}. Re-export to update the palette.")
PALETTE_NOT_ALLOWED = n_("Saved {png}, but Angelo isn't allowed to replace {palette}.")
PALETTE_CHANGED = n_("Saved {png}, but {palette} changed before it could be saved. Review the files and re-export.")
OS_DETAIL = n_("System detail: {detail}")
SAVED = n_("Saved {width} x {height} px")


class TooLarge(ValueError):
    def __init__(self, width, height, scale):
        super().__init__("%d x %d at scale %d" % (width, height, scale))   # i18n: log detail.
        self.width, self.height, self.scale = width, height, scale


class UnreadableImage(ValueError):
    pass


def largest_scale(width, height):
    """The largest whole scale within both budgets (zero when the source cannot be read)."""
    if min(width, height) <= 0 or max(width, height) > MAX_SOURCE or width * height > MAX_SOURCE_TEXELS:
        return 0
    return min(MAX_SCALE, MAX_SIDE // max(width, height))


def _size_message(width, height, scale):
    if min(width, height) <= 0:
        return UNREADABLE, {}
    if max(width, height) > MAX_SOURCE:
        return SOURCE_TOO_LARGE, dict(width=width, height=height, most=MAX_SOURCE)
    if width * height > MAX_SOURCE_TEXELS:
        return SOURCE_AREA, dict(width=width, height=height, most=MAX_SOURCE_TEXELS)
    return TOO_LARGE, dict(scale=scale, width=width * scale, height=height * scale, most=MAX_SIDE,
                           fits=largest_scale(width, height))


def palette_path(path):
    """The palette beside ``path``: its last part's stem with ``.gpl``."""
    return os.path.splitext(path)[0] + ".gpl"


def _texels(image):
    """Read the same display RGBA as the Pencil and quantize it in bounded row bands."""
    width, height = image.size
    if not largest_scale(width, height):
        raise UnreadableImage
    try:
        pixels = pixel_art_colour.read_pixels(image, width, height)
    except (ImportError, RuntimeError, ValueError) as error:
        raise UnreadableImage from error
    texels = np.empty(pixels.shape, dtype=np.uint8)
    rows = bake_maps_encode.band_rows(width, 4)
    for top in range(0, height, rows):
        texels[top:top + rows] = pixel_art_colour.round_bytes(pixels[top:top + rows])
    return texels


def _write_png(out, texels, scale):
    """``texels`` (row 0 at the bottom) as a PNG at ``scale`` whole pixels per texel, one band at a time."""
    height, width, _ = texels.shape
    top_first = texels[::-1]

    def band(top, count):
        rows = top_first[np.arange(top, top + count) // scale]
        return rows.repeat(scale, axis=1).astype(np.float32) / 255.0

    bake_maps_encode.write_png(out, band, (height * scale, width * scale, 4))


def _write_palette(out, name, texels):
    """Collect opaque 24-bit colors in blocks. Sort packed integers by luminance, then format bounded batches."""
    pixels = texels.reshape(-1, 4)
    seen = np.zeros(1 << 24, dtype=np.bool_)
    for start in range(0, len(pixels), COLOUR_BAND):
        band = pixels[start:start + COLOUR_BAND]
        rgb = band[band[:, 3] > 127, :3].astype(np.uint32)
        seen[(rgb[:, 0] << 16) | (rgb[:, 1] << 8) | rgb[:, 2]] = True

    ordered = np.flatnonzero(seen)
    del seen
    for start in range(0, len(ordered), COLOUR_BAND):
        keys = ordered[start:start + COLOUR_BAND]
        luma = 2126 * (keys >> 16) + 7152 * ((keys >> 8) & 255) + 722 * (keys & 255)
        keys |= luma << 24
    ordered.sort()
    if not len(ordered):
        out.write(pixel_art_ops.gimp_palette(name, ()).encode("utf-8"))
    for start in range(0, len(ordered), COLOUR_BAND):
        keys = (ordered[start:start + COLOUR_BAND] & 0xffffff).tolist()
        colours = (((key >> 16) / 255, ((key >> 8) & 255) / 255, (key & 255) / 255) for key in keys)
        text = pixel_art_ops.gimp_palette(name, colours)
        # Only the first batch includes the four-line header of the same GPL formatter.
        out.write((text.split("\n", 4)[4] if start else text).encode("utf-8"))


def _temporary(picked):
    path = os.path.join(os.path.dirname(picked.path), ".angelo-pixel-" + secrets.token_hex(8) + ".part")
    return sibling_files.beside(picked, path)


_RETIRE_FILES = getattr(owned_paths._GUARD, "retire_owned_files", None)
_OWNED_LOCK = threading.Lock()
_OWNED_IDENTITIES = set()


def _track_owned_identity(identity):
    if _RETIRE_FILES is not None and os.name != "nt" and identity is not None:
        with _OWNED_LOCK:
            _OWNED_IDENTITIES.add(identity)


def _reap_owned_identities():
    """Retire tracked Pixel Art native file records whose last link is gone in one native pass."""
    if _RETIRE_FILES is None or os.name == "nt":
        return
    with _OWNED_LOCK:
        if not _OWNED_IDENTITIES:
            return
        candidates = list(_OWNED_IDENTITIES)
    try:
        retired = _RETIRE_FILES(candidates)
    except (TypeError, ValueError, OverflowError):
        return
    if retired:
        with _OWNED_LOCK:
            _OWNED_IDENTITIES.difference_update(retired)


class _Output:
    """A same-folder temporary for staged outputs, or an exclusive destination for a new palette."""

    def __init__(self, destination, *, stage_new=False):
        self.destination = destination
        self.stage_new = stage_new
        self.part = None
        self.written = None
        self.published = False

    @contextmanager
    def prepare(self, picked):
        self.destination.verify()
        entry = _temporary(picked) if self.stage_new or self.destination.file is not None else self.destination
        descriptor, self.part = sibling_files.reserve(entry, picked)
        try:
            self.part.entry()
            owned_now = owned_paths.own(self.part.path)
            if owned_now:
                _track_owned_identity(self.part.identity)
            if not owned_now and not owned_paths.owned(self.part.path):
                raise PermissionError(self.part.path)
            self.part.entry()
            with os.fdopen(descriptor, "wb", closefd=False) as out:
                yield out
        finally:
            os.close(descriptor)
        self.written = self.part.entry()

    def verify_ready(self):
        self.written.verify()
        if self.stage_new or self.destination.file is not None:
            self.destination.verify()

    def publish(self):
        if self.destination.file is None:
            if self.stage_new:
                try:
                    shared_replace.publish_new(self.part.path, self.destination.path, told=True,
                                               verify=self.verify_ready)
                except FileExistsError as error:
                    raise sibling_files.EntryChanged(self.destination.path) from error
            else:
                self.verify_ready()
        else:
            shared_replace.replace(self.part.path, self.destination.path, told=True, verify=self.verify_ready)
        self.published = True


def _discard(outputs):
    for output in outputs:
        if output is not None and output.part is not None and not output.published:
            try:
                output.part.remove(output.written)
            except OSError:
                pass


def _mark_failure(error, failed_path, picture_saved):
    try:
        error.export_failed_path = failed_path
        error.export_picture_saved = picture_saved
    except (AttributeError, TypeError):
        pass


def export(obj_name, image, path, scale, palette=None, replace=()):
    """Write the outputs and return the source size. Confirmations carry witnesses. A trusted caller can also
    supply paths it already vouched for."""
    if grant_guard.script_running():
        raise grant_guard.Refused()
    _reap_owned_identities()
    width, height = image.size
    if min(width, height) <= 0:
        raise UnreadableImage
    if scale > largest_scale(width, height):
        raise TooLarge(width, height, scale)
    if scale < 1:
        raise ValueError("Invalid PNG scale")   # i18n: operator scale is bounded by RNA.
    owned_paths.require_writable(path)
    picked = sibling_files.observe(path)
    if not picked.regular:
        raise sibling_files.NotAFile([picked.path])
    if picked.hard_linked:
        raise sibling_files.HardLinkedFile(picked.path)
    siblings = sibling_files.claim(picked, [palette], replace, refuse_hard_links=True) if palette else ()
    texels = _texels(image)   # No output reservation until the complete read succeeds.
    picture = _Output(picked, stage_new=True)
    colours = _Output(siblings[0]) if siblings else None
    active = path
    try:
        if colours is not None:
            active = colours.destination.path
            colours.destination.verify()
        active = picture.destination.path
        with picture.prepare(picked) as out:
            _write_png(out, texels, scale)
        if colours is not None:
            active = colours.destination.path
            with colours.prepare(picked) as out:
                _write_palette(out, obj_name, texels)
            colours.verify_ready()
        # A browser's extra permission is live only at publication. Check it before publishing the first file.
        vouch = (owned_paths.vouched_during(replace, folder=False)
                 if colours is not None and isinstance(replace, sibling_files.Confirmation) else nullcontext())
        with vouch:
            if colours is not None and colours.destination.file is not None:
                active = colours.destination.path
                colours.destination.verify()
                owned_paths.require_writable(colours.destination.path)
            active = picture.destination.path
            picture.publish()
            if colours is not None:
                active = colours.destination.path
                colours.publish()
    except BaseException as error:
        _discard((picture, colours))
        _mark_failure(error, active, picture.published)
        raise
    finally:
        _reap_owned_identities()

    if colours is not None:
        try:
            saved = sibling_files.observe(colours.destination.path)
            if (saved.regular and saved.file is not None and saved.file.links == 1
                    and (saved.file.size, saved.file.modified)
                    == (colours.written.file.size, colours.written.file.modified)
                    and owned_paths.owned(saved.path)):
                sibling_files.remember(saved)
        except OSError:
            pass   # An intervening change gets no ownership record.
    return width, height


_SHOWN = {}   # Each open browser's offer, keyed by its operator properties pointer.


class ANGELO_OT_pixel_art_export(bpy.types.Operator, ExportHelper):
    bl_idname = "angelo.pixel_art_export"
    bl_label = n_("Export Pixel Art Texture")
    bl_description = n_("Save the pixel-art texture as PNG, scaled by whole texels, and its palette")
    bl_options = {"REGISTER"}
    filename_ext = ".png"
    def cancel(self, _context):
        _SHOWN.pop(self.properties.as_pointer(), None)

    filepath: bpy.props.StringProperty(name="File Path", description="Filepath used for exporting the file",
                                       maxlen=1024, subtype="FILE_PATH", options={"SKIP_SAVE"},
                                       update=lambda props, _ctx: sibling_files.invalidate(_SHOWN, props))
    filter_glob: bpy.props.StringProperty(default="*.png", options={"HIDDEN"})
    source_object_uid: bpy.props.IntProperty(default=0, options={"HIDDEN", "SKIP_SAVE"})
    source_image_uid: bpy.props.IntProperty(default=0, options={"HIDDEN", "SKIP_SAVE"})
    scale: bpy.props.IntProperty(name="Scale", default=1, min=1, max=MAX_SCALE,
                                 description="Each texel becomes this many pixels on a side")
    write_palette: bpy.props.BoolProperty(name="Palette File", default=True,
                                          description="Also save the palette (.gpl) beside the picture",
                                          update=lambda props, _ctx: sibling_files.invalidate(_SHOWN, props))
    replace_palette: bpy.props.BoolProperty(
        name="Replace Palette File", default=False, options={"SKIP_SAVE"},
        description="Replace the palette file already beside the picked file (named above), in this export only",
        **sibling_files.replace_checkbox(_SHOWN))

    def _source(self, context):
        explicit = self.source_object_uid or self.source_image_uid
        obj = (next((obj for obj in bpy.data.objects if obj.session_uid == self.source_object_uid), None)
               if explicit else context.active_object)
        if obj is None or obj.type != "MESH":
            return None, None
        image, node = pixel_art.pixel_image(obj)
        if explicit and (image is None or image.session_uid != self.source_image_uid
                         or pixel_art.bound_uv_map(obj, node) is None):
            return None, None
        return obj, image

    def _theirs(self):
        if not self.write_palette or not self.filepath:
            return []
        return sibling_files.to_replace([palette_path(bpy.path.abspath(self.filepath))])

    def check(self, context):
        changed = ExportHelper.check(self, context)
        _obj, image = self._source(context)
        fits = largest_scale(*image.size) if image is not None else MAX_SCALE
        if fits and self.scale > fits:
            self.scale = fits
            changed = True
        return changed

    def draw(self, context):
        layout = self.layout
        layout.prop(self, "scale")
        _obj, image = self._source(context)
        if image is not None:
            width, height = image.size
            fits = largest_scale(width, height)
            if fits < MAX_SCALE:
                template, fields = (MOST_SCALE, dict(fits=fits)) if fits else _size_message(width, height, self.scale)
                layout.label(text=iface_(template, **fields), icon="INFO", translate=False)
        layout.prop(self, "write_palette")
        key = self.properties.as_pointer()
        if key not in _SHOWN:
            return
        offer = _SHOWN[key] = sibling_files.show_offer(_SHOWN[key], self.properties, self._theirs(),
                                                       "filepath", "write_palette")
        if offer.entries:
            entry = offer.entries[0]
            name = os.path.basename(entry.path)
            box = layout.box()
            if entry.hard_linked:
                box.label(text=iface_(HARD_LINKED, name=name), icon="ERROR", translate=False)
            else:
                box.label(text=iface_("Already there:"), icon="ERROR", translate=False)
                box.label(text=name, translate=False)
                box.prop(self, "replace_palette")

    def _refuse_source(self):
        self.report({"ERROR"}, rpt_(CHANGED_SOURCE if self.source_object_uid or self.source_image_uid else NO_SOURCE))
        return {"CANCELLED"}

    def invoke(self, context, event):
        if grant_guard.script_running():
            self.report({"ERROR"}, rpt_(grant_guard.SCRIPT_RUNS))
            return {"CANCELLED"}
        if self._source(context)[1] is None:
            return self._refuse_source()
        _SHOWN[self.properties.as_pointer()] = None
        self.check_existing = True
        self.replace_palette = False
        return ExportHelper.invoke(self, context, event)

    def execute(self, context):
        from .pixel_art_ui import _receipt

        shown = _SHOWN.pop(self.properties.as_pointer(), None)
        if grant_guard.script_running():
            self.report({"ERROR"}, rpt_(grant_guard.SCRIPT_RUNS))
            return {"CANCELLED"}
        obj, image = self._source(context)
        if image is None:
            return self._refuse_source()
        path = os.path.abspath(bpy.path.abspath(self.filepath))
        palette = palette_path(path) if self.write_palette else None
        try:
            replace = sibling_files.confirmed(shown, self._theirs(), self.properties) if shown else ()
            width, height = export(obj.name, image, path, self.scale, palette, replace)
        except TooLarge as error:
            template, fields = _size_message(error.width, error.height, error.scale)
            self.report({"ERROR"}, rpt_(template, **fields))
        except UnreadableImage:
            self.report({"ERROR"}, rpt_(UNREADABLE))
        except sibling_files.NotAFile as error:
            where = error.paths[0]
            self.report({"ERROR"}, rpt_(PALETTE_IN_THE_WAY if where == palette else PICTURE_IN_THE_WAY,
                                        name=os.path.basename(where)))
        except sibling_files.HardLinkedFile as error:
            self.report({"ERROR"}, rpt_(HARD_LINKED, name=os.path.basename(error.filename)))
        except sibling_files.ReplaceUnconfirmed as error:
            self.report({"ERROR"}, rpt_(PALETTE_EXISTS, name=os.path.basename(error.paths[0])))
        except sibling_files.EntryChanged as error:
            failed = getattr(error, "export_failed_path", None) or error.filename or path
            if getattr(error, "export_picture_saved", False):
                self.report({"ERROR"}, rpt_(PALETTE_CHANGED, png=os.path.basename(path),
                                            palette=os.path.basename(failed)))
            else:
                self.report({"ERROR"}, rpt_(DESTINATION_CHANGED, name=os.path.basename(failed)))
        except grant_guard.Refused:
            self.report({"ERROR"}, rpt_(grant_guard.SCRIPT_RUNS))
        except (OSError, ValueError, RuntimeError, MemoryError) as error:
            failed = getattr(error, "export_failed_path", None) or path
            picture_saved = getattr(error, "export_picture_saved", False)
            if getattr(error, "refusal_code", None) == "READ_ONLY":
                if picture_saved:
                    self.report({"ERROR"}, rpt_(PALETTE_NOT_ALLOWED, png=os.path.basename(path),
                                                palette=os.path.basename(failed)))
                else:
                    self.report({"ERROR"}, rpt_(NOT_ALLOWED, name=os.path.basename(failed)))
            else:
                if picture_saved:
                    self.report({"ERROR"}, rpt_(PALETTE_NOT_SAVED, png=os.path.basename(path),
                                                palette=os.path.basename(failed)))
                else:
                    self.report({"ERROR"}, rpt_(NOT_SAVED, name=os.path.basename(failed)))
                self._system_detail(error)
        else:
            _receipt(context, {"object": obj.name, "size": [width * self.scale, height * self.scale],
                               "scale": self.scale, "palette_file": bool(palette)})
            self.report({"INFO"}, iface_(SAVED, width=width * self.scale, height=height * self.scale))
            return {"FINISHED"}
        return {"CANCELLED"}

    def _system_detail(self, error):
        if isinstance(error, OSError) and error.strerror:
            self.report({"INFO"}, rpt_(OS_DETAIL, detail=error.strerror))
