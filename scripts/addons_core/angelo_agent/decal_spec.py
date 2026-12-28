# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The decal library's catalogue and the one description of a placement, checked without Blender.

Contract: doc/angelo/decals.rst. The hand tool, the card, the agent's ``decal_place`` and the tests describe a
placement with the same dictionary; ``validate`` fills defaults and refuses the first wrong thing, naming it, before
anything is made. ``resolve`` turns an item id or a few words ("warning sticker", "panel lines", "rusty patch") into
a library item, so the agent can place a decal from a description. Model-visible text here is English; titles are
``n_`` constants translated where drawn.
"""

import math
import re
from dataclasses import dataclass
from types import MappingProxyType

from .ui_text import n_

KINDS = ("NORMAL", "IMAGE", "MATERIAL")
FINISHES = ("HOST", "OWN")           # IMAGE: take the host's finish (paint) or keep the decal's own (a sticker).
PROJECTIONS = ("PLANAR", "CONFORM")  # PLANAR: box projection (<=89.9 deg); CONFORM: isometric surface unfold (<=180 deg).
DEFAULT_ROUGHNESS = 0.35
DEFAULT_NORMAL_STRENGTH = 1.0
MATERIAL_PRESETS = ("RUST", "BARE_METAL", "DIRT", "PAINT")
MAX_COPIES = 400
MAX_SIZE = 1000.0                    # Metres: larger is a unit mistake.


@dataclass(frozen=True)
class Item:
    id: str
    kind: str
    title: str              # n_
    words: tuple            # What a person or the agent may call it (lowercase, singular).
    aspect: float = 1.0     # Width over height.
    preset: str = ""        # MATERIAL: the material it uses when none is named.
    finish: str = "HOST"    # IMAGE: its default finish.
    # A person's own picture (``decal_sources``): the image's name in the file, how it is used, its resolved mask,
    # its size in pixels and the tone range a LUMINANCE or DARK mask maps from. Empty for library items.
    image: str = ""
    use: str = ""
    mask: str = ""
    pixels: tuple = (0, 0)
    levels: tuple = (0.0, 1.0)
    image_key: str = ""     # The picture's own identity (decal_images: kept through renames, unique per picture).
    encoding: str = ""      # How its material reads its stored values: srgb, data or linear (decal_images.encoding).
    missing: bool = False   # A listed picture whose pixels can't be read now: shown, removable, never placed.


LIBRARY = tuple((
    Item("panel_line", "NORMAL", n_("Panel Line"), ("panel line", "seam", "groove", "panel gap", "line"), 8.0),
    Item("panel_corner", "NORMAL", n_("Panel Corner"), ("panel corner", "corner", "seam corner", "l groove")),
    Item("panel_inset", "NORMAL", n_("Panel Outline"), ("panel", "panel outline", "access panel", "inset", "square")),
    Item("hatch", "NORMAL", n_("Round Hatch"), ("hatch", "round hatch", "port", "cover", "lid", "circle")),
    Item("bolt_hex", "NORMAL", n_("Hex Bolt"), ("bolt", "hex bolt", "nut", "fastener")),
    Item("screw_slot", "NORMAL", n_("Slotted Screw"), ("screw", "slotted screw", "flat screw", "fastener")),
    Item("screw_cross", "NORMAL", n_("Cross Screw"), ("cross screw", "phillips", "screw", "fastener")),
    Item("rivet", "NORMAL", n_("Rivet"), ("rivet", "stud", "dome", "button")),
    Item("vent", "NORMAL", n_("Vent Slots"), ("vent", "vent slot", "grille", "louvre", "slot", "air intake"), 2.0),
    Item("grip", "NORMAL", n_("Grip Ridges"), ("grip", "ridge", "rib", "knurl", "anti slip", "tread"), 2.0),
    Item("hazard_stripes", "IMAGE", n_("Hazard Stripes"),
         ("hazard stripe", "hazard", "caution stripe", "warning stripe", "stripe", "striped tape"), 4.0),
    Item("warning_sign", "IMAGE", n_("Warning Sign"),
         ("warning", "warning sign", "warning sticker", "caution", "danger", "exclamation", "sticker", "label")),
    Item("voltage_sign", "IMAGE", n_("High Voltage Sign"),
         ("high voltage", "voltage", "electric", "electricity", "shock", "lightning", "power", "sticker")),
    Item("arrow", "IMAGE", n_("Arrow"), ("arrow", "direction", "pointer", "this way"), 2.0, finish="HOST"),
    Item("chevrons", "IMAGE", n_("Chevrons"), ("chevron", "chevrons", "direction", "forward marking"), 2.0),
    Item("no_entry", "IMAGE", n_("No Entry"), ("no entry", "forbidden", "prohibited", "stop", "do not")),
    Item("target", "IMAGE", n_("Target Rings"), ("target", "bullseye", "rings", "roundel")),
    Item("marker", "IMAGE", n_("Alignment Mark"), ("alignment mark", "marker", "crosshair", "registration mark")),
    Item("scuffs", "MATERIAL", n_("Scuffs"), ("scuff", "scratch", "wear", "worn", "abrasion"), preset="BARE_METAL"),
    Item("rust_patch", "MATERIAL", n_("Rust Patch"), ("rust", "rusty", "corrosion", "corroded", "oxidation"),
         preset="RUST"),
    Item("paint_chips", "MATERIAL", n_("Paint Chips"), ("paint chip", "chipped paint", "chip", "flaking", "chipping"),
         preset="BARE_METAL"),
    Item("grime_streaks", "MATERIAL", n_("Grime Streaks"), ("grime", "streak", "drip", "leak", "dirty", "run"),
         preset="DIRT"),
    Item("stain", "MATERIAL", n_("Stain"), ("stain", "dirt", "mud", "blotch", "spot", "smudge"), preset="DIRT"),
))
BY_ID = MappingProxyType({item.id: item for item in LIBRARY})   # Read only: an agent script cannot swap an item.

_WORD = re.compile(r"[a-z0-9]+")
_STOP = frozenset({"a", "an", "the", "some", "few", "of", "on", "to", "and", "with", "decal", "decals", "add", "put",
                   "place", "small", "big", "large", "little", "this", "that", "it", "its"})


def _stem(word):
    for suffix in ("ies", "es", "s"):
        if len(word) > 3 + len(suffix) and word.endswith(suffix):
            return word[:-len(suffix)] + ("y" if suffix == "ies" else "")
    return word


def _tokens(text):
    return [_stem(word) for word in _WORD.findall(text.lower()) if word not in _STOP]


def resolve(text):
    """The library item ``text`` names: an id as it is, else the item whose words match the most of ``text``'s
    (a whole multi-word phrase counts for each of its words, plus one), ties to the catalogue's order. None when
    nothing matches."""
    text = (text or "").strip()
    if text in BY_ID:
        return BY_ID[text]
    tokens = _tokens(text)
    if not tokens:
        return None
    joined = " ".join(tokens)
    best, best_score = None, 0
    for item in LIBRARY:
        score = 0
        for phrase in item.words:
            words = [_stem(word) for word in phrase.split()]
            if len(words) > 1 and " ".join(words) in joined:
                score = max(score, len(words) + 1)
            elif len(words) == 1 and words[0] in tokens:
                score = max(score, 1)
        if score > best_score:
            best, best_score = item, score
    return best


class Refused(ValueError):
    """A placement that cannot be made; the message names the first thing wrong (English: the agent reads it).
    ``shown``: the same in the person's language, where a card or a drop shows it (``shown_text``)."""

    def __init__(self, message, shown=None):
        super().__init__(message)
        self.shown = shown


