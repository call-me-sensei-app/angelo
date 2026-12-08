# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The build-accuracy tests: everyday requests that name things and state their sizes, counts and places.

Each is a mini one-shot test (``oneshot_minis``: one message on the factory scene, no reference image, no still)
whose checks (``oneshot_fact_checks``) read back what the request states: that the things it names exist under those
names, as many as it asks for, at the sizes and in the places it gives. They measure how often a finished scene
matches what was asked (doc/angelo/oneshot_tests.rst, "Build-accuracy tests"), so every check carries the ``fact``
it tests: ``name``, ``count``, ``size`` or ``place``.

Two sets, fixed before any measurement:

* ``DEVELOP``: requests a change may be developed and diagnosed on (asked why on each miss);
* ``HELD_OUT``: requests never developed on. Only a before/after comparison reads them, with both arms run the same
  way, and nobody reads their transcripts to shape a change.

Requests span unrelated subjects, units (m, cm, mm) and eight languages, because a request's facts are stated in
the person's language. Tolerances absorb measurement error only: 1 cm or 1 % for an exact size (whichever is
larger), 10 % for "about". Ground truths are plain boxes and cylinders that satisfy the checks; nothing is shown to
the model.
"""

import re

import scenario_build_kit as kit

# A request is bigger than a mini's (a room, a ten-step stair), so its one turn may take up to ten minutes.
LIMITS = {"wall_s": 600.0, "job_wait_s": 0.0, "cost_usd": 5.0}
# The review render's views: the requests place things up to about 12 m from the origin.
CAMERAS = {
    "front": {"location": (0.0, -60.0, 3.0), "target": (0.0, 0.0, 3.0), "ortho_scale": 30.0, "role": "reference",
              "label": "Front (orthographic, looking +Y)"},
    "side": {"location": (60.0, 0.0, 3.0), "target": (0.0, 0.0, 3.0), "ortho_scale": 30.0, "role": "reference",
             "label": "Side (orthographic, looking -X)"},
    "top": {"location": (0.0, 0.0, 60.0), "target": (0.0, 0.0, 0.0), "ortho_scale": 30.0, "role": "reference",
            "label": "Top (orthographic, +Y up)"},
    "hero": {"location": (22.0, -22.0, 15.0), "target": (2.0, 2.0, 1.0), "lens": 35.0, "role": "reference",
             "label": "Three-quarter view of the whole build"},
}


def exact(value):
    tolerance = max(0.01, 0.01 * abs(value))
    return [round(value - tolerance, 4), round(value + tolerance, 4)]


def about(value):
    return [round(value * 0.9, 4), round(value * 1.1, 4)]


def named(name):
    return {"name": name}


def things(name, count, fact=None):
    fact = fact or ("count" if count > 1 else "name")
    what = "one object named '%s'" % name if count == 1 else "%d objects named '%s'" % (count, name)
    return {"kind": "things", "target": named(name), "count": [count, count], "fact": fact, "label": what}


def size(name, label, **rules):
    return {"kind": "size", "target": named(name), "fact": "size", "label": label, **rules}


def place(name, label, **rules):
    return {"kind": "place", "target": named(name), "fact": "place", "label": label, **rules}


def fact(kind, name, label, fact_name="place", **rules):
    return {"kind": kind, "target": named(name), "fact": fact_name, "label": label, **rules}


ON_FLOOR = [-0.01, 0.01]


def finish(checks, names):
    """Every check of a request learns the request's other named things (``oneshot_fact_checks`` bounds)."""
    for check in checks:
        target = check.get("target", {})
        if "name" in target:
            check.setdefault("others", [named(other) for other in names if other != target["name"]])
    return checks


def box(bpy, name, size_xyz, centre):
    return kit.box_object(bpy, name, size_xyz, centre)


def cylinder(bpy, name, diameter, height, bottom_centre):
    vertices, faces = kit.cylinder_geometry(diameter / 2, height, segments=32)
    x, y, z = bottom_centre
    return kit.mesh_object(bpy, name, vertices, faces, (x, y, z + height / 2))


# ---------------------------------------------------------------- the develop set

def _desk(bpy):
    box(bpy, "Desk", (1.6, 0.8, 0.75), (3, 0, 0.375))
    cylinder(bpy, "Desk Lamp", 0.15, 0.45, (3.4, 0.1, 0.75))


def _dining(bpy):
    cylinder(bpy, "Table", 1.2, 0.74, (0, 0, 0))
    for x, y in ((1.0, 0), (-1.0, 0), (0, 1.0), (0, -1.0)):
        box(bpy, "Chair", (0.45, 0.45, 0.9), (x, y, 0.45))


