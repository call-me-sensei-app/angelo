# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Colour spaces and views as the active OCIO configuration names them.

Blender 5.3 lets a Project switch the configuration at runtime, to ACES 1.3 or 2.0 among others (``ocio://``
URIs), and reopens a project on start-up. Those configurations have no colour space called "Non-Color" or "sRGB"
and no view called "Standard", so writing such a name raises and comparing with one misjudges. Every write and
comparison in the add-on goes through here instead (test_native_color_spaces.py refuses names elsewhere):

* ``mark_stored``: the stored values, drawn or read as they are, through the configuration's data role.
* ``mark_srgb``: sRGB-encoded colour, found as Blender finds it (``IMB_colormanagement_srgb_colorspace_name_get``):
  the interop IDs, then the common names of configurations without them, then the default byte role.
* ``view_untonemapped``: a view that shows display values as they are ("Standard", ACES's "Un-tone-mapped",
  "Raw").
* ``kind`` and ``fact_kind``: ``srgb``, ``data`` or ``other``, for rules that judge a colour space. A display is
  judged by ``web_tone.srgb_display``.

No ``bpy`` at import: the functions take Blender's settings objects.
"""

SRGB_INTEROP_IDS = ("srgb_rec709_scene", "srgb_rec709_display")
# Blender's own list for configurations without interop IDs (colormanagement.cc), in its order.
SRGB_NAMES = ("sRGB Encoded Rec.709 (sRGB)", "Utility - sRGB - Texture", "sRGB - Texture", "sRGB")
_OLDER_SRGB_NAMES = ("sRGB IEC61966-2.1",)   # Recognized as sRGB, never chosen.
UNTONEMAPPED_VIEWS = ("Standard", "Un-tone-mapped", "Raw")
# Facts recorded before kinds existed carry only the name, in Blender's own configuration.
_LEGACY_KINDS = {"sRGB": "srgb", "Non-Color": "data"}


def _first_accepted(settings, prop, candidates):
    """Set ``prop`` to the first of ``candidates`` the configuration has; whether one was. These enums are built by
    the configuration at runtime, so their item list is not readable outside a context: the setting itself answers."""
    for value in candidates:
        try:
            setattr(settings, prop, value)
            return True
        except (TypeError, ValueError):
            continue
    return False


def mark_stored(settings):
    """The configuration's data colour space: values are stored and drawn as they are."""
    settings.is_data = True


def _default_byte():
    """The default byte role's colour space: what a new 8-bit image gets."""
    import bpy
    image = bpy.data.images.new("Angelo colour space probe", 1, 1)
    try:
        return image.colorspace_settings.name
    finally:
        bpy.data.images.remove(image)


def mark_srgb(settings, default_byte=_default_byte):
    """The configuration's sRGB-encoded colour space, as Blender finds it."""
    if hasattr(settings, "interop_id") and _first_accepted(settings, "interop_id", SRGB_INTEROP_IDS):
        return
    if not _first_accepted(settings, "name", SRGB_NAMES):
        settings.name = default_byte()


def kind(settings):
    """``data``, ``srgb`` or ``other``."""
    if getattr(settings, "is_data", False):
        return "data"
    name = getattr(settings, "name", "")
    if getattr(settings, "interop_id", "NONE") in SRGB_INTEROP_IDS or name in SRGB_NAMES + _OLDER_SRGB_NAMES:
        return "srgb"
    return "other"


def fact_kind(fact):
    """The kind a recorded image fact names: its ``colorspace_kind``, else its colour space's name in Blender's own
    configuration (facts recorded before kinds existed)."""
    return fact.get("colorspace_kind") or _LEGACY_KINDS.get(fact.get("colorspace"), "other")


def view_untonemapped(view_settings):
    """Set a view that shows display values as they are; False (view unchanged) when the configuration has none."""
    return _first_accepted(view_settings, "view_transform", UNTONEMAPPED_VIEWS)


# VFX Cinema Camera Log IDT candidates: (exact_synonyms, fallback_candidates).
# Every primary entry matches Blender 5.3's bundled ``release/datafiles/colormanagement/config.ocio``.
VFX_LOG_EXACT = {
    "LINEAR_EXR": ("Linear Rec.709", "Linear BT.709", "scene_linear", "Linear", "ACEScg"),
    "ACESCG": ("ACEScg", "ACES - ACEScg"),
    "SRGB": SRGB_NAMES,
    "ARRI_LOGC4": ("ARRI LogC4", "Input - ARRI - LogC4", "LogC4"),
    "ARRI_LOGC3": ("ARRI LogC3 (EI800)", "ARRI LogC3 (EI 800)", "Input - ARRI - V3 LogC (EI800) - Wide Gamut", "ARRI LogC3"),
    "SONY_SLOG3": ("S-Log3 S-Gamut3.Cine", "S-Log3 S-Gamut3", "Sony S-Log3 S-Gamut3.Cine", "Input - Sony - S-Log3 - S-Gamut3.Cine", "S-Log3"),
    "RED_LOG3G10": ("Log3G10 REDWideGamutRGB", "RED Log3G10 REDWideGamutRGB", "Input - RED - REDLog3G10 - REDWideGamutRGB", "Log3G10"),
    "CANON_LOG2": ("CanonLog2 CinemaGamut D55", "Canon Log 2 Cinema Gamut", "Input - Canon - Canon-Log2 - Cinema Gamut Daylight", "Canon Log 2"),
    "APPLE_LOG": ("Apple Log", "Apple Log 2", "Input - Apple - Apple Log"),
}
VFX_LOG_FALLBACKS = {
    "LINEAR_EXR": ("Raw",),
    "ACESCG": ("Linear Rec.709", "Raw"),
    "ARRI_LOGC4": ("ARRI LogC3 (EI800)", "Raw"),
    "ARRI_LOGC3": ("ARRI LogC4", "Raw"),
    "SONY_SLOG3": ("Raw",),
    "RED_LOG3G10": ("Raw",),
    "CANON_LOG2": ("CanonLog3 CinemaGamut D55", "Raw"),
    "APPLE_LOG": ("Raw",),
}
VFX_LOG_CANDIDATES = {
    k: tuple(VFX_LOG_EXACT[k]) + tuple(VFX_LOG_FALLBACKS.get(k, ()))
    for k in VFX_LOG_EXACT
}

