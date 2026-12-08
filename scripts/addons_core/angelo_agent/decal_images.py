# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A person's own pictures as decals, in Blender (doc/angelo/decals.rst, "Your own pictures").

``load`` reads PNG, JPEG and OpenEXR files (one or many) into the file and marks each as a decal picture
(``mark``): its own identity (``id``, kept through renames), what its mask is when AUTO, the tone range of that mask,
whether its transparency is used and whether it reads as a normal map, all decided once from a small copy Blender
holds (``decal_sources.detect``) and decided again when its file or size changes. The marks are a custom
property of the image (``SOURCE``), so they are saved with the file and undone with it. A picture added on purpose is
listed in the card's Your Pictures group and kept by a fake user, so it stays in the file before its first decal
(``listed``). Nothing else of an image is changed: it may be one another material uses.

``own_item`` turns a picture, a use and a mask into the same ``decal_spec.Item`` the library's decals are, so a
picture's decal is the same decal object, projected, layered, shaded, baked and checked the same way; the item carries
the picture's identity (``image_key``), so a material, a relief or a preview made for one picture is never reused for
another that later takes its name. ``texture_image`` is the image its material samples: the picture itself, a copy
read as data for a normal map stored as colour (at the picture's own precision), or a relief's normal map made once
from its brightness and packed; both are made again when the picture's pixels change (its revisions). Every change a
call makes to the file is undone when it is refused (``transaction``). Main thread only.
"""

import os
import uuid
import zlib

import bpy
import numpy as np

from . import color_spaces, decal_sources, decal_spec
from .decal_fingerprint import packed_crc as _packed_crc
from .decal_journal import SOURCE, _retire, _touch, bind, transaction  # noqa: F401  (decal_images.transaction, .bind)
from .ui_text import iface_, n_

DERIVED = "angelo_decal_derived"    # On an image Angelo made from a picture: its tag (``_derived``): kind, picture id,
#                                     input fingerprint, how it was read, file signature[, "unsaved"].
AS_MADE = "angelo_decal_derived_as_made"   # Its packed bytes' CRC when made: a painted one never matches again.
MAX_PIXELS = 8192 * 8192            # A larger picture is refused: reading it once costs over a gigabyte.
_made_from = {}                     # Derived image session_uid -> the picture's revisions it was made from (session).
_unique = {}                        # Image session_uid -> its identity, checked unique (``_unique_id``).
_owner = {}                         # Picture identity -> session_uid of the image that holds it (a copy gets its own).
_prints = {}                        # (session_uid, revisions, signature[, size]) -> fingerprint of the pixels read.
RELIEF_PREFIX = "Angelo Decal Relief "
NORMALS_PREFIX = "Angelo Decal Normals "
MISSING = "the picture %r has no pixels (its file is missing): relink it in File > External Data, or choose another"
SHOWN_MISSING = n_("The picture {name} has no pixels: its file is missing. Relink it in File > External Data, or "
                   "choose another")
SHOWN_TOO_LARGE = n_("{name} is too large for a decal: pictures up to {limit} million pixels")
SHOWN_NOT_A_PICTURE = n_("{name} is not a PNG, JPEG or OpenEXR picture")
SHOWN_NOT_A_FILE = n_("{name} is not a file")
SHOWN_UNREADABLE = n_("{name} could not be read")
SHOWN_CHANGED = n_("{name} changed on disk since Angelo read it: reload it (Image > Reload)")
SHOWN_MULTILAYER = n_("{name} is a multilayer OpenEXR: save one of its passes as a picture first")


# -- reading pictures ------------------------------------------------------------------------------------------
def check(image):
    width, height = image.size
    if not width or not height:
        raise decal_spec.Refused(MISSING % image.name, iface_(SHOWN_MISSING, name=image.name))
    if width * height > MAX_PIXELS:
        raise decal_spec.Refused("%s is %d x %d pixels; pictures up to %d pixels in all make decals"
                                 % (image.name, width, height, MAX_PIXELS),
                                 iface_(SHOWN_TOO_LARGE, name=image.name, limit=MAX_PIXELS // 1000000))


def encoding(image):
    """How the material reads ``image``'s stored values: ``srgb`` (a byte picture decoded with the sRGB curve),
    ``data`` (as stored) or ``linear`` (a float picture, already scene-linear)."""
    if color_spaces.kind(image.colorspace_settings) == "data":
        return "data"
    if image.is_float:
        return "linear"
    return "srgb" if color_spaces.kind(image.colorspace_settings) == "srgb" else "linear"


def _small(image, size):
    """``image``'s stored values (``(h, w, 4)`` float32, never colour converted), scaled to ``size`` on its longer
    side: the buffer Blender holds now (what its material samples: unsaved painting included, never the file read
    again), each output pixel the mean of its block."""
    check(image)
    width, height = image.size
    scale = min(1.0, size / max(width, height))
    target = max(1, round(width * scale)), max(1, round(height * scale))
    data = np.empty(width * height * 4, dtype=np.float32)
    try:
        image.pixels.foreach_get(data)
    except (RuntimeError, TypeError) as error:   # Its buffer went or changed size since: as a missing picture.
        raise decal_spec.Refused(MISSING % image.name, iface_(SHOWN_MISSING, name=image.name)) from error
    return decal_sources.shrink(data.reshape(height, width, 4), target)


def premultiplied(image):
    """Whether Blender holds ``image``'s colour multiplied by its alpha: a float buffer does (whatever the file
    stored), a byte buffer never (Blender divides a premultiplied file out on load); colour data is never treated so.
    The Image Texture divides it out where its Alpha is used, as the material's masks do."""
    if image.alpha_mode in {'CHANNEL_PACKED', 'NONE'} or encoding(image) == "data":
        return False
    return bool(image.is_float)


