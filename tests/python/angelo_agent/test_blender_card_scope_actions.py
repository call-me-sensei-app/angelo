# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""New objects a card action makes for scene A stay out of scene B, which shares A's collections (W-20 review r2
MUST-1, in the running app; ``test_native_card_scope_actions`` covers the rest on stand-ins).

Background, factory start-up. Scene B is made the two ways a person shares collections: Blender's own **New Scene ▸
Linked Copy** (``scene.new(type='LINK_COPY')``) and a collection linked under both scenes by hand. Then, acting for A:
a scatter system on a surface in a shared collection, face markers on a head in a shared collection (also with a
"Face Markers" collection both scenes already hold, and a marker only B holds), a decal's and a bake cage's home. Each
new object is in A and not in B; one in a collection only A holds stays in that collection (held out: nothing
changes where nothing is shared); B's own marker is neither read, moved nor removed for A. Writes card-scope-actions
.json under ANGELO_QA_DIR.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import tempfile
import traceback
from pathlib import Path
from types import SimpleNamespace

import bpy

from angelo_agent import bake_cage_host, decal_collection, face_rig_blender as fb, scatter_spec, scatter_system  # noqa
from angelo_agent import detail_system, scene_homes  # noqa: E402

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-card-scope-actions"))
OUT.mkdir(parents=True, exist_ok=True)
REPORT = {"phase": "start", "success": False, "checks": {}, "details": {}}


def check(name, passed, detail=""):
    REPORT["checks"][name] = bool(passed)
    REPORT["details"][name] = detail


def fresh():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    return bpy.context.scene


def cube(name, collection, size=1.0):
    mesh = bpy.data.meshes.new(name)
    h = size / 2
    mesh.from_pydata([(-h, -h, -h), (h, -h, -h), (h, h, -h), (-h, h, -h), (-h, -h, h), (h, -h, h), (h, h, h),
                      (-h, h, h)], [], [(0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6),
                                        (3, 0, 4, 7)])
    obj = bpy.data.objects.new(name, mesh)
    collection.objects.link(obj)
    return obj


def held(scene, obj):
    return any(item == obj for item in scene.objects)


def shared_scenes(how):
    """Scene A with a "Props" collection, and scene B sharing it: by Linked Copy or by hand. Returns (a, b, props)."""
    a = fresh()
    a.name = "A"
    props = bpy.data.collections.new("Props")
    a.collection.children.link(props)
    if how == "linked_copy":
        with bpy.context.temp_override(scene=a):
            bpy.ops.scene.new(type='LINK_COPY')
        b = next(scene for scene in bpy.data.scenes if scene != a)
    else:
        b = bpy.data.scenes.new("B")
        b.collection.children.link(props)
    b.name = "B"
    return a, b, props


def destinations(how):
    a, b, props = shared_scenes(how)
    check("%s_shares_props" % how, any(c == props for c in scene_homes.tree(b)), "B holds Props")
    own = bpy.data.collections.new("Only A")
    a.collection.children.link(own)
    check("%s_home_shared" % how, scene_homes.home(a, [props]) == a.collection)
    check("%s_home_own" % how, scene_homes.home(a, [props, own]) == own)
    # Scatter: a system on a surface in the shared collection.
    surface = cube("Ground", props, 4.0)
    asset = cube("Rock", own, 0.2)
    layers = scatter_spec.check_layers([{"name": "Rocks", "assets": [{"object": asset.name}], "density": 2.0}])
    with bpy.context.temp_override(scene=a, view_layer=a.view_layers[0]):
        system, _radii = scatter_system.create(bpy.context, surface, layers, [[asset]])
    check("%s_scatter_in_a_only" % how, held(a, system) and not held(b, system),
          "collections %s" % [c.name for c in system.users_collection])
    # Held out: a surface only A holds keeps its system in its own collection, as before.
    lone = cube("Lone Ground", own, 4.0)
    with bpy.context.temp_override(scene=a, view_layer=a.view_layers[0]):
        lone_system, _radii = scatter_system.create(bpy.context, lone, layers, [[asset]])
    check("%s_scatter_own_collection_kept" % how, list(lone_system.users_collection) == [own])
    # Decals and bake cages: the host's home for A.
    with bpy.context.temp_override(scene=a, view_layer=a.view_layers[0]):
        decal_home = decal_collection.where(surface)
    check("%s_decal_home_in_a_only" % how, decal_home == a.collection, decal_home.name)
    context = SimpleNamespace(scene=a, view_layer=a.view_layers[0])
    cage_home = bake_cage_host._home(surface, context)
    check("%s_cage_home_in_a_only" % how, cage_home == a.collection, cage_home.name)
    check("%s_cage_home_own_kept" % how, bake_cage_host._home(lone, context) == own)


