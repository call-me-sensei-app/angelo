# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Sky and Sun card's Weather and Star row and its keys (``sky_card``; doc/angelo/sky_atmosphere.rst, "The card",
"Looks", "The star", "Keys"). Split from ``sky_card`` by the 500-line rule; pure layout and state, no Blender."""

from . import sky_keys, sky_looks, sky_spec, sky_star
from .ui_text import iface_, n_

WEATHER, STAR = n_("Weather"), n_("Star")
LOOK_LABELS = {"NONE": n_("Custom", "Angelo"), "CLEAR": n_("Clear Day", "Angelo"), "CRISP": n_("Crisp", "Angelo"),
               "FAIR": n_("Fair Weather", "Angelo"), "PARTLY_CLOUDY": n_("Partly Cloudy", "Angelo"),
               "OVERCAST": n_("Overcast", "Angelo"), "SUMMER_HAZE": n_("Summer Haze", "Angelo"),
               "DUST": n_("Dust", "Angelo"), "MORNING_MIST": n_("Morning Mist", "Angelo"), "FOG": n_("Fog", "Angelo"),
               "STORM": n_("Storm", "Angelo"), "WHITEOUT": n_("Whiteout", "Angelo")}   # As sky_ui's items.
STAR_LABELS = {"SUN": n_("Sun", "Angelo"), "BLUE_STAR": n_("Blue Star", "Angelo"),
               "WHITE_STAR": n_("White Star", "Angelo"), "YELLOW_WHITE_STAR": n_("Yellow-White Star", "Angelo"),
               "ORANGE_DWARF": n_("Orange Dwarf", "Angelo"), "RED_DWARF": n_("Red Dwarf", "Angelo")}
KEY = n_("Key at Frame {frame}")
# A key whose sun is stated directly (an agent's or a script's): its height and direction, no place or clock.
SUN_STATED = n_("A stated sun: {elevation}° high, from {azimuth}°\u00a0({compass})")
# Keys whose sun turns more than half a turn between the samples a timeline can hold (sky_keys._unshown).
UNSHOWN = n_("Between frames {first} and {last} the sun turns too fast to be shown: put those keys closer in time")


def unshown_text(receipt):
    """The card's and the operator's warning for the first span the keys cannot show, translated; "" for none."""
    spans = (receipt or {}).get("unshown") or ()
    return iface_(UNSHOWN, first=spans[0][0], last=spans[0][1]) if spans else ""
KEYED = n_("Keyed at frames {frames}: the sky moves between its keys")
GAP = 12   # Between the two columns.


def keyed_start(applied, current):
    """(the request the card shows, the keyed frames): a keyed sky shows its key at or before ``current`` (the first
    key before any), a still sky itself."""
    if not (isinstance(applied, dict) and isinstance(applied.get("keys"), list)):
        return applied, ()
    try:
        keys = sky_keys.expand(applied)
    except sky_spec.SkyError:
        return None, ()
    before = [request for frame, request in keys if frame <= current]
    return (before[-1] if before else keys[0][1]), tuple(frame for frame, _r in keys)


def start(card, applied):
    """The card's Weather and Star from the request it shows; what each control showed is kept, so a key edited
    keeps every field whose control the person left alone (``key_request``)."""
    look, star = applied.get("look"), applied.get("star")
    card.look = look if isinstance(look, str) and look in sky_looks.LOOKS else "NONE"
    card.star = star if isinstance(star, str) and star in sky_star.STARS else "SUN"
    card.look_open = card.star_open = False
    card.shown = dict(applied)
    card.initial = _controls(card)
    card.touched = set()


# A pick in one of these lists or toggles is the person's choice even when it names what the card opened on (Sun over
# a 4,000 K sky, Clear over a numeric cover): ``edited`` states it (review of e00d22477a4).
TOUCHES = {"look": "look", "star": "star", "clouds": "clouds", "haze": "haze", "moment": "when", "night": "night"}


def touch(card, action):
    """Remember that the person chose a value of ``action``'s control (``TOUCHES``)."""
    if action in TOUCHES:
        card.touched = getattr(card, "touched", set()) | {TOUCHES[action]}


def _controls(card):
    return {"place": card.place.text.strip(), "date": card.date.text.strip(),
            "when": (card.moment, card.time.text.strip()), "look": card.look, "clouds": card.clouds,
            "haze": card.haze, "star": card.star, "night": card.night}


def key_request(card, request):
    """The whole keyed request with the card's choices as the key at its frame (``edited``), joined to the keys the
    card opened with (never the scene's live state, which a preview may have changed)."""
    return sky_keys.merge(card.applied, dict(edited(card, request), key=card.current))


def still_request(card, request):
    """The still sky Apply puts on (and the preview shows): with a sky open, that sky as the person edited it
    (``edited``: what the card cannot show, a stated sun, its north, a UTC offset, kept), so Apply and Key at Frame put
    on the same sun; with none, the card's choices (``request``)."""
    return edited(card, request) if card.shown else request