def as_scene(image, stored, alpha_used=True):
    """``stored`` as the material's Image Texture gives it: scene-linear and, where its Alpha socket is used,
    straight (a float buffer divided by alpha). With Alpha unlinked (Whole Picture) the texture gives premultiplied
    colour: a straight byte picture's colour times its alpha, a float one's as held."""
    if alpha_used:
        return decal_sources.to_scene(stored, encoding(image), premultiplied(image))
    colour = decal_sources.to_scene(stored, encoding(image), False)
    if image.alpha_mode not in {'CHANNEL_PACKED', 'NONE'} and encoding(image) != "data" and not premultiplied(image):
        colour[..., :3] *= colour[..., 3:]
    return colour


def _signature(image):
    """What the picture was read from, as one string (an ID property array holds numbers only): its file, that file's
    time and size, or its packed bytes' content digest, and its pixel size. A different file, or one written again, is read
    again; edits in memory are followed by the picture's revisions (``_revisions``)."""
    path = os.path.normpath(bpy.path.abspath(image.filepath)) if image.filepath else ""
    if image.packed_file is not None:
        from _bpy import _angelo_digest
        source = "packed:" + ",".join(f"{tile}:{view}:{size}:{digest.hex()}"
                                      for tile, view, size, digest in _angelo_digest.packed(image))
    else:
        try:
            info = os.stat(path) if path else None
            source = "file:%d:%d" % (info.st_mtime_ns, info.st_size) if info else "none"
        except OSError:
            source = "missing"
    return "%s|%s|%dx%d" % (path, source, int(image.size[0]), int(image.size[1]))


def _holders(key):
    return [i for i in bpy.data.images if i.get(SOURCE) is not None and i[SOURCE].get("id") == key and is_picture(i)]


def owner_of(key):
    """The image that owns the identity ``key``: the one that held it first in this session (a duplicate made since,
    which copies the custom properties, is not it, whatever it is named). A file just opened records owners at load
    (``claim_owners``: the image its decals draw, else the first by name). None when no image holds it."""
    holders = _holders(key)
    if not holders:
        return None
    owner = next((i for i in holders if i.session_uid == _owner.get(key)), None)
    if owner is None:
        owner = min(holders, key=lambda i: i.name)
        _owner[key] = owner.session_uid
    return owner