def markers(how):
    a, b, props = shared_scenes(how)
    head = cube("Head", props)
    names = list(fb.NAMES)[:3]
    landmarks = {name: (0.1 * i, -0.5, 0.2) for i, name in enumerate(names)}
    # B placed its own marker earlier, in a collection only B holds.
    b_only = bpy.data.collections.new("B Markers")
    b.collection.children.link(b_only)
    theirs = bpy.data.objects.new("B marker", None)
    b_only.objects.link(theirs)
    theirs[fb.TAG], theirs.parent = names[0], head
    theirs.location = (5.0, 5.0, 5.0)
    # A "Face Markers" collection both scenes hold (named as the add-on's): never A's own.
    common = bpy.data.collections.new(fb.COLLECTION)
    props.children.link(common)
    made = fb.place_markers(a, head, landmarks, {}, 0.05)
    check("%s_markers_in_a_only" % how, made and all(held(a, e) and not held(b, e) for e in made.values()),
          {n: [c.name for c in e.users_collection] for n, e in made.items()})
    check("%s_b_marker_untouched" % how, tuple(theirs.location) == (5.0, 5.0, 5.0) and made[names[0]] != theirs)
    check("%s_markers_read_per_scene" % how,
          set(fb.read_markers(head, a)) == set(names) and set(fb.markers(head, b)) == {names[0]}
          and fb.markers(head, b)[names[0]] == theirs)
    again = fb.place_markers(a, head, landmarks, {}, 0.05)   # Find Again moves A's own, makes none.
    check("%s_markers_reused" % how, all(again[n] == made[n] for n in names))
    fb.remove_markers(head, a)
    check("%s_remove_keeps_b" % how, theirs.name in bpy.data.objects and not fb.markers(head, a))


def shared_later():
    """Markers made in A, then A Linked-Copied to B (which then shows the same empties): Find and Remove in A refuse
    before anything changes (W-20 review r1 MUST-4)."""
    a = fresh()
    a.name = "A"
    props = bpy.data.collections.new("Props")
    a.collection.children.link(props)
    head = cube("Head", props)
    names = list(fb.NAMES)[:3]
    landmarks = {name: (0.1 * i, -0.5, 0.2) for i, name in enumerate(names)}
    made = fb.place_markers(a, head, landmarks, {}, 0.05)
    places = {n: tuple(e.location) for n, e in made.items()}
    with bpy.context.temp_override(scene=a):
        bpy.ops.scene.new(type='LINK_COPY')
    b = next(scene for scene in bpy.data.scenes if scene != a)
    check("shared_later_markers_in_both", all(held(b, e) for e in made.values()))
    moved = {n: (5.0, 5.0, 5.0) for n in names}
    for step, call in (("find", lambda: fb.place_markers(a, head, moved, {}, 0.05)),
                       ("remove", lambda: fb.remove_markers(head, a))):
        try:
            call()
            refused = ""
        except fb.FaceError as error:
            refused = str(error)
        unchanged = all(e.name in bpy.data.objects and tuple(e.location) == places[n] and held(b, e)
                        for n, e in made.items())
        check("shared_later_%s_refused_unchanged" % step, bool(refused) and b.name in refused and unchanged, refused)


def cables():
    """Detail's Add Cables makes a new owner object: never in an active collection another scene shares (MUST-5)."""
    a, b, props = shared_scenes("linked_copy")
    layer = a.view_layers[0]
    own = bpy.data.collections.new("Only A")
    a.collection.children.link(own)
    for name, expected in (("Props", a.collection), ("Only A", own)):
        target = next(item for item in layer.layer_collection.children if item.collection.name == name)
        layer.active_layer_collection = target
        context = SimpleNamespace(scene=a, view_layer=layer)
        home = detail_system.home_collection(context)
        check("cables_home_%s" % name.replace(" ", "_").lower(), home == expected, home.name)


def main():
    try:
        for phase in (shared_later, cables):
            REPORT["phase"] = phase.__name__
            try:
                phase()
            except Exception:
                check("phase_" + phase.__name__, False, traceback.format_exc())
        for how in ("linked_copy", "by_hand"):
            for phase in (destinations, markers):
                REPORT["phase"] = "%s %s" % (phase.__name__, how)
                try:
                    phase(how)
                except Exception:
                    check("phase_%s_%s" % (phase.__name__, how), False, traceback.format_exc())
        REPORT["phase"] = "complete"
        REPORT["failed_checks"] = [name for name, passed in REPORT["checks"].items() if not passed]
        REPORT["success"] = bool(REPORT["checks"]) and not REPORT["failed_checks"]
    except Exception:
        REPORT["error"] = traceback.format_exc()
    (OUT / "card-scope-actions.json").write_text(json.dumps(REPORT, indent=1, default=str), encoding="utf-8")
    print("ANGELO_CARD_SCOPE_ACTIONS", "PASS" if REPORT["success"] else "FAIL", REPORT.get("failed_checks"))
    sys.exit(0 if REPORT["success"] else 1)


main()