def _room(bpy):
    box(bpy, "Floor", (6, 4, 0.1), (0, 0, -0.05))
    for size_xyz, centre in (((6, 0.2, 2.7), (0, 1.9, 1.35)), ((6, 0.2, 2.7), (0, -1.9, 1.35)),
                             ((0.2, 3.6, 2.7), (2.9, 0, 1.35)), ((0.2, 3.6, 2.7), (-2.9, 0, 1.35))):
        box(bpy, "Wall", size_xyz, centre)


def _shelf(bpy):
    box(bpy, "Regal", (0.9, 0.3, 1.8), (-3, 0, 0.9))
    for index in range(5):
        box(bpy, "Fachboden", (0.86, 0.28, 0.02), (-3, 0, 0.1 + index * 0.4))


def _lamps(bpy):
    for index in range(5):
        cylinder(bpy, "Street Lamp", 0.2, 4.0, (-6 + 3 * index, 2, 0))


def _counter(bpy):
    box(bpy, "Counter", (3, 0.6, 0.9), (0, -2, 0.45))
    cylinder(bpy, "Bowl", 0.3, 0.12, (0, -2, 0.9))


def _planter(bpy):
    box(bpy, "Planter", (2, 1, 0.4), (0, 3, 0.2))
    for x in (-0.6, 0, 0.6):
        cylinder(bpy, "Shrub", 0.4, 0.5, (x, 3, 0.3))


def _stage(bpy):
    box(bpy, "Escenario", (8, 5, 1), (0, 0, 0.5))
    for x in (-3.5, 3.5):
        box(bpy, "Altavoz", (0.6, 0.5, 1.5), (x, -2, 1.75))


def _bench(bpy):
    box(bpy, "Bench", (1.8, 0.6, 0.8), (0, 3, 0.4))
    cylinder(bpy, "Bin", 0.4, 0.6, (1.6, 3, 0))


def _crates(bpy):
    for index in range(3):
        box(bpy, "Crate", (1.2, 1.2, 1.2), (-4, -4, 0.6 + 1.2 * index))


