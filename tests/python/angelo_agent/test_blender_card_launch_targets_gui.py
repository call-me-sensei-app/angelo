# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Scatter's and Pixel Art's direct runs act on their launch's targets in a real window (W-20 review r4 MUSTs 1-3,
``launch_targets``).

Scene A holds Ground (active), Floor, a local Pebble and a Rock linked from a library; scene B holds its own local
mesh named Rock, a camera and a mesh. The window shows B. Each run is a script's ``EXEC_DEFAULT``:

* Scatter from the selection under ``temp_override(scene=A, view_layer=A's)`` with B's camera active and B's Rock
  selected: the system is made in A, its Surface is A's Ground, it instances A's linked Rock (never B's local mesh
  of that name), and nothing in B changes.
* The window on A with Floor active: Scatter under ``temp_override(active_object=Ground, object=Ground,
  selected_objects=[Pebble])`` scatters Pebble on Ground (the script's explicit targets), and one naming B's camera
  as its active object is refused with nothing made.
* Pixel Art under ``temp_override(scene=A, view_layer=A's)`` while B's mesh is in Edit Mode in the window: it sets up
  A's Ground; B's mesh stays in Edit Mode, unchanged.
* The Detail card's Add Cables, the card bound to A's layer LA while the window shows A's other layer LA2 (its own
  active collection and selection, a mesh in Edit Mode): the cable lands in LA's home, LA2 is untouched (r2 MUST-5);
  with the anchors' collection excluded from LA (LA's own mesh in Edit Mode) it is refused, nothing made, that mesh
  still in Edit Mode.
* Card clicks (r5 SHOULD): the Scatter card's Scatter with a linked and a local Rock picked wires both; the Pixel Art
  card's Make with a bystander in Edit Mode is refused on the card and its receipt says REFUSED; the Lights card's
  Place (a light picked) and a Photo Drop for LA while the window shows LA2 are refused, the Lights card staying open
  with the layer reason; after LA2 returns to Object Mode (where ``light_place.poll()`` succeeds), Place with its pick
  deleted before two queued clicks says so and starts nothing.
* The window's selection filtered by its 3D view (cameras hidden, B's camera selected), run from that view: still
  the window's own, so the cross scene run uses A's selection.

Run through ``run_native_suites.py --gui --include test_blender_card_launch_targets_gui``; ``card-launch-targets
.json`` has ``success`` and ``phase == "complete"``. Factory start-up with Angelo enabled; no provider, account or
network.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import tempfile
import time
import traceback
from pathlib import Path

from types import SimpleNamespace

import addon_utils
import bpy

import qa_boot  # noqa: E402  (Angelo's start-up is over: the shared boot gate)

assert not bpy.app.background
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-card-launch-targets-qa"))
OUT.mkdir(parents=True, exist_ok=True)
REPORT = OUT / "card-launch-targets.json"
state = {"phase": "boot", "success": False, "checks": {}, "details": {}}
checks, details = state["checks"], state["details"]
started = time.monotonic()


def window():
    return bpy.context.window_manager.windows[0]


def cube(name, collection, location=(0, 0, 0), size=1.0):
    h = size / 2
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata([(-h, -h, -h), (h, -h, -h), (h, h, -h), (-h, h, -h), (-h, -h, h), (h, -h, h), (h, h, h),
                      (-h, h, h)], [], [(0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6),
                                        (3, 0, 4, 7)])
    obj = bpy.data.objects.new(name, mesh)
    obj.location = location
    collection.objects.link(obj)
    return obj


def plane(name, collection, size=8.0):
    h = size / 2
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata([(-h, -h, 0), (h, -h, 0), (h, h, 0), (-h, h, 0)], [], [(0, 1, 2, 3)])
    obj = bpy.data.objects.new(name, mesh)
    collection.objects.link(obj)
    return obj