def shown_text(error):
    """What a person reads for a refusal: its translated sentence when it has one, else its own."""
    return getattr(error, "shown", None) or str(error)


def _vector(spec, key, length, low, high):
    value = spec[key]
    if not isinstance(value, (list, tuple)) or len(value) != length:
        raise Refused("%s needs %d numbers" % (key, length))
    numbers = []
    for number in value:
        if not isinstance(number, (int, float)) or isinstance(number, bool) or not math.isfinite(number):
            raise Refused("%s holds a value that is not a finite number" % key)
        if not low <= number <= high:
            raise Refused("%s %r is outside %g to %g" % (key, number, low, high))
        numbers.append(float(number))
    return numbers


DEFAULTS = MappingProxyType({   # Read only, its vectors tuples: no script changes what an omitted key means.
    "decal": "", "towards": (0.0, 0.0, 1.0), "at": None, "offset": (0.0, 0.0), "rotation": 0.0, "size": None,
    "depth": None, "opacity": 1.0, "finish": None, "material": "", "columns": 1, "rows": 1, "spacing": (0.0, 0.0),
    "angle": None, "projection": "PLANAR", "crease": 75.0, "fade": 0.0, "roughness": None, "normal_strength": None,
    "images": (), "use": "AUTO", "mask": "AUTO", "density": 0.0})