# VFX View Transform profiles: (exact_synonyms, fallback_candidates) matching Blender 5.3 config.ocio.
VFX_VIEW_EXACT = {
    "ACES_2_0": ("ACES 2.0", "ACES 2.0 - SDR 100 nits (Rec.709)"),
    "ACES_1_3": ("ACES 1.3", "ACES 1.3 - SDR 100 nits (Rec.709)", "ACES 1.0 - SDR Video"),
    "AGX": ("AgX",),
    "STANDARD": UNTONEMAPPED_VIEWS,
}
VFX_VIEW_FALLBACKS = {
    "ACES_2_0": ("ACES 1.3", "AgX", "Standard"),
    "ACES_1_3": ("ACES 2.0", "AgX", "Standard"),
    "AGX": ("ACES 2.0", "Standard"),
    "STANDARD": ("Raw",),
}
VFX_VIEW_PROFILES = {
    k: tuple(VFX_VIEW_EXACT[k]) + tuple(VFX_VIEW_FALLBACKS.get(k, ()))
    for k in VFX_VIEW_EXACT
}


def apply_vfx_log_profile(settings, log_profile):
    """Apply the best matching OCIO input colorspace for ``log_profile``; returns ``(applied_name, exact_match)``."""
    prof = str(log_profile or "LINEAR_EXR").strip().upper()
    if prof == "SRGB":
        mark_srgb(settings)
        return getattr(settings, "name", ""), True
    exact_cands = VFX_LOG_EXACT.get(prof, VFX_LOG_EXACT["LINEAR_EXR"])
    for cand in exact_cands:
        if _first_accepted(settings, "name", (cand,)):
            return getattr(settings, "name", cand), True
    for cand in VFX_LOG_FALLBACKS.get(prof, ("Raw",)):
        if _first_accepted(settings, "name", (cand,)):
            return getattr(settings, "name", cand), False
    mark_stored(settings)
    return getattr(settings, "name", ""), False


def apply_vfx_view_profile(view_settings, ocio_profile):
    """Select the best matching view transform for ``ocio_profile``; returns ``(applied_name, exact_match)``."""
    prof = str(ocio_profile or "ACES_2_0").strip().upper()
    exact_cands = VFX_VIEW_EXACT.get(prof, VFX_VIEW_EXACT["AGX"])
    for cand in exact_cands:
        if _first_accepted(view_settings, "view_transform", (cand,)):
            return getattr(view_settings, "view_transform", cand), True
    for cand in VFX_VIEW_FALLBACKS.get(prof, ("Standard",)):
        if _first_accepted(view_settings, "view_transform", (cand,)):
            return getattr(view_settings, "view_transform", cand), False
    return getattr(view_settings, "view_transform", ""), False


def working_colorspace_name(view_settings=None):
    """Return the linear working colorspace label appropriate for exported Nuke/Fusion comp scripts."""
    vt = str(getattr(view_settings, "view_transform", "") or "").lower()
    if "aces" in vt:
        return "ACEScg"
    return "Linear Rec.709"


def inspect_ocio_view(view_settings, display_settings=None):
    """Read-only summary of active display/view transform and ACES-vs-AgX classification."""
    vt = str(getattr(view_settings, "view_transform", "") or "")
    look = str(getattr(view_settings, "look", "") or "")
    disp = str(getattr(display_settings, "display_device", "") or "") if display_settings is not None else ""
    vlow = vt.lower()
    if "aces" in vlow:
        family = "ACES"
    elif "agx" in vlow:
        family = "AGX"
    elif "filmic" in vlow:
        family = "FILMIC"
    else:
        family = "OTHER"
    return {
        "display_device": disp,
        "view_transform": vt,
        "look": look,
        "exposure": float(getattr(view_settings, "exposure", 0.0) or 0.0),
        "gamma": float(getattr(view_settings, "gamma", 1.0) or 1.0),
        "family": family,
        "working_space": working_colorspace_name(view_settings),
    }