def linked_rock():
    """A Rock object linked from a library file: the same name as B's own local Rock."""
    source = bpy.data.objects.new("Rock", bpy.data.meshes.new("Rock"))
    source.data.from_pydata([(0, 0, 0), (0.3, 0, 0), (0, 0.3, 0), (0, 0, 0.3)], [],
                            [(0, 2, 1), (0, 1, 3), (0, 3, 2), (1, 2, 3)])
    path = str(OUT / "rock-library.blend")
    bpy.data.libraries.write(path, {source})
    bpy.data.objects.remove(source)
    with bpy.data.libraries.load(path, link=True) as (data_from, data_to):
        data_to.objects = ["Rock"]
    return data_to.objects[0]


def fingerprint(scene):
    return sorted((o.name, o.type, o.mode, tuple(m.type for m in o.modifiers), len(getattr(o.data, "uv_layers", ())),
                   tuple(s.material.name if s.material else None for s in o.material_slots))
                  for o in scene.objects)


def objects_wired(system):
    """Every object a system's node groups point at (its assets), by identity."""
    found, groups, seen = [], [m.node_group for m in system.modifiers if m.type == 'NODES' and m.node_group], set()
    while groups:
        group = groups.pop()
        if group.as_pointer() in seen:
            continue
        seen.add(group.as_pointer())
        for node in group.nodes:
            if getattr(node, "node_tree", None) is not None:
                groups.append(node.node_tree)
            for socket in node.inputs:
                value = getattr(socket, "default_value", None)
                if isinstance(value, bpy.types.Object):
                    found.append(value)
                elif isinstance(value, bpy.types.Collection):
                    found.extend(value.all_objects)
    return found


def build():
    a = bpy.context.scene
    a.name = "A"
    for obj in list(a.objects):
        bpy.data.objects.remove(obj)
    ground, floor = plane("Ground", a.collection), cube("Floor", a.collection, (20, 0, 0))
    pebble = cube("Pebble", a.collection, (0, 12, 0), 0.2)
    rock = linked_rock()
    a.collection.objects.link(rock)
    b = bpy.data.scenes.new("B")
    b_rock, b_mesh = cube("Rock", b.collection, (0, 0, 3), 0.5), cube("B Mesh", b.collection, (5, 0, 0))
    b_camera = bpy.data.objects.new("B Camera", bpy.data.cameras.new("B Camera"))
    b.collection.objects.link(b_camera)
    return dict(a=a, b=b, ground=ground, floor=floor, pebble=pebble, rock=rock, b_rock=b_rock, b_mesh=b_mesh,
                b_camera=b_camera)


def select(layer, active, selected):
    for obj in layer.objects:
        obj.select_set(obj in selected, view_layer=layer)
    layer.objects.active = active


def scatter(override, made_in, **props):
    before = set(made_in.objects)
    error = None
    try:
        with bpy.context.temp_override(window=window()), bpy.context.temp_override(**override):
            result = bpy.ops.angelo.scatter("EXEC_DEFAULT", from_selection=True, **props)
    except RuntimeError as failure:
        result, error = {"REFUSED"}, str(failure).splitlines()[0][:200]
    return sorted(result), error, [o for o in made_in.objects if o not in before]


def card_host():
    host = SimpleNamespace(window=window, redraw=lambda: None, closed=None)
    host.close = lambda how="done": setattr(host, "closed", how)
    return host


def filtered_cross(f):
    """r5 SHOULD: the window's 3D view hides cameras (its object-type filter keeps the selection, unlike hiding): a run
    from that view gets B's selection without B's selected camera, and card_scene.Scope.selected reads the same, so
    the list is still the window's own and A's selection is used."""
    from angelo_agent import card_scene
    a, b, la, lb = f["a"], f["b"], f["a"].view_layers[0], f["b"].view_layers[0]
    select(lb, f["b_camera"], [f["b_rock"], f["b_camera"]])
    area = next(x for x in window().screen.areas if x.type == 'VIEW_3D')
    region, space = next(r for r in area.regions if r.type == 'WINDOW'), area.spaces.active
    space.show_object_viewport_camera = False
    view = {"area": area, "region": region}
    with bpy.context.temp_override(window=window(), **view):
        given = sorted(o.name for o in bpy.context.selected_objects)
        ours = sorted(o.name for o in card_scene.Scope(b, lb).selected())
    result, error, made = scatter(dict(view, scene=a, view_layer=la), a)
    wired = objects_wired(made[0]) if len(made) == 1 else []
    details["filtered_cross"] = {"given": given, "ours": ours, "result": result, "error": error,
                                 "camera_selected": f["b_camera"].select_get(view_layer=lb),
                                 "wired": [(o.name, bool(o.library)) for o in wired]}
    checks["filtered_window_selection_matches_blenders"] = given == ours and "B Camera" not in given and \
        f["b_camera"].select_get(view_layer=lb)
    checks["filtered_cross_uses_a_selection"] = result == ["FINISHED"] and len(made) == 1 and \
        any(o == f["rock"] for o in wired) and not any(o == f["b_rock"] or o == f["b_mesh"] for o in wired)
    space.show_object_viewport_camera = True