def claim_owners():
    """A file just opened: each identity belongs to the image saved with it, recorded now, so a duplicate made before
    the picture is next read never takes it. A file saved with two images of one identity (a duplicate made and saved
    before either was read again): the one the file's decals draw is its owner, else the first by name."""
    _owner.clear()
    _unique.clear()
    drawn = {obj.angelo_decal.image.session_uid for obj in bpy.data.objects
             if getattr(obj, "angelo_decal", None) is not None and obj.angelo_decal.is_decal
             and obj.angelo_decal.image is not None}
    for image in sorted(bpy.data.images, key=lambda i: (i.session_uid not in drawn, i.name)):
        marks = image.get(SOURCE)
        if marks is not None and marks.get("id") and is_picture(image):
            _owner.setdefault(marks["id"], image.session_uid)


def _unique_id(image, wanted):
    """``wanted`` unless another image owns it (a duplicated image copies its custom properties): then a new one, so
    each picture has an identity of its own (``owner_of``)."""
    known = (image.session_uid, wanted, len(bpy.data.images))   # Checked once while the file's images stay as many.
    if wanted and _unique.get(image.session_uid) == known:
        return wanted
    if wanted and owner_of(wanted) in (None, image):
        _owner[wanted] = image.session_uid
        _unique[image.session_uid] = known
        return wanted
    fresh = uuid.uuid4().hex
    _owner[fresh] = image.session_uid
    return fresh


def mark(image):
    """The picture's decal marks, read once and stored on it (``SOURCE``); read again when its file or size changed
    (its choices, listing and identity kept)."""
    marks = image.get(SOURCE)
    if marks is not None and "mask" in marks and marks.get("signature") == _signature(image) \
            and list(marks.get("revisions", ())) == list(_revisions(image)) \
            and _unique_id(image, marks.get("id", "")) == marks.get("id"):
        return marks
    _touch(image)
    stored = _small(image, decal_sources.SAMPLE)
    signature, revisions = _signature(image), _revisions(image)
    _prints[(image.session_uid, revisions, signature)] = _fingerprint(stored)
    mask, levels = decal_sources.detect(as_scene(image, stored))
    kept = marks.to_dict() if marks is not None else {}
    image[SOURCE] = {"id": _unique_id(image, kept.get("id", "")), "mask": mask,
                     "levels": [float(levels[0]), float(levels[1])], "alpha": mask == "ALPHA",
                     "use": "NORMAL_MAP" if decal_sources.looks_normal(stored) else "COLOR",
                     "signed": decal_sources.is_signed(stored),
                     "chosen_use": kept.get("chosen_use", "AUTO"), "chosen_mask": kept.get("chosen_mask", "AUTO"),
                     "listed": kept.get("listed", False), "fake_user": kept.get("fake_user", False),
                     "signature": signature, "revisions": list(revisions)}
    return image[SOURCE]


def listed(image, keep=True):
    """List a picture in the card's Your Pictures group and keep it in the file by a fake user (``keep``), or take
    both back (the fake user only when it was ours: a person's own stays). Taking it back reads no pixel: a picture
    whose file is missing is removed by its saved marks."""
    marks = image.get(SOURCE) if not keep else None
    if marks is None:
        marks = mark(image)
    _touch(image)
    if keep:
        if not image.use_fake_user:
            marks["fake_user"] = True
            image.use_fake_user = True
    elif marks.get("fake_user"):
        image.use_fake_user = False
        marks["fake_user"] = False
    marks["listed"] = keep


def resolve(path):
    """A picture path as Blender reads it (``//`` relative to the file)."""
    return os.path.normpath(bpy.path.abspath(path))