DEVELOP = {
    "desk": {
        "language": "en", "title": "A named desk with a lamp on it",
        "prompt": ("Put a desk named 'Desk' on the floor with its centre at x = 3, y = 0: 1.6 m long, 0.8 m deep and "
                   "0.75 m tall. On the desk, add a lamp named 'Desk Lamp' that is 0.45 m tall."),
        "names": ("Desk", "Desk Lamp"), "build": _desk,
        "checks": [things("Desk", 1), size("Desk", "the desk is 1.6 x 0.8 m and 0.75 m tall", long=exact(1.6),
                                           short=exact(0.8), height=exact(0.75)),
                   place("Desk", "the desk stands on the floor centred at (3, 0)", bottom=ON_FLOOR, centre=[3, 0]),
                   things("Desk Lamp", 1), size("Desk Lamp", "the lamp is 0.45 m tall", height=exact(0.45)),
                   fact("on", "Desk Lamp", "the lamp stands on the desk", on=named("Desk"))]},
    "dining": {
        "language": "en", "title": "A round table with four chairs",
        "prompt": ("Add a round dining table named 'Table', 1.2 m across and 0.74 m high, standing on the floor at the "
                   "origin, with four chairs named 'Chair' around it, each 0.9 m tall."),
        "names": ("Table", "Chair"), "build": _dining,
        "checks": [things("Table", 1), size("Table", "the table is 1.2 m across and 0.74 m high", across=exact(1.2),
                                            height=exact(0.74)),
                   place("Table", "the table stands on the floor at the origin", bottom=ON_FLOOR, centre=[0, 0]),
                   things("Chair", 4), size("Chair", "each chair is 0.9 m tall", height=exact(0.9)),
                   place("Chair", "the chairs stand on the floor around the table", bottom=ON_FLOOR, **{
                       "from": [0, 0], "distance": [0.6, 1.8]})]},
    "room": {
        "language": "en", "title": "A 6 x 4 m room with four walls",
        "prompt": ("Build a room on a floor named 'Floor' that is 6 m by 4 m, with its top surface at z = 0 and centred "
                   "on the origin. Add four walls named 'Wall', each 0.2 m thick and 2.7 m high, standing on the "
                   "floor along its four edges."),
        "names": ("Floor", "Wall"), "build": _room,
        "checks": [things("Floor", 1), size("Floor", "the floor is 6 x 4 m", long=exact(6), short=exact(4)),
                   place("Floor", "the floor's top is at z = 0, centred on the origin", top=[-0.01, 0.01],
                         centre=[0, 0]),
                   things("Wall", 4), size("Wall", "each wall is 0.2 m thick and 2.7 m high", short=exact(0.2),
                                           height=exact(2.7)),
                   place("Wall", "the walls stand on the floor", bottom=ON_FLOOR),
                   size("Wall", "the walls run along the floor's edges", union=True, long=[5.98, 6.42],
                        short=[3.98, 4.42])]},
    "shelf": {
        "language": "de", "title": "Ein Bücherregal mit fünf Fachböden",
        "prompt": ("Stelle ein Bücherregal namens 'Regal' auf den Boden, 0,9 m breit, 0,3 m tief und 1,8 m hoch, mit "
                   "seiner Mitte bei x = -3, y = 0. Es soll fünf Einlegeböden haben, jeder als eigenes Objekt namens "
                   "'Fachboden'."),
        "names": ("Regal", "Fachboden"), "build": _shelf,
        "checks": [things("Regal", 1), size("Regal", "the bookcase is 0.9 x 0.3 m and 1.8 m tall", long=exact(0.9),
                                            short=exact(0.3), height=exact(1.8)),
                   place("Regal", "the bookcase stands on the floor centred at (-3, 0)", bottom=ON_FLOOR,
                         centre=[-3, 0]),
                   things("Fachboden", 5),
                   fact("on", "Fachboden", "the shelves are inside the bookcase", on=named("Regal"), inside=True)]},
    "lamps": {
        "language": "en", "title": "Five street lamps in a row",
        "prompt": ("Line up five street lamps named 'Street Lamp' along the X axis, each 4 m tall, standing on the "
                   "ground 3 m apart, the first at (-6, 2) and the rest continuing in +X."),
        "names": ("Street Lamp",), "build": _lamps,
        "checks": [things("Street Lamp", 5), size("Street Lamp", "each lamp is 4 m tall", height=exact(4)),
                   place("Street Lamp", "the lamps stand on the ground", bottom=ON_FLOOR),
                   fact("at", "Street Lamp", "the lamps stand at x = -6, -3, 0, 3, 6 on y = 2", radius=0.15,
                        points=[[-6, 2], [-3, 2], [0, 2], [3, 2], [6, 2]])]},
    "counter": {
        "language": "ja", "title": "キッチンカウンターとボウル",
        "prompt": ("キッチンカウンター「Counter」を床の上に作ってください。長さ3 m、奥行き0.6 m、高さ0.9 mです。"
                   "その上に直径0.3 mの丸いボウル「Bowl」を置いてください。"),
        "names": ("Counter", "Bowl"), "build": _counter,
        "checks": [things("Counter", 1), size("Counter", "the counter is 3 x 0.6 m and 0.9 m tall", long=exact(3),
                                              short=exact(0.6), height=exact(0.9)),
                   place("Counter", "the counter stands on the floor", bottom=ON_FLOOR),
                   things("Bowl", 1), size("Bowl", "the bowl is 0.3 m across", across=exact(0.3)),
                   fact("on", "Bowl", "the bowl stands on the counter", on=named("Counter"))]},
    "planter": {
        "language": "en", "title": "A raised bed with three shrubs",
        "prompt": ("Make a raised garden bed named 'Planter', 2 m by 1 m and 0.4 m high, on the ground, and plant "
                   "three shrubs named 'Shrub' in it, each about 0.5 m tall."),
        "names": ("Planter", "Shrub"), "build": _planter,
        "checks": [things("Planter", 1), size("Planter", "the bed is 2 x 1 m and 0.4 m high", long=exact(2),
                                              short=exact(1), height=exact(0.4)),
                   place("Planter", "the bed stands on the ground", bottom=ON_FLOOR),
                   things("Shrub", 3), size("Shrub", "each shrub is about 0.5 m tall", height=about(0.5)),
                   fact("on", "Shrub", "the shrubs are planted in the bed", on=named("Planter"), inside=True)]},
    "stage": {
        "language": "es", "title": "Un escenario con dos altavoces",
        "prompt": ("Crea un escenario llamado 'Escenario' de 8 m de ancho, 5 m de fondo y 1 m de alto, apoyado en el "
                   "suelo y centrado en el origen. Encima, coloca dos altavoces llamados 'Altavoz', de 1,5 m de alto "
                   "cada uno."),
        "names": ("Escenario", "Altavoz"), "build": _stage,
        "checks": [things("Escenario", 1), size("Escenario", "the stage is 8 x 5 m and 1 m high", long=exact(8),
                                                short=exact(5), height=exact(1)),
                   place("Escenario", "the stage stands on the floor at the origin", bottom=ON_FLOOR, centre=[0, 0]),
                   things("Altavoz", 2), size("Altavoz", "each speaker is 1.5 m tall", height=exact(1.5)),
                   fact("on", "Altavoz", "the speakers stand on the stage", on=named("Escenario"))]},
    "bench": {
        "language": "en", "title": "A park bench and a litter bin, in centimetres",
        "prompt": ("Add a park bench named 'Bench', 180 cm long, 60 cm deep and 80 cm tall, on the ground, and a "
                   "litter bin named 'Bin', 60 cm tall, standing on the ground with a 50 cm gap between it and the end "
                   "of the bench."),
        "names": ("Bench", "Bin"), "build": _bench,
        "checks": [things("Bench", 1), size("Bench", "the bench is 1.8 x 0.6 m and 0.8 m tall", long=exact(1.8),
                                            short=exact(0.6), height=exact(0.8)),
                   place("Bench", "the bench stands on the ground", bottom=ON_FLOOR),
                   things("Bin", 1), size("Bin", "the bin is 0.6 m tall", height=exact(0.6)),
                   place("Bin", "the bin stands on the ground", bottom=ON_FLOOR),
                   fact("gap", "Bin", "a 0.5 m gap between the bin and the bench", to=named("Bench"),
                        gap=[0.48, 0.52])]},
    "crates": {
        "language": "en", "title": "Three stacked crates",
        "prompt": ("Stack three wooden crates named 'Crate', each a 1.2 m cube, in one column at x = -4, y = -4: the "
                   "bottom one on the ground and each of the others resting on the one below."),
        "names": ("Crate",), "build": _crates,
        "checks": [things("Crate", 3), size("Crate", "each crate is a 1.2 m cube", long=exact(1.2), short=exact(1.2),
                                            height=exact(1.2)),
                   fact("at", "Crate", "the crates stack at (-4, -4) from the ground up", radius=0.05,
                        points=[[-4, -4, 0], [-4, -4, 1.2], [-4, -4, 2.4]])]},
}