def scatter_card_namesakes(f):
    """r5 SHOULD: the Scatter card's own Scatter click with A's linked Rock and A's local Rock picked."""
    from angelo_agent import card_scene, scatter_card
    a, la = f["a"], f["a"].view_layers[0]
    card = scatter_card.ScatterCard(f["ground"], [f["rock"], f["b_rock"]])
    card_scene.Scope(a, la).bind(card)
    before = set(a.objects)
    with bpy.context.temp_override(window=window()):
        card.act("scatter", None, card_host())
    made = [o for o in a.objects if o not in before]
    wired = objects_wired(made[0]) if len(made) == 1 else []
    details["card_two_rocks"] = {"phase": card.phase, "error": card.error,
                                 "wired": [(o.name, bool(o.library)) for o in wired]}
    checks["card_two_namesakes_both_wired"] = card.phase == "done" and not card.error and \
        any(o == f["rock"] for o in wired) and any(o == f["b_rock"] for o in wired)


def pixel_card_bystander(f):
    """r5 SHOULD: the Pixel Art card's Make on A's Floor while B's mesh, shown in A too, is in Edit Mode: refused on
    the card, the receipt replaced by REFUSED, Floor and B's mesh unchanged."""
    from angelo_agent import card_scene, pixel_art_card, pixel_art_ui
    a, la = f["a"], f["a"].view_layers[0]
    wm = bpy.context.window_manager
    wm.angelo_pixel_art_receipt = json.dumps({"status": "FINISHED", "operation": "pixel_art"})
    card = pixel_art_card.PixelArtCard("Floor", [], pixel_art_ui.CardActions(f["floor"], card_scene.Scope(a, la)))
    floor_before = (len(f["floor"].data.uv_layers), len(f["floor"].material_slots))
    with bpy.context.temp_override(window=window()):
        card.act("make", None, card_host())
    receipt = json.loads(wm.angelo_pixel_art_receipt or "{}")
    details["pixel_card"] = {"error": str(card.error), "receipt": receipt.get("status"), "b_mode": f["b_mesh"].mode}
    checks["pixel_card_make_refused_on_the_card"] = bool(card.error) and \
        "B Mesh" in str(card.error) and receipt.get("status") == "REFUSED"
    checks["pixel_card_make_changes_nothing"] = f["b_mesh"].mode == "EDIT" and \
        (len(f["floor"].data.uv_layers), len(f["floor"].material_slots)) == floor_before


def cables_prep(f):
    """Scene A gets a second view layer LA2 (the window's), whose active collection is "Elsewhere", with K1 selected
    and a mesh in Edit Mode; the Detail card is opened for A's own layer LA with the anchors K1 and K2."""
    a = f["a"]
    la = a.view_layers[0]
    wires, elsewhere = bpy.data.collections.new("Wires"), bpy.data.collections.new("Elsewhere")
    a.collection.children.link(wires)
    a.collection.children.link(elsewhere)
    k1, k2 = cube("K1", wires, (0, -6, 2), 0.2), cube("K2", wires, (6, -6, 2), 0.2)
    editing = cube("LA2 Mesh", elsewhere, (-6, -6, 0))
    la2 = a.view_layers.new("LA2")
    la2.active_layer_collection = next(c for c in la2.layer_collection.children if c.collection == elsewhere)
    la.active_layer_collection = la.layer_collection   # The scene's own root in LA.
    for obj in la2.objects:
        obj.select_set(obj == editing, view_layer=la2)
    la2.objects.active = editing
    f.update(la2=la2, k1=k1, k2=k2, editing=editing, wires=wires, elsewhere=elsewhere)