def load(paths):
    """Each picture file of ``paths`` as a marked, listed image of this file (the same file twice is one image);
    refuses a file that is not a PNG, JPEG or OpenEXR picture Blender reads. Run inside ``transaction``: a refusal
    anywhere in the batch leaves the file as it was."""
    paths = [resolve(path) for path in paths]
    for path in paths:
        name = os.path.basename(path)
        if os.path.splitext(path)[1].lower() not in decal_sources.EXTENSIONS:
            raise decal_spec.Refused("%s is not a PNG, JPEG or OpenEXR picture" % name,
                                     iface_(SHOWN_NOT_A_PICTURE, name=name))
        if not os.path.isfile(path):
            raise decal_spec.Refused("%s is not a file" % name, iface_(SHOWN_NOT_A_FILE, name=name))
    images = []
    with transaction():
        for path in paths:
            try:
                image = _source(path) or bpy.data.images.load(path, check_existing=False)
            except RuntimeError as error:
                name = os.path.basename(path)
                raise decal_spec.Refused("%s could not be read: %s" % (name, error),
                                         iface_(SHOWN_UNREADABLE, name=name)) from error
            if image.size[0] == 0 and image.type == 'MULTILAYER':   # Its passes are no one picture (read: sized).
                name = os.path.basename(path)
                raise decal_spec.Refused("%s is a multilayer OpenEXR; save one pass as a picture" % name,
                                         iface_(SHOWN_MULTILAYER, name=name))
            listed(image)   # Its settings stay as they are: another material may already use this image.
            images.append(image)
    return images


def _source(path):
    """The picture of the file already read from ``path``: never an image Angelo made from one (a relief, a normal
    map's data copy, which keep its file path), never a generated one."""
    for image in bpy.data.images:
        if image.get(DERIVED) is None and image.source == 'FILE' and image.filepath and image.library is None \
                and os.path.normpath(bpy.path.abspath(image.filepath, library=image.library)) == path:
            return image
    return None


def is_picture(image):
    """A picture of the file (never one Angelo derived from one)."""
    return image.get(DERIVED) is None


def own_images():
    """The file's listed decal pictures, by name, whether or not their files can be read now (read only: no pixel
    is decoded, so a menu may list them as it draws)."""
    return sorted((image for image in bpy.data.images
                   if image.get(SOURCE) is not None and image[SOURCE].get("listed") and is_picture(image)),
                  key=lambda image: image.name.lower())


def by_key(key):
    """The picture whose identity is ``key`` (its owner, ``owner_of``), or None."""
    return owner_of(key)


def chosen(image):
    """The use and mask a picture's next decals take: what the person chose for it (the card, ``choose``), else
    AUTO."""
    marks = mark(image)
    return marks.get("chosen_use", "AUTO"), marks.get("chosen_mask", "AUTO")


def choose(image, use, mask):
    """Keep ``use`` and ``mask`` (each AUTO or a value) as the picture's own for its next decals."""
    marks = mark(image)
    effective = marks["use"] if use == "AUTO" else use   # AUTO's use, as detected, must take the mask too.
    wrong = decal_sources.check_choice(effective, mask)
    if wrong:
        raise decal_spec.Refused(wrong)
    _touch(image)
    marks["chosen_use"], marks["chosen_mask"] = use, mask


def image_of(item):
    """The picture an item draws, by its identity (a later image of the same name is another picture)."""
    image = by_key(item.image_key)
    if image is None:
        raise decal_spec.Refused("the picture %r is no longer in this file" % item.image)
    return image


def own_item(picture, use="AUTO", mask="AUTO"):
    """The ``Item`` drawing ``picture`` (an image, or its name) with ``use`` and ``mask``, None when the file has no
    such image; ``Refused`` for a missing or too large picture or a choice that cannot be. AUTO is the picture's own:
    what the person chose for it (``choose``), else what it reads as (``mark``: a normal map, or colours with the mask
    its pixels suggest)."""
    image = bpy.data.images.get(picture) if isinstance(picture, str) else picture
    if image is None:
        return None
    check(image)
    marks = mark(image)
    own_use, own_mask = chosen(image)
    if use == "AUTO":
        use = own_use if own_use != "AUTO" else marks["use"]
    if mask == "AUTO" and own_mask != "AUTO" and not decal_sources.check_choice(use, own_mask):
        mask = own_mask
    wrong = decal_sources.check_choice(use, mask)
    if wrong:
        raise decal_spec.Refused(wrong)
    resolved = decal_sources.resolve_mask(mask, use, marks["mask"], bool(marks["alpha"]))
    width, height = image.size
    levels = tuple(float(v) for v in marks["levels"]) if resolved == marks["mask"] else (0.0, 1.0)
    return decal_spec.Item("image:" + marks["id"], decal_sources.KIND_OF_USE[use], image.name, (), width / height,
                           preset="PAINT" if use == "MASK" else "", finish="HOST", image=image.name, use=use,
                           mask=resolved, pixels=(width, height), levels=levels, image_key=marks["id"],
                           encoding=encoding(image))