def edited(card, request):
    """The sky the card opened on (the key shown, or the still sky; ``request`` with no sky open), changed only where
    the person changed a control: the place, the date and the time (a directly stated sun stays one until one of them
    changes); the look (all the weather, stated in full: a look or ``NONE`` with clouds and haze); the clouds (the
    cover only, its deck's height kept); the haze (with its visibility); the star (stated in full, so a default star
    never wins); the night."""
    now = _controls(card)
    # The key starts from the sky the card opened on (the key shown, or the still sky), keeping what the card cannot
    # show (a stated UTC offset, a directly stated sun, the resolver's own defaults where the sky named none); with no
    # sky open, every choice is stated.
    own = {name: value for name, value in (card.shown or {}).items() if name != "animate"}
    touched = getattr(card, "touched", set())
    changed = {name for name, value in now.items()
               if not own or name in touched or value != card.initial.get(name)}
    when = changed & {"place", "date", "when"}
    if when and "sun" in own:   # A directly stated sun made a dated sky: place, date and time all as the card shows.
        own.pop("sun")
        when = {"place", "date", "when"}
    if "place" in when:
        own["place"] = request["place"]
    if "date" in when:
        own["date"] = request["date"]
    if "when" in when:
        for name in ("time", "moment"):
            own.pop(name, None)
        own.update({name: request[name] for name in ("time", "moment") if name in request})
    if "look" in changed:
        for name in ("look",) + tuple(k for group in sky_looks.GROUPS for k in group):
            own.pop(name, None)
        own["look"] = card.look
        if card.look == "NONE":
            own.update(clouds=card.clouds, haze=card.haze)
    elif card.look == "NONE":
        if "clouds" in changed:
            own["clouds"] = card.clouds
        if "haze" in changed:
            for name in ("visibility", "haze_height"):
                own.pop(name, None)
            own["haze"] = card.haze
    if "star" in changed:
        for name in ("star", "sun_temperature", "limb_darkening"):
            own.pop(name, None)
        own["star"] = card.star
    if "night" in changed:
        own["night"] = request["night"]
    return own


def key_shown(card, keyed):
    """The key the card adds, resolved as the keyed sky will have it (its defaults included): the one request the
    preview's sun line and Key at Frame both use."""
    return dict(sky_keys.expand(keyed))[card.current]


def fields(card):
    """The request's look and star fields (clouds and haze go with Custom only: ``sky_card.request``)."""
    request = {"look": card.look} if card.look != "NONE" else {}
    if card.star != "SUN":
        request["star"] = card.star
    return request


def draw(b, card):
    """Weather and Star share a row, two columns, so the card grows by one row only."""
    top, column = b.y, (b.inner - GAP * b.s) / 2.0
    looks = [(name, iface_(LOOK_LABELS[name], "Angelo")) for name in ("NONE",) + sky_looks.LOOK_ORDER]
    b.select("look_open", None, looks, card.look,
             open=lambda: card.phase == "compose" and not card.fold.folded and card.look_open,
             label=iface_(WEATHER), option_action="look", close_action="look_close", x=b.pad, width=column)
    bottom, b.y = b.y, top
    b.select("star_open", None, [(name, iface_(STAR_LABELS[name], "Angelo")) for name in sky_star.STAR_ORDER],
             card.star, open=lambda: card.phase == "compose" and not card.fold.folded and card.star_open,
             label=iface_(STAR), option_action="star", close_action="star_close",
             x=b.pad + column + GAP * b.s, width=column)
    b.y = max(b.y, bottom)


def words(card, cloud_labels, haze_labels):
    """The weather and the star for the folded title: the look, else the clouds and any haze; a star not the sun."""
    if card.look != "NONE":
        result = [iface_(LOOK_LABELS[card.look], "Angelo")]
    else:
        result = [iface_(cloud_labels[card.clouds], "Angelo")]
        if card.haze != "CLEAR":
            result.append(iface_(haze_labels[card.haze], "Angelo"))
    if card.star != "SUN":
        result.append(iface_(STAR_LABELS[card.star], "Angelo"))
    return result


def keyed_line(card):
    return iface_(KEYED, frames=", ".join(str(f) for f in card.keyed_frames)) if card.keyed_frames else ""


def act(card, action, value):
    """True when ``action`` is the row's."""
    if action == "look_open":
        keep = not card.look_open
        card._close_lists(clear_edits=True)
        card.look_open = keep
    elif action == "look_close":
        card.look_open = False
    elif action == "look":
        card.look, card.look_open = value, False
        if value != "NONE":
            card.open_choice = None
    elif action == "star_open":
        keep = not card.star_open
        card._close_lists(clear_edits=True)
        card.star_open = keep
    elif action == "star_close":
        card.star_open = False
    elif action == "star":
        card.star, card.star_open = value, False
    else:
        return False
    return True