def cables(f):
    """The Detail card's own Add Cables action, its card bound to LA while the window shows LA2 (W-20 review r2
    MUST-5): the cable object is made in LA's home (the scene's root), LA2's selection and Edit Mode are untouched."""
    from types import SimpleNamespace
    from angelo_agent import card_scene, detail_card
    a, la, la2 = f["a"], f["a"].view_layers[0], f["la2"]
    with bpy.context.temp_override(window=window()):
        bpy.ops.object.mode_set(mode="EDIT")   # LA2's mesh, in the window's own layer.
    details["window_cables"] = (window().scene.name, window().view_layer.name, f["editing"].mode)
    card = detail_card.DetailCard("cables", None, [f["k1"], f["k2"]])
    card_scene.Scope(a, la).bind(card)
    host = SimpleNamespace(window=window, redraw=lambda: None)
    before = set(bpy.data.objects)
    la2_selection = sorted(o.name for o in la2.objects if o.select_get(view_layer=la2))
    card._apply("cables", host)
    made = [o for o in bpy.data.objects if o not in before]
    cable = next((o for o in made if o.type == "MESH"), None)
    details["cables"] = {"error": card.error, "made": [o.name for o in made],
                         "collections": [c.name for c in cable.users_collection] if cable else None,
                         "la2_selection": sorted(o.name for o in la2.objects if o.select_get(view_layer=la2)),
                         "editing_mode": f["editing"].mode}
    checks["cables_made_in_the_launch_layers_home"] = cable is not None and not card.error and \
        list(cable.users_collection) == [a.collection]
    checks["cables_leave_the_windows_layer_alone"] = f["editing"].mode == "EDIT" and \
        sorted(o.name for o in la2.objects if o.select_get(view_layer=la2)) == la2_selection
    excluded(f, host)
    elsewhere(f)
    with bpy.context.temp_override(window=window()):
        bpy.ops.object.mode_set(mode="OBJECT")
    deleted_pick(f)


def in_layer(layer, obj, mode):
    """``obj`` into ``mode`` in ``layer`` (a layer the window does not show), as its own active object."""
    layer.objects.active = obj
    obj.select_set(True, view_layer=layer)
    with bpy.context.temp_override(window=window()), bpy.context.temp_override(
            scene=layer.id_data, view_layer=layer, active_object=obj, object=obj, selected_objects=[obj],
            selected_editable_objects=[obj], edit_object=obj if obj.mode == "EDIT" else None):
        bpy.ops.object.mode_set(mode=mode)


def excluded(f, host):
    """r3/r4 SHOULD, r7 SHOULD: the anchors' collection excluded from LA while LA's own active mesh is in Edit Mode:
    Add Cables is refused before any mode change (that mesh stays in Edit Mode), nothing made, LA2's Edit Mode kept."""
    from angelo_agent import card_scene, detail_card
    a, la, la2 = f["a"], f["a"].view_layers[0], f["la2"]
    only = bpy.data.collections.new("LA Only")
    a.collection.children.link(only)
    next(c for c in la2.layer_collection.children if c.collection == only).exclude = True
    la_edit = cube("LA Edit", only, (-6, 6, 0))
    in_layer(la, la_edit, "EDIT")
    wires = next(c for c in la.layer_collection.children if c.collection == f["wires"])
    wires.exclude = True
    card = detail_card.DetailCard("cables", None, [f["k1"], f["k2"]])
    card_scene.Scope(a, la).bind(card)
    before, was = set(bpy.data.objects), la_edit.mode
    card._apply("cables", host)
    made = [o.name for o in bpy.data.objects if o not in before]
    details["cables_excluded"] = {"error": card.error, "made": made, "editing_mode": f["editing"].mode,
                                  "la_edit_mode": (was, la_edit.mode)}
    checks["cables_excluded_anchor_refused"] = bool(card.error) and not made and f["editing"].mode == "EDIT" and \
        was == la_edit.mode == "EDIT"
    wires.exclude = False
    in_layer(la, la_edit, "OBJECT")