def item_of(obj):
    """A placed decal's item: its picture's (by pointer) or its library item's; None when neither can be drawn (a
    missing picture: the decal keeps the mesh and materials it has)."""
    settings = obj.angelo_decal
    if settings.image is not None:
        try:
            return own_item(settings.image, settings.use, settings.mask)
        except decal_spec.Refused:
            return None
    return decal_spec.BY_ID.get(settings.item)


def item_for(item_id):
    """The item an id names: a library id, or ``image:<picture id>`` with the picture's own choices."""
    if item_id.startswith("image:"):
        image = by_key(item_id[len("image:"):])
        return own_item(image) if image is not None else None
    return decal_spec.BY_ID.get(item_id)


def _revisions(image):
    return (getattr(image, "angelo_pixel_revision", 0), getattr(image, "angelo_source_revision", 0))


FAMILY = {"relief": ("relief",), "normals": ("normals", "signed"), "signed": ("normals", "signed")}


def _fingerprint(stored):
    """CRC-32 of the exact float32 values and their shape (no rounding: nearby values are different inputs)."""
    data = np.ascontiguousarray(stored, dtype=np.float32)
    return "%08x" % zlib.crc32(np.array(data.shape, dtype=np.int64).tobytes() + data.tobytes())


def _held(image):
    """A fingerprint of the pixels Blender holds for ``image`` now (its small sample), read once per session and
    revision: what a derived image was made from, whatever its file says (a file replaced while Blender kept the
    earlier pixels; a session that reopened it)."""
    key = (image.session_uid, _revisions(image), _signature(image))
    if key not in _prints:
        _prints[key] = _fingerprint(_small(image, decal_sources.SAMPLE))
    return _prints[key]


def _input(image, size):
    """The pixels a derived image is made from (``_small`` at ``size``) and their fingerprint, read once per session,
    revision, file and size (the pixels themselves only when the fingerprint was not yet known: ``None`` then means
    "read them again to make it")."""
    key = (image.session_uid, _revisions(image), _signature(image), size)
    stored = None
    if key not in _prints:
        stored = _small(image, size)
        _prints[key] = _fingerprint(stored)
    return _prints[key], stored


def _derived(prefix, kind, image, make, made_from=None):
    """An image Angelo made from ``image``, packed: found again by its tag (the picture's identity, a fingerprint of
    the very pixels it is made from, ``made_from``, else of the pixels Blender holds, how they are read, the file and
    size; ``unsaved`` when made from painting never saved), so a saved one is reused only for those pixels; made
    again when the picture's pixels changed since it was made in this session. A new one takes over the materials of
    the earlier ones of its use (a normal map's copy whether encoded or not); they go only when the call commits
    (``_retire``)."""
    reading = "%s:%s:%s" % (encoding(image), image.alpha_mode, int(premultiplied(image)))
    tag = "%s|%s|%s|%s|%s%s" % (kind, image[SOURCE]["id"], made_from or _held(image), reading, _signature(image),
                                "|unsaved" if image.is_dirty else "")
    # One the person painted on (changed since it was made) is theirs: never reused, rebound away or retired.
    found = next((other for other in bpy.data.images if other.get(DERIVED) == tag and _as_made(other)), None)
    if found is not None and found.size[0] > 0:
        # Made in this session: current while the picture's revisions are; else (a saved one) made from these bytes.
        made_from = _made_from.setdefault(found.session_uid, _revisions(image))
        if made_from == _revisions(image):
            return found
    prefixes = tuple("%s|%s|" % (other, image[SOURCE]["id"]) for other in FAMILY[kind])
    older = [other for other in bpy.data.images if other.get(DERIVED, "").startswith(prefixes) and _as_made(other)]
    made = make()
    made[DERIVED], made[AS_MADE] = tag, _packed_crc(made)
    _made_from[made.session_uid] = _revisions(image)
    for stale in older:   # Materials that used one now use the new one.
        _retire(stale, made)
    return made