MAX_IMAGES = 64     # Pictures in one set.


def _own_items(full, own):
    """The ``Item`` of every picture ``images`` names, through ``own(name, use, mask)`` (Blender side: None when the
    file has no such image)."""
    from . import decal_sources
    names = full["images"]
    if isinstance(names, str) or not isinstance(names, (list, tuple)) or not all(isinstance(n, str) for n in names):
        raise Refused("images must be a list of image names")
    if len(names) > MAX_IMAGES:
        raise Refused("%d images is more than %d in one set" % (len(names), MAX_IMAGES))
    use, mask = full["use"], full["mask"]
    if use != "AUTO":
        wrong = decal_sources.check_choice(use, mask)
        if wrong:
            raise Refused(wrong)
    elif mask not in decal_sources.MASKS:
        raise Refused("mask must be one of %s" % ", ".join(decal_sources.MASKS))
    if own is None:
        raise Refused("pictures are placed in Blender only")
    items = []
    for name in names:
        item = own(name, use, mask)
        if item is None:
            raise Refused("no image named %r in this file; add pictures with the Decals card's Add Pictures, a "
                          "drop on the 3D view or bpy.ops.angelo.decal_add_images" % name)
        items.append(item)
    return items


def validate(spec, own=None):
    """``spec`` with defaults filled and ``item`` (the resolved ``Item``) and ``items`` (one per picture of a set; the
    item alone otherwise) added, or ``Refused``. ``own(name, use, mask)`` resolves a picture of the file to its
    ``Item`` (``decal_images.own_item``)."""
    unknown = sorted(set(spec) - set(DEFAULTS))
    if unknown:
        raise Refused("unknown key %s" % unknown[0])
    full = dict(DEFAULTS)
    full.update({key: value for key, value in spec.items() if value is not None})
    if full["images"]:
        items = _own_items(full, own)
        if len(items) > 1 and full["columns"] != 1:
            raise Refused("columns copies one picture; a set of %d pictures is laid out in rows" % len(items))
        item = items[0]
    else:
        item = resolve(str(full["decal"]))
        if item is None:
            raise Refused("no library decal matches %r; ids: %s" % (full["decal"], ", ".join(BY_ID)))
        items = [item]
    full["item"], full["items"] = item, items
    if not (isinstance(full["density"], (int, float)) and not isinstance(full["density"], bool)
            and 0.0 <= full["density"] <= 1e7):
        raise Refused("density must be pixels a metre, 0 to 1e7 (0: from the host's size)")
    full["towards"] = _vector(full, "towards", 3, -1e6, 1e6)
    if math.hypot(*full["towards"]) < 1e-9:
        raise Refused("towards is a zero vector")
    if full["at"] is not None:
        full["at"] = _vector(full, "at", 3, -1e6, 1e6)
    full["offset"] = _vector(full, "offset", 2, -MAX_SIZE, MAX_SIZE)
    if full["size"] is not None:
        if isinstance(full["size"], (int, float)) and not isinstance(full["size"], bool):
            full["size"] = [float(full["size"]), float(full["size"]) / item.aspect]
        full["size"] = _vector(full, "size", 2, 1e-5, MAX_SIZE)
    if full["depth"] is not None and not (isinstance(full["depth"], (int, float)) and not isinstance(full["depth"], bool)
                                          and 1e-6 <= full["depth"] <= MAX_SIZE):
        raise Refused("depth must be between 1e-6 and %g metres" % MAX_SIZE)
    if not isinstance(full["rotation"], (int, float)) or isinstance(full["rotation"], bool) or not math.isfinite(full["rotation"]):
        raise Refused("rotation must be a number of radians")
    if not (isinstance(full["opacity"], (int, float)) and not isinstance(full["opacity"], bool)
            and 0.0 <= full["opacity"] <= 1.0):
        raise Refused("opacity must be between 0 and 1")
    if full["finish"] is None:
        full["finish"] = item.finish
    if full["finish"] not in FINISHES:
        raise Refused("finish must be one of %s" % ", ".join(FINISHES))
    other = next((each for each in items if each.kind != "MATERIAL"), None)
    if full["material"] and other is not None:
        raise Refused("material applies to material decals only (%s is a %s decal)" % (other.id, other.kind.lower()))
    projection = str(full.get("projection", "PLANAR")).upper()
    if projection not in PROJECTIONS:
        raise Refused("projection must be one of %s" % ", ".join(PROJECTIONS))
    full["projection"] = projection
    if full["angle"] is None or full["angle"] == 0.0:
        full["angle"] = 175.0 if projection == "CONFORM" else 80.0
    max_angle_deg = 180.0 if projection == "CONFORM" else 89.9
    if not (isinstance(full["angle"], (int, float)) and not isinstance(full["angle"], bool)
            and 1.0 <= full["angle"] <= max_angle_deg):
        raise Refused("angle must be between 1 and %g degrees" % max_angle_deg)
    if not (isinstance(full["crease"], (int, float)) and not isinstance(full["crease"], bool)
            and math.isfinite(full["crease"]) and 0.0 <= full["crease"] <= 180.0):
        raise Refused("crease must be between 0 and 180 degrees")
    if not (isinstance(full["fade"], (int, float)) and not isinstance(full["fade"], bool)
            and math.isfinite(full["fade"]) and 0.0 <= full["fade"] <= full["angle"]):
        raise Refused("fade must be between 0 and %g degrees (the active angle limit)" % full["angle"])
    if full["roughness"] is None:
        full["roughness"] = DEFAULT_ROUGHNESS
    else:
        if not (isinstance(full["roughness"], (int, float)) and not isinstance(full["roughness"], bool)
                and math.isfinite(full["roughness"]) and 0.0 <= full["roughness"] <= 1.0):
            raise Refused("roughness must be between 0 and 1")
        if not (any(each.kind == "IMAGE" for each in items) and full["finish"] == "OWN"):
            raise Refused("roughness applies to image decals with finish='OWN' only; pass finish='OWN'")
        full["roughness"] = float(full["roughness"])
    if full["normal_strength"] is None:
        full["normal_strength"] = DEFAULT_NORMAL_STRENGTH
    else:
        if not (isinstance(full["normal_strength"], (int, float)) and not isinstance(full["normal_strength"], bool)
                and math.isfinite(full["normal_strength"]) and 0.0 <= full["normal_strength"] <= 10.0):
            raise Refused("normal_strength must be between 0 and 10")
        if not any(each.kind == "NORMAL" for each in items):
            raise Refused("normal_strength applies to relief/normal decals only")
        full["normal_strength"] = float(full["normal_strength"])
    for key in ("columns", "rows"):
        if not isinstance(full[key], int) or isinstance(full[key], bool) or full[key] < 1:
            raise Refused("%s must be a whole number of at least 1" % key)
    if len(items) > 1 and full["rows"] > len(items):
        raise Refused("rows %d is more than the set's %d pictures" % (full["rows"], len(items)))
    if copies(full) > MAX_COPIES:
        raise Refused("%d copies is more than %d" % (copies(full), MAX_COPIES))
    full["spacing"] = _vector(full, "spacing", 2, 0.0, MAX_SIZE)
    return full