def elsewhere(f):
    """r3/r4 SHOULD, r7: the Lights card's Place, with a light picked, for LA while the window shows LA2 is refused
    with that reason on the card, which stays; a Photo Drop for LA is refused and makes nothing."""
    from angelo_agent import card_scene, launch_view, light_card, photo_drop
    from angelo_agent.card_identity import Ref
    a, la = f["a"], f["a"].view_layers[0]
    key = bpy.data.objects.new("Key", bpy.data.lights.new("Key", "AREA"))
    a.collection.objects.link(key)
    try:
        launch_view.require(window(), la)
        expected = None
    except card_scene.Refused as why:
        expected = str(why)
    card, host = light_card.LightCard(rows=[], worlds=[]), card_host()
    card_scene.Scope(a, la).bind(card)
    card._picked = Ref(key, "objects")
    before = set(bpy.data.objects)
    with bpy.context.temp_override(window=window()):
        card.act("place", None, host)
    made = [o.name for o in bpy.data.objects if o not in before]
    details["place_light_elsewhere"] = {"error": card.error, "expected": expected, "closed": host.closed,
                                        "made": made}
    checks["place_light_elsewhere_refused_on_the_card"] = host.closed is None and bool(expected) and \
        card.error == expected and not made
    before, refused = set(bpy.data.objects), None
    try:
        with bpy.context.temp_override(window=window()), bpy.context.temp_override(scene=a, view_layer=la):
            photo_drop.open_card(bpy.context, [str(OUT / "photo.png")], SimpleNamespace(mouse_x=400, mouse_y=300))
    except card_scene.Refused as why:
        refused = str(why)
    made = [o.name for o in bpy.data.objects if o not in before]
    details["photo_drop_elsewhere"] = {"refused": refused, "made": made}
    checks["photo_drop_elsewhere_refused"] = bool(refused) and not made


def deleted_pick(f):
    """r7 MUST, r8 MUST/SHOULD: run after LA2's Object Mode transition so Place can start in the launch context
    (the window shows LA2 and light_place.poll() succeeds); a picked light deleted before the click stays refused
    across two queued Place clicks before redraw, with GONE on the open card and nothing made or started."""
    from angelo_agent import card_scene, launch_view, light_card, live_windows
    from angelo_agent.card_identity import GONE, Ref
    from angelo_agent.ui_text import iface_
    a, la2, win = f["a"], f["la2"], window()
    views = [area for area in live_windows.areas(win) if area.type == "VIEW_3D"]
    can_start = False
    if views:
        area = max(views, key=lambda item: item.width * item.height)
        region = next(r for r in area.regions if r.type == "WINDOW")
        with bpy.context.temp_override(window=win, area=area, region=region), \
                bpy.context.temp_override(scene=a, view_layer=la2):
            can_start = bool(bpy.ops.angelo.light_place.poll())
    shows_la2 = launch_view.shows(win, la2)
    doomed = bpy.data.objects.new("Doomed", bpy.data.lights.new("Doomed", "AREA"))
    a.collection.objects.link(doomed)
    card, host = light_card.LightCard(rows=[], worlds=[]), card_host()
    card_scene.Scope(a, la2).bind(card)
    card._picked = Ref(doomed, "objects")
    bpy.data.objects.remove(doomed)   # Between drawing Place and its clicks (r7/r8 MUST).
    before = set(bpy.data.objects)
    with bpy.context.temp_override(window=win):
        card.act("place", None, host)
        card.act("place", None, host)   # Second queued click against the cached Place button before redraw.
    made = [o.name for o in bpy.data.objects if o not in before]
    running = [op.bl_idname for op in getattr(win, "modal_operators", ()) if op.bl_idname == "ANGELO_OT_light_place"]
    details["place_light_deleted_pick"] = {
        "shows_la2": shows_la2, "window_layer": win.view_layer.name, "editing_mode": f["editing"].mode,
        "can_start": can_start, "error": card.error, "closed": host.closed, "made": made, "running": running,
    }
    checks["place_light_deleted_pick_can_start"] = shows_la2 and can_start
    checks["place_light_deleted_pick_refused"] = host.closed is None and not made and not running and \
        card.error == iface_(GONE, name="Doomed")


