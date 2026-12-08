# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Whether a face's landmarks can be trusted without a look (doc/angelo/face_expressions.rst, "Checks"). numpy only.

Every other check measures the shapes against the landmarks; this one measures the landmarks' own evidence, so a
rig made on the wrong spot (markers on a fringe, a face read sideways) fails loudly instead of passing. The hand
tool always shows the markers to a person; the agent has no person looking, so the check is in the record and the
receipt, and the guide tells the agent to stop and show the markers when it fails.

Trust is decided by who vouched for a landmark, never by how far it moved (v5 break-it review, M1): a landmark
where the proposal put it carries the proposal's evidence; one the person confirmed (``confirmed``: the guarded
Markers Look Right, ``face_rig_confirm.confirm_markers``) is theirs; anything else was set by a caller (landmarks
given as a parameter, a marker moved by anyone, a script included) and is not checked. A given way the face looks is the
caller's too. Only real doubts fail the check (False); what is only unchecked leaves it unknown (None), which the
receipt also counts as not passed.

The record (``face_rig_ops``: the head's ``angelo_face_status``) holds where each landmark was proposed, how it was
found, how the way the face looks was chosen, how the eyes were read and what the person confirmed.
"""

import numpy as np

from .face_rig_spec import REQUIRED

MOVED = 0.02           # Eye spacings: a landmark this far from a place is no longer at it.
FACING_MARGIN = 0.5    # Evidence: with no feet to go by, the chosen side shows one feature more than the other.
LID_RELIEF = 0.05      # Eye spacings (about 3 mm on an adult): a lid bulge read as an eye stands at least this.
EYES = frozenset({"EYE_L", "EYE_R"})


def spacing(points):
    """The eye spacing of ``points`` {name: point}: the unit every tolerance here is in (1.0 when it cannot be read)."""
    try:
        return float(np.linalg.norm(np.subtract(points["EYE_L"], points["EYE_R"]))) or 1.0
    except (KeyError, TypeError, ValueError):
        return 1.0


def at(points, places, unit):
    """The names in ``points`` that stand within ``MOVED`` eye spacings of their place in ``places``."""
    places = places or {}
    return {name for name, point in points.items()
            if places.get(name) is not None and np.linalg.norm(np.subtract(point, places[name])) <= MOVED * unit}


def to_check(record, now, statuses):
    """{marker: "guessed" | "set"} for every marker the person should look at, the card's rows and its notice alike
    (UI audit FR-8): placed by proportion and still there, or moved off its proposed place (by the person or a
    script); none they confirmed where it stands. ``now`` {name: point}, ``statuses`` {name: FOUND/GUESSED/SET}."""
    record = record or {}
    unit = spacing(now)
    person = at(now, record.get("confirmed"), unit)
    here = at(now, record.get("proposed"), unit) if record.get("proposed") else set(now)
    out = {}
    for name in now:
        if name in person:
            continue
        if name not in here:
            out[name] = "set"
        elif statuses.get(name) == "GUESSED":
            out[name] = "guessed"
    return out


def check(record, used):
    """{"name": "landmarks_trusted", "passed", "detail", "doubts", "items"} for ``used`` landmarks {name: point}
    (head space) against the proposal ``record``. ``items`` are the same findings as data for the card:
    {"kind": "guessed"|"feet"|"unclear"|"lids"|"set"|"forward", "names", "value"}; ``doubts`` their English text."""
    record = record or {}
    unit = spacing(used)
    person = at(used, record.get("confirmed"), unit)
    proposed = record.get("proposed")
    items = []
    if not proposed:
        unchecked = sorted(set(used) - person)
        if unchecked:
            items.append({"kind": "set", "names": unchecked})
    else:
        here = at(used, proposed, unit)
        status = record.get("status", {})
        guessed = [name for name in REQUIRED if status.get(name) == "GUESSED" and name in here and name not in person]
        if guessed:
            items.append({"kind": "guessed", "names": guessed})
        if not EYES <= person:   # The person who confirmed both eyes vouched for the way the face looks.
            facing = record.get("facing")
            margin = (facing or {}).get("margin", 0.0)
            if facing is None:
                items.append({"kind": "forward"})
            elif facing.get("feet") and margin < 0.0:
                items.append({"kind": "feet", "value": margin})
            elif not facing.get("feet") and margin < FACING_MARGIN:
                items.append({"kind": "unclear", "value": margin})
            eyes = record.get("eyes") or {}
            relief = eyes.get("relief") or 0.0
            if eyes.get("by") == "lids" and EYES <= here and relief < LID_RELIEF:
                items.append({"kind": "lids", "value": relief})
        unchecked = sorted(set(used) - here - person)
        if unchecked:
            items.append({"kind": "set", "names": unchecked})
    doubts = [_english(item) for item in items]
    real = [item for item in items if item["kind"] not in {"set", "forward"}]
    passed = False if real else (None if items else True)
    if passed:
        detail = "every required landmark found on the mesh or confirmed by the person, and the way the face looks " \
                 "is clear"
    else:
        detail = "; ".join(doubts)
    return {"name": "landmarks_trusted", "passed": passed, "doubts": doubts, "items": items, "detail": detail}


def _english(item):
    """An item as the agent's record says it (English, as every record note is)."""
    kind, names = item["kind"], ", ".join(item.get("names", ()))
    if kind == "guessed":
        return "placed by proportion, not found on the mesh: " + names
    if kind == "feet":
        return "the feet and the face's own features disagree on the way it looks (margin %.2f)" % item["value"]
    if kind == "unclear":
        return "the way the face looks is unclear: its evidence over the other side's is %.2f, under %.2f" \
               % (item["value"], FACING_MARGIN)
    if kind == "lids":
        return "the eyes were read from lid bulges only %.3f eye spacings high, under %.2f" \
               % (item["value"], LID_RELIEF)
    if kind == "forward":
        return "the way the face looks was given, not found: not checked"
    return "set by the caller (given, or a marker moved), not found and not confirmed by the person: " + names


def confirm(record, markers):
    """``record`` with the person's confirmation of ``markers`` {name: point} (their places now): Markers Look Right."""
    out = dict(record or {})
    out["confirmed"] = {name: [round(float(c), 7) for c in point] for name, point in markers.items()}
    return out
