# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The held-out build-accuracy requests (``oneshot_accuracy``): never developed on.

Written with the develop set, before any measurement, and kept in a file of their own so that a change can be shown
not to have read them. Only a before/after comparison runs them, with both arms the same way; their transcripts are
not read to shape a change.
"""

from oneshot_accuracy import ON_FLOOR, box, cylinder, exact, fact, named, place, size, things


def _bedroom(bpy):
    box(bpy, "Bed", (1.6, 2.0, 0.5), (0, 3, 0.25))
    for x in (-1.15, 1.15):
        box(bpy, "Nightstand", (0.5, 0.5, 0.5), (x, 3.5, 0.25))


def _classroom(bpy):
    for row, y in enumerate((0.0, 1.6)):
        for index in range(3):
            box(bpy, "Pupitre", (1.2, 0.6, 0.76), (-1.7 + 1.7 * index, y, 0.38))


def _fence(bpy):
    box(bpy, "Fence", (0.05, 10, 0.1), (5, 0, 0.9))
    for index in range(6):
        box(bpy, "Fence Post", (0.08, 0.08, 1.2), (5, -5 + 2 * index, 0.6))


def _rug(bpy):
    box(bpy, "Tapete", (3, 2, 0.02), (0, 0, 0.01))
    box(bpy, "Mesa", (1.2, 0.6, 0.45), (0, 0, 0.02 + 0.225))


def _parking(bpy):
    for index in range(4):
        box(bpy, "Car", (1.8, 4.5, 1.5), (-4.2 + 2.8 * index, -6, 0.75))


def _vase(bpy):
    cylinder(bpy, "Round Table", 1.0, 0.75, (0, 0, 0))
    cylinder(bpy, "Vase", 0.15, 0.25, (0, 0, 0.75))


def _tv(bpy):
    box(bpy, "TV", (1.23, 0.05, 0.71), (0, -3, 1.1 + 0.355))


def _stairs(bpy):
    for index in range(10):
        box(bpy, "Step", (1.0, 0.28, 0.18), (0, 0.14 + 0.28 * index, 0.09 + 0.18 * index))


def _market(bpy):
    for index in range(3):
        box(bpy, "Bancarella", (2, 1, 2.2), (-2.5 + 2.5 * index, 4, 1.1))


def _lighthouse(bpy):
    cylinder(bpy, "Lighthouse", 3.0, 12.0, (10, 10, 0))
    box(bpy, "Keeper Hut", (3, 2.5, 2.4), (10, 10 - 1.5 - 4 - 1.25, 1.2))


HELD_OUT = {
    "bedroom": {
        "language": "en", "title": "A double bed with two nightstands",
        "prompt": ("Add a double bed named 'Bed', 1.6 m wide, 2 m long and 0.5 m high, on the floor with its centre at "
                   "(0, 3). Put a bedside table named 'Nightstand' on each side of it: 0.5 m cubes standing on the "
                   "floor, each 10 cm away from the bed."),
        "names": ("Bed", "Nightstand"), "build": _bedroom,
        "checks": [things("Bed", 1), size("Bed", "the bed is 2 x 1.6 m and 0.5 m high", long=exact(2),
                                          short=exact(1.6), height=exact(0.5)),
                   place("Bed", "the bed stands on the floor centred at (0, 3)", bottom=ON_FLOOR, centre=[0, 3]),
                   things("Nightstand", 2), size("Nightstand", "each nightstand is a 0.5 m cube", long=exact(0.5),
                                                 short=exact(0.5), height=exact(0.5)),
                   place("Nightstand", "the nightstands stand on the floor", bottom=ON_FLOOR),
                   fact("gap", "Nightstand", "each nightstand is 0.1 m from the bed", to=named("Bed"),
                        gap=[0.08, 0.12]),
                   fact("neighbours", "Nightstand", "one nightstand on each side of the bed", gap=[1.76, 1.84])]},
    "classroom": {
        "language": "fr", "title": "Six pupitres en deux rangées",
        "prompt": ("Place six pupitres nommés 'Pupitre' sur le sol, chacun de 1,2 m de long, 0,6 m de profondeur et "
                   "0,76 m de haut, en deux rangées de trois, avec 0,5 m d'espace entre les pupitres voisins d'une "
                   "même rangée."),
        "names": ("Pupitre",), "build": _classroom,
        "checks": [things("Pupitre", 6), size("Pupitre", "each desk is 1.2 x 0.6 m and 0.76 m tall",
                                              long=exact(1.2), short=exact(0.6), height=exact(0.76)),
                   place("Pupitre", "the desks stand on the floor", bottom=ON_FLOOR),
                   fact("rows", "Pupitre", "two rows of three, 0.5 m apart within a row", rows=2, per_row=3,
                        gap=[0.48, 0.52])]},
    "fence": {
        "language": "en", "title": "A 10 m fence with six posts",
        "prompt": ("Build a fence named 'Fence', 10 m long and 1.2 m high, running along the Y axis at x = 5 and "
                   "centred on y = 0, with six posts named 'Fence Post' spaced 2 m apart."),
        "names": ("Fence", "Fence Post"), "build": _fence,
        "checks": [{"kind": "things", "target": {"whole": "Fence"}, "count": [1, 64], "fact": "name",
                    "label": "a fence named 'Fence' (with its parts named 'Fence ...')"},
                   {"kind": "size", "target": {"whole": "Fence"}, "union": True, "fact": "size", "y": exact(10),
                    "height": exact(1.2), "label": "the fence is 10 m long along Y and 1.2 m high"},
                   {"kind": "place", "target": {"whole": "Fence"}, "union": True, "fact": "place", "centre": [5, 0],
                    "radius": 0.1, "bottom": ON_FLOOR, "label": "the fence stands on the ground at x = 5, y = 0"},
                   things("Fence Post", 6),
                   fact("neighbours", "Fence Post", "the posts are 2 m apart", axis="Y", spacing=[1.95, 2.05])]},
    "rug": {
        "language": "pt", "title": "Um tapete com uma mesa de centro",
        "prompt": ("Crie um tapete retangular chamado 'Tapete' de 3 m por 2 m sobre o chão, e uma mesa de centro "
                   "chamada 'Mesa' de 1,2 m por 0,6 m e 0,45 m de altura, centrada sobre o tapete."),
        "names": ("Tapete", "Mesa"), "build": _rug,
        "checks": [things("Tapete", 1), size("Tapete", "the rug is 3 x 2 m", long=exact(3), short=exact(2)),
                   place("Tapete", "the rug lies on the floor", bottom=ON_FLOOR),
                   things("Mesa", 1), size("Mesa", "the table is 1.2 x 0.6 m and 0.45 m tall", long=exact(1.2),
                                           short=exact(0.6), height=exact(0.45)),
                   fact("on", "Mesa", "the table stands on the rug", on=named("Tapete")),
                   fact("place", "Mesa", "the table is centred on the rug", centre=[0, 0], radius=0.05,
                        fact_name="place")]},
    "parking": {
        "language": "en", "title": "Four cars parked side by side",
        "prompt": ("Park four cars named 'Car' side by side on the ground, each 4.5 m long, 1.8 m wide and 1.5 m tall, "
                   "with 1 m between neighbouring cars."),
        "names": ("Car",), "build": _parking,
        "checks": [things("Car", 4), size("Car", "each car is 4.5 x 1.8 m and 1.5 m tall", long=exact(4.5),
                                          short=exact(1.8), height=exact(1.5)),
                   place("Car", "the cars stand on the ground", bottom=ON_FLOOR),
                   fact("neighbours", "Car", "1 m between neighbouring cars", gap=[0.98, 1.02])]},
    "vase": {
        "language": "ko", "title": "원형 테이블과 꽃병",
        "prompt": "지름 1 m, 높이 0.75 m인 원형 테이블 'Round Table'을 바닥 위 원점에 놓고, 그 위에 높이 0.25 m의 꽃병 'Vase'를 올려 주세요.",
        "names": ("Round Table", "Vase"), "build": _vase,
        "checks": [things("Round Table", 1), size("Round Table", "the table is 1 m across and 0.75 m high",
                                                  across=exact(1), height=exact(0.75)),
                   place("Round Table", "the table stands on the floor at the origin", bottom=ON_FLOOR,
                         centre=[0, 0]),
                   things("Vase", 1), size("Vase", "the vase is 0.25 m tall", height=exact(0.25)),
                   fact("on", "Vase", "the vase stands on the table", on=named("Round Table"))]},
    "tv": {
        "language": "en", "title": "A wall TV in millimetres",
        "prompt": ("Mount a flat TV named 'TV', 1230 mm wide, 710 mm tall and 50 mm deep, with its bottom edge 1.1 m "
                   "above the floor, centred at x = 0, y = -3, facing +Y."),
        "names": ("TV",), "build": _tv,
        "checks": [things("TV", 1), size("TV", "the TV is 1.23 m wide, 0.71 m tall and 0.05 m deep",
                                         long=exact(1.23), short=exact(0.05), height=exact(0.71)),
                   place("TV", "its bottom edge is 1.1 m up, centred at (0, -3)", bottom=exact(1.1),
                         centre=[0, -3])]},
    "stairs": {
        "language": "en", "title": "A straight staircase of ten steps",
        "prompt": ("Build a straight staircase of 10 steps, each step its own object named 'Step', 1 m wide, rising "
                   "0.18 m and 0.28 m deep, starting on the ground at the origin and climbing towards +Y."),
        "names": ("Step",), "build": _stairs,
        "checks": [things("Step", 10), size("Step", "each step is 1 m wide and 0.28 m deep", x=exact(1),
                                            y=exact(0.28)),
                   size("Step", "the stair rises 1.8 m over 2.8 m along +Y", union=True, x=exact(1),
                        y=exact(2.8), height=exact(1.8)),
                   {"kind": "place", "target": named("Step"), "union": True, "fact": "place", "bottom": ON_FLOOR,
                    "label": "the stair starts on the ground at the origin", "centre": [0, 1.4], "radius": 0.05}]},
    "market": {
        "language": "it", "title": "Tre bancarelle in fila",
        "prompt": ("Aggiungi tre bancarelle chiamate 'Bancarella', ciascuna larga 2 m, profonda 1 m e alta 2,2 m, "
                   "appoggiate a terra e in fila lungo l'asse X, con 0,5 m tra l'una e l'altra."),
        "names": ("Bancarella",), "build": _market,
        "checks": [things("Bancarella", 3), size("Bancarella", "each stall is 2 x 1 m and 2.2 m tall",
                                                 long=exact(2), short=exact(1), height=exact(2.2)),
                   place("Bancarella", "the stalls stand on the ground", bottom=ON_FLOOR),
                   fact("neighbours", "Bancarella", "in a row along X with 0.5 m between them", axis="X",
                        gap=[0.48, 0.52])]},
    "lighthouse": {
        "language": "en", "title": "A lighthouse and a keeper's hut",
        "prompt": ("Create a lighthouse named 'Lighthouse', 12 m tall with a round base 3 m across, standing on the "
                   "ground at (10, 10), and a keeper's hut named 'Keeper Hut', 3 m by 2.5 m and 2.4 m tall, on the "
                   "ground with a 4 m gap between it and the lighthouse."),
        "names": ("Lighthouse", "Keeper Hut"), "build": _lighthouse,
        "checks": [things("Lighthouse", 1), size("Lighthouse", "the lighthouse is 12 m tall with a 3 m round base",
                                                 height=exact(12), base_across=exact(3), band=0.3),
                   place("Lighthouse", "the lighthouse stands on the ground at (10, 10)", bottom=ON_FLOOR,
                         centre=[10, 10], radius=0.1),
                   things("Keeper Hut", 1), size("Keeper Hut", "the hut is 3 x 2.5 m and 2.4 m tall", long=exact(3),
                                                 short=exact(2.5), height=exact(2.4)),
                   place("Keeper Hut", "the hut stands on the ground", bottom=ON_FLOOR),
                   fact("gap", "Keeper Hut", "a 4 m gap between the hut and the lighthouse", to=named("Lighthouse"),
                        gap=[3.95, 4.05])]},
}