def tick():
    try:
        from angelo_agent import card_host, scatter_system
        if card_host._tabs_pending() and time.monotonic() - started < 30:
            return 0.2
        phase = state["phase"]
        if phase == "boot":
            import angelo_agent
            angelo_agent.ensure_deferred_registered(catch_errors=True)
            state["fixture"] = build()
            window().scene = state["fixture"]["b"]   # Lands on the next event loop pass.
            state["phase"] = "cross"
            return 0.5
        f = state["fixture"]
        a, b = f["a"], f["b"]
        la, lb = a.view_layers[0], b.view_layers[0]
        if phase == "cross":   # The window shows B, its camera active and its Rock selected.
            details["window"] = window().scene.name
            select(lb, f["b_camera"], [f["b_rock"], f["b_camera"]])
            select(la, f["ground"], [f["ground"], f["rock"]])
            before_b = fingerprint(b)
            result, error, made = scatter({"scene": a, "view_layer": la}, a)
            surface = getattr(scatter_system.get_input(made[0], "Surface"), "name", None) if len(made) == 1 else None
            wired = objects_wired(made[0]) if len(made) == 1 else []
            details["cross"] = {"result": result, "error": error, "made": [o.name for o in made],
                                "surface": surface, "wired": [(o.name, bool(o.library)) for o in wired]}
            checks["cross_scatter_made_in_a_only"] = result == ["FINISHED"] and len(made) == 1 and \
                not any(o == made[0] for o in b.objects)
            checks["cross_scatter_surface_is_a_ground"] = surface == "Ground"
            checks["cross_scatter_instances_a_linked_rock"] = any(o == f["rock"] for o in wired) and \
                not any(o == f["b_rock"] for o in wired)
            checks["cross_scatter_leaves_b_unchanged"] = fingerprint(b) == before_b
            filtered_cross(f)
            window().scene = a
            state["phase"] = "same_scene"
            return 0.5
        if phase == "same_scene":   # The window shows A, Floor active: the script's own targets.
            details["window_same"] = window().scene.name
            select(la, f["floor"], [f["floor"]])
            result, error, made = scatter({"active_object": f["ground"], "object": f["ground"],
                                           "selected_objects": [f["pebble"]]}, a)
            surface = getattr(scatter_system.get_input(made[0], "Surface"), "name", None) if len(made) == 1 else None
            wired = objects_wired(made[0]) if len(made) == 1 else []
            details["same_scene"] = {"result": result, "error": error, "surface": surface,
                                     "wired": [o.name for o in wired]}
            checks["explicit_override_surface_kept"] = result == ["FINISHED"] and surface == "Ground"
            checks["explicit_override_selection_kept"] = any(o == f["pebble"] for o in wired) and \
                not any(o == f["floor"] for o in wired)
            a.collection.objects.link(f["b_rock"])   # A local Rock beside the linked one, both picked (r3 MUST-6).
            result, error, made = scatter({"active_object": f["ground"], "object": f["ground"],
                                           "selected_objects": [f["rock"], f["b_rock"]]}, a)
            wired = objects_wired(made[0]) if len(made) == 1 else []
            details["two_rocks"] = {"result": result, "error": error, "wired": [(o.name, bool(o.library)) for o in wired]}
            checks["two_namesakes_both_wired"] = result == ["FINISHED"] and any(o == f["rock"] for o in wired) and \
                any(o == f["b_rock"] for o in wired)
            scatter_card_namesakes(f)
            a.collection.objects.unlink(f["b_rock"])
            count = len(a.objects)
            result, error, made = scatter({"active_object": f["b_camera"], "object": f["b_camera"]}, a)
            details["foreign_override"] = {"result": result, "error": error}
            checks["foreign_override_refused_nothing_made"] = result != ["FINISHED"] and not made and \
                len(a.objects) == count
            with bpy.context.temp_override(window=window()):   # B's mesh in Edit Mode, in a window showing B.
                window().scene = b
            state["phase"] = "pixel_prep"
            return 0.5
        if phase == "pixel_prep":
            select(lb, f["b_mesh"], [f["b_mesh"]])
            with bpy.context.temp_override(window=window()):
                bpy.ops.object.mode_set(mode="EDIT")
            state["phase"] = "pixel"
            return 0.5
        if phase == "pixel":
            details["window_pixel"] = (window().scene.name, f["b_mesh"].mode)
            select(la, f["ground"], [f["ground"]])
            before_b, error = fingerprint(b), None
            try:
                with bpy.context.temp_override(window=window()), bpy.context.temp_override(scene=a, view_layer=la):
                    result = sorted(bpy.ops.angelo.pixel_art("EXEC_DEFAULT", source="BLANK"))
            except RuntimeError as failure:
                result, error = ["REFUSED"], str(failure).splitlines()[0][:200]
            details["pixel"] = {"result": result, "error": error, "ground_uvs": len(f["ground"].data.uv_layers),
                                "ground_materials": [s.material.name if s.material else None
                                                     for s in f["ground"].material_slots],
                                "b_mode": f["b_mesh"].mode}
            checks["pixel_exec_sets_up_a_ground"] = result == ["FINISHED"] and bool(f["ground"].material_slots)
            checks["pixel_exec_leaves_b_in_edit_mode_unchanged"] = f["b_mesh"].mode == "EDIT" and \
                fingerprint(b) == before_b
            a.collection.objects.link(f["b_mesh"])   # B's Edit Mode mesh shown in A too: a bystander (r3 MUST-7).
            floor_before = (len(f["floor"].data.uv_layers), len(f["floor"].material_slots))
            select(la, f["floor"], [f["floor"]])
            try:
                with bpy.context.temp_override(window=window()), bpy.context.temp_override(scene=a, view_layer=la):
                    result = sorted(bpy.ops.angelo.pixel_art("EXEC_DEFAULT", source="BLANK"))
                error = None
            except RuntimeError as failure:
                result, error = ["REFUSED"], str(failure).splitlines()[0][:200]
            details["pixel_bystander"] = {"result": result, "error": error, "b_mode": f["b_mesh"].mode}
            checks["pixel_refuses_with_a_bystander_in_edit_mode"] = result != ["FINISHED"] and \
                "B Mesh" in (error or "") and f["b_mesh"].mode == "EDIT" and \
                (len(f["floor"].data.uv_layers), len(f["floor"].material_slots)) == floor_before
            window().scene = a   # The card's Make runs while its window shows its own scene (card_scene.refused).
            state["phase"] = "pixel_card"
            return 0.5
        if phase == "pixel_card":
            details["window_pixel_card"] = (window().scene.name, f["b_mesh"].mode)
            select(la, f["floor"], [f["floor"]])
            pixel_card_bystander(f)
            la.objects.active = f["b_mesh"]
            with bpy.context.temp_override(window=window()):
                bpy.ops.object.mode_set(mode="OBJECT")
            a.collection.objects.unlink(f["b_mesh"])
            cables_prep(f)
            window().scene, window().view_layer = a, f["la2"]   # Lands on the next event loop pass.
            state["phase"] = "cables"
            return 0.5
        if phase == "cables":
            cables(f)
            state["phase"] = "complete"
    except Exception:
        details["error"] = traceback.format_exc()
    state["checks"]["angelo_enabled"] = bool(addon_utils.check("angelo_agent")[1])
    state["success"] = state["phase"] == "complete" and len(checks) >= 24 and all(checks.values())
    state.pop("fixture", None)
    REPORT.write_text(json.dumps(state, indent=2, default=str))
    print("ANGELO_CARD_LAUNCH_TARGETS", json.dumps({"success": state["success"], "phase": state["phase"]}), flush=True)
    bpy.ops.wm.quit_blender()
    return None


# Factory start-up enables no add-on: Angelo is enabled here (its operators), as other GUI suites do.
addon_utils.enable("angelo_agent", default_set=False, persistent=False)
bpy.app.timers.register(qa_boot.gated(tick), first_interval=1.0)