def _as_made(image):
    """Whether a derived image is as Angelo made it: no unsaved painting and the same packed bytes. One made before
    this mark is taken as made (a 2.2.0 file's own)."""
    recorded = image.get(AS_MADE)
    return not image.is_dirty and (recorded is None or recorded == _packed_crc(image))


def _from_pixels(name, pixels, float_buffer=False):
    height, width = pixels.shape[:2]
    made = bpy.data.images.new(name, width, height, alpha=True, float_buffer=float_buffer)
    color_spaces.mark_stored(made.colorspace_settings)   # First: changing it frees the generated buffer.
    made.alpha_mode = 'STRAIGHT'
    made.pixels.foreach_set(np.ascontiguousarray(pixels, dtype=np.float32).ravel())
    made.update()
    made.pack()
    return made


def texture_image(item):
    """The image a picture decal's material samples."""
    image = image_of(item)
    check(image)
    if item.use == "RELIEF":
        size = max(decal_sources.relief_resolution(*image.size))
        printed, held = _input(image, size)

        def relief():
            stored = held if held is not None else _small(image, size)
            return _from_pixels(RELIEF_PREFIX + image.name, decal_sources.relief_normals(as_scene(image, stored)))
        return _derived(RELIEF_PREFIX, "relief", image, relief, printed)
    if item.use == "NORMAL_MAP" and image[SOURCE].get("signed"):
        size = max(image.size)
        printed, held = _input(image, size)

        def encoded():   # A float map storing the vectors themselves: encoded 0-1, as a Normal Map node decodes.
            stored = (held if held is not None else _small(image, size)).copy()
            stored[..., :3] = stored[..., :3] * 0.5 + 0.5
            return _from_pixels(NORMALS_PREFIX + image.name, stored, True)
        return _derived(NORMALS_PREFIX, "signed", image, encoded, printed)
    if item.use == "NORMAL_MAP" and encoding(image) != "data":
        def normals():
            # Its stored values are the normals: a copy read as data (Blender reloads it from the file, or its packed
            # bytes, at the picture's own precision), so the picture itself keeps its colour space elsewhere.
            if image.is_dirty:   # Unsaved painting: its own stored values, never the file's.
                return _from_pixels(NORMALS_PREFIX + image.name, _small(image, max(image.size)), image.is_float)
            copy = image.copy()
            copy.name = NORMALS_PREFIX + image.name
            copy.pop(SOURCE, None)          # A copy carries the picture's custom properties: it is no picture.
            copy.use_fake_user = False
            if image.source == 'FILE' and (image.packed_file is not None or image.filepath):
                color_spaces.mark_stored(copy.colorspace_settings)
                copy.alpha_mode = 'STRAIGHT'
                try:
                    if copy.packed_file is None:
                        copy.pack()
                    readable = copy.size[0] > 0 and copy.size[1] > 0
                except RuntimeError:
                    readable = False
                if not readable:   # Its file no longer reads (replaced or broken since Blender loaded the picture).
                    bpy.data.images.remove(copy)
                    raise decal_spec.Refused("%s could not be read" % image.name,
                                             iface_(SHOWN_UNREADABLE, name=image.name))
                if tuple(copy.size) != tuple(image.size):   # Its file was replaced by another picture: sized apart.
                    bpy.data.images.remove(copy)
                    raise decal_spec.Refused("%s changed on disk since Angelo read it; reload it" % image.name,
                                             iface_(SHOWN_CHANGED, name=image.name))
                return copy
            bpy.data.images.remove(copy)   # A generated or painted picture: its own stored values, copied.
            return _from_pixels(NORMALS_PREFIX + image.name, _small(image, max(image.size)), image.is_float)
        return _derived(NORMALS_PREFIX, "normals", image, normals)
    return image


from .decal_picture_preview import mask_values, preview_pixels  # noqa: E402,F401  (their own module)