from oneshot_accuracy_held_out import HELD_OUT  # noqa: E402  (kept apart: never developed on)

REQUESTS = {**{"acc-" + key: dict(value, set="develop") for key, value in DEVELOP.items()},
            **{"acc-" + key: dict(value, set="held_out") for key, value in HELD_OUT.items()}}
for _request in REQUESTS.values():
    finish(_request["checks"], _request["names"])
IDS = tuple(REQUESTS)
# A measurement as a request writes it: a number (either decimal mark) and its unit ("1.6 m", "2,2 m", "180 cm",
# "長さ3 m"), never part of a longer number or word.
MEASUREMENT = re.compile(r"(?<![0-9A-Za-z.,])\d+(?:[.,]\d+)?\s?(?:mm|cm|m)(?![A-Za-z])")


def answer(entry):
    """The literals only a copy of this request would hold together: the names its checks look for, then every
    measurement as the request writes it, in order. One rule for every test, so none is tuned to its prompt."""
    parts = list(entry["names"])
    for found in MEASUREMENT.findall(entry["prompt"]):
        if found not in parts:
            parts.append(found)
    return tuple(parts)


# Each test's graded literals, keyed by (task set, task id) as the eval leak scan keys tasks (benchmark integrity: a
# shipped file holding all of one is a copied answer). Kept out of the task: a task's "answer" is a survey question's
# ground-truth spec (eval_grading.answer_check), and the task digest stays as recorded.
ANSWERS = {("oneshot-" + name, "brief"): answer(REQUESTS[name]) for name in REQUESTS}
DEVELOP_IDS = tuple(name for name in IDS if REQUESTS[name]["set"] == "develop")
HELD_OUT_IDS = tuple(name for name in IDS if REQUESTS[name]["set"] == "held_out")


def request(test_id):
    """``(title, prompt, checks)`` of a test id (``acc-<name>``)."""
    entry = REQUESTS[test_id]
    return entry["title"], entry["prompt"], entry["checks"]


def build(test_id, bpy):
    """The test's ground truth: plain stand-ins that satisfy its checks."""
    REQUESTS[test_id]["build"](bpy)
    bpy.context.view_layer.update()