def copies(spec):
    """How many decals a validated ``spec`` makes: one per picture of a set, else ``columns`` x ``rows``."""
    items = spec.get("items") or ()
    return len(items) if len(items) > 1 else spec["columns"] * spec["rows"]


def copy_offsets(spec, size):
    """Each copy's offset from the placement's centre in the surface frame (metres, u along the decal's width):
    a grid of ``columns`` x ``rows`` centred on ``offset``, ``spacing`` apart (the decal's size plus a tenth when
    spacing is 0)."""
    columns, rows = spec["columns"], spec["rows"]
    step_u = spec["spacing"][0] or size[0] * 1.1
    step_v = spec["spacing"][1] or size[1] * 1.1
    ou, ov = spec["offset"]
    return [(ou + (c - (columns - 1) / 2) * step_u, ov + (r - (rows - 1) / 2) * step_v)
            for r in range(rows) for c in range(columns)]


def default_size(item, host_diagonal, density=0.0):
    """A decal's size when none is given: a library item's height a tenth of the host's diagonal, its width by its
    aspect; a picture's from its pixels (``decal_sources.natural_sizes``)."""
    if item.image:
        from . import decal_sources
        return list(decal_sources.natural_sizes([item.pixels], host_diagonal, density)[0])
    height = max(float(host_diagonal), 1e-4) * 0.1
    return [height * item.aspect, height]
