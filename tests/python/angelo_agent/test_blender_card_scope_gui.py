# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A card's UV Layout run keeps its launch view layer in a real window (W-20 review r1 MUSTs 1-2).

One scene, two view layers: LA shows only mesh A (collection CB excluded), LB only mesh B (CA excluded). The window
shows LB with B active. Bake Maps' own Unwrap action (``bake_maps_card_unwrap.unwrap``) is run for A with the card
bound to LA, as a card opened in LA whose window switched to LB:

* B in Object Mode, then B in Edit Mode: the run enters Edit Mode on A (Blender's UV operators read their edit object
  from the window's own layer, ``screen_context.cc``, unless the run gives it), lays A's UVs out inside the tile, puts A
  back in Object Mode and says nothing failed; B's mode, active state and UVs are untouched.
* B in Edit Mode and shown in LA too: Unwrap is refused naming B (Blender's UV operators would edit it), nothing
  changes. The dialog's own path with an armature active and B selected: the armature never enters Edit Mode and is
  active again afterwards.
* LA removed while a slow pack runs (the scene survives), with A still shown by LB and with A excluded from every
  other layer: the run is stopped and put back (``_Drain``): A's UVs as they were, A in Object Mode, UV Sync Selection
  as it was, no drain left; LA's active object before the run (X, shown in LB too) was borrowed for A and is never
  given to LB, whose active object stays B (r5 SHOULD). Each success case requires the run seen and A's UVs changed.

Run through ``run_native_suites.py --gui --include test_blender_card_scope_gui``; ``card-scope-gui.json`` has
``success`` and ``phase == "complete"``. Factory start-up; no provider, account or network.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import random
import tempfile
import time
import traceback
from pathlib import Path
from types import SimpleNamespace

import bmesh
import bpy

assert not bpy.app.background
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-card-scope-gui-qa"))
OUT.mkdir(parents=True, exist_ok=True)
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))
from angelo_agent import bake_maps_card_unwrap, card_host, card_scene, uv_layout_ui  # noqa: E402

state = {"success": False, "checks": {}, "observed": {}, "phase": "setup"}
checks, observed = state["checks"], state["observed"]
TICK = 0.1
run = {}
# One budget (W-20 final review NIT): the most seconds each kind of case may wait, how many of each run, and the
# app's start; their total is this suite's timeout in native_suite_manifest.py (pinned by a host test). A split-view
# unwrap measured 62-70 s on the lane VM (Quality pack); a refused or cancelled run ends within a second or two.
ALLOWANCE = {"run": 60, "split": 150, "cancelled": 60, "layer_gone": 30, "drain": 30}
CASES = {"run": 7, "split": 3, "cancelled": 1, "layer_gone": 2, "drain": 2}
STARTUP = 60
BUDGET = STARTUP + sum(ALLOWANCE[kind] * CASES[kind] for kind in CASES)


def write():
    (OUT / "card-scope-gui.json").write_text(json.dumps(state, indent=2, default=str))


def window():
    return bpy.context.window_manager.windows[0]


def plates(name, count, seed, collection):
    rng = random.Random(seed)
    bm = bmesh.new()
    uv = bm.loops.layers.uv.new("UVMap")   # A planar layout to start from (each plate its own island).
    for k in range(count):
        s = 0.1 + rng.random() ** 2 * 1.2
        pts = [(0, 0), (1, 0), (1, 0.35), (0.35, 0.35), (0.35, 1), (0, 1)] if k % 2 else \
            [(0, 0), (1, 0), (rng.uniform(0.2, 0.8), rng.uniform(0.4, 1.0))]
        ox, oy = rng.uniform(-8, 8), rng.uniform(-8, 8)
        face = bm.faces.new([bm.verts.new((ox + x * s, oy + y * s, k * 0.01)) for x, y in pts])
        for loop in face.loops:
            loop[uv].uv = (0.5 + loop.vert.co.x * 0.05, 0.5 + loop.vert.co.y * 0.05)
    mesh = bpy.data.meshes.new(name)
    bm.to_mesh(mesh)
    bm.free()
    obj = bpy.data.objects.new(name, mesh)
    collection.objects.link(obj)
    return obj


def uvs(obj):
    if obj.mode == "EDIT":
        bm = bmesh.from_edit_mesh(obj.data)
        layer = bm.loops.layers.uv.active
        return [tuple(round(c, 6) for c in loop[layer].uv) for f in bm.faces for loop in f.loops] if layer else []
    layer = obj.data.uv_layers.active
    return [tuple(round(c, 6) for c in loop.uv) for loop in layer.data] if layer else []


def running():
    return any(op.bl_idname == "ANGELO_OT_uv_layout_run" for w in bpy.context.window_manager.windows
               for op in w.modal_operators)


def layer_collection(view_layer, name):
    stack = [view_layer.layer_collection]
    while stack:
        item = stack.pop()
        if item.collection.name == name:
            return item
        stack.extend(item.children)
    return None


def build(count_a, b_edit, a_in_lb=False, b_in_la=False):
    """A in CA (shown only in LA, unless ``a_in_lb``), B in CB (shown only in LB, unless ``b_in_la``); the window
    shows LB with B active."""
    win = window()
    with bpy.context.temp_override(window=win):
        if bpy.context.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
    bpy.data.batch_remove(tuple(bpy.data.objects) + tuple(c for c in bpy.data.collections if c.name in ("CA", "CB")))
    scene = win.scene
    if win.view_layer.name == "LA":
        win.view_layer = next(vl for vl in scene.view_layers if vl.name != "LA")
    for layer in [vl for vl in scene.view_layers if vl.name == "LA"]:
        scene.view_layers.remove(layer)
    ca, cb = bpy.data.collections.new("CA"), bpy.data.collections.new("CB")
    scene.collection.children.link(ca)
    scene.collection.children.link(cb)
    a, b = plates("A", count_a, 3, ca), plates("B", 12, 5, cb)
    lb = win.view_layer
    lb.name = "LB"
    la = scene.view_layers.new("LA")
    layer_collection(la, "CB").exclude = not b_in_la
    layer_collection(lb, "CA").exclude = not a_in_lb
    with bpy.context.temp_override(window=win):   # B gets UVs of its own, checked unchanged.
        lb.objects.active = b
        b.select_set(True, view_layer=lb)
        bpy.ops.object.mode_set(mode="EDIT")
        bpy.ops.mesh.select_all(action="SELECT")
        bpy.ops.uv.smart_project(angle_limit=1.15, island_margin=0.0)
        if not b_edit:
            bpy.ops.object.mode_set(mode="OBJECT")
    la.objects.active = a
    a.select_set(True, view_layer=la)
    return scene, la, lb, a, b


def view3d_area(win):
    area = next(a for a in win.screen.areas if a.type == "VIEW_3D")
    region = next(r for r in area.regions if r.type == "WINDOW")
    return area, region


class _OriginHost(card_host.Host):
    """Real ``card_host.Host`` (inheriting ``origin()`` and ``window()``) with timer/redraw hooks for the fixture."""

    def __init__(self, host_state, *, after_calls=None, redraws=None):
        super().__init__(host_state)
        self._after_calls = after_calls
        self._redraws = redraws

    def redraw(self):
        if self._redraws is not None:
            self._redraws.append(True)

    def after(self, seconds, function):
        if self._after_calls is not None:
            self._after_calls.append(seconds)
        bpy.app.timers.register(function, first_interval=seconds)


def card_for(scene, la, a, size=1024, *, with_origin=False, after_calls=None, redraws=None):
    """What Bake Maps' card holds when it was opened in LA: its scope (card_scene.Scope), A held, its size."""
    card = SimpleNamespace(held=SimpleNamespace(get=lambda name: a if name == a.name else None),
                           size=size, error="", _version=0)
    card_scene.Scope(scene, la).bind(card)
    if with_origin:
        win = window()
        area, _region = view3d_area(win)
        host = _OriginHost(card_host.HostState(card=card, window=win.session_uid, area=area.session_uid,
                                               token=object()),
                           after_calls=after_calls, redraws=redraws)
    else:
        host = SimpleNamespace(window=window, redraw=lambda: redraws.append(True) if redraws is not None else None,
                               after=lambda delay, fn: (
                                   after_calls.append(delay) if after_calls is not None else None,
                                   bpy.app.timers.register(fn, first_interval=delay)))
    return card, host


def start_case(tag, b_edit, b_in_la=False):
    scene, la, lb, a, b = build(30, b_edit, b_in_la=b_in_la)
    run.update(tag=tag, scene=scene, la=la, lb=lb, a=a, b=b, a_uvs=uvs(a), b_uvs=uvs(b), b_mode=b.mode,
               started=time.monotonic(), seen=False)
    card, host = card_for(scene, la, a)
    run["card"] = card
    bake_maps_card_unwrap.unwrap(card, "A", host)


def finish_case(tag):
    a, b, lb, card = run["a"], run["b"], run["lb"], run["card"]
    after = uvs(a)
    inside = after and all(-1e-4 <= c <= 1 + 1e-4 for uv in after for c in uv) and len(set(after)) > 3
    observed[tag] = {"seconds": round(time.monotonic() - run["started"], 2), "a_mode": a.mode, "b_mode": b.mode,
                     "error": card.error, "ran": run["seen"], "a_changed": after != run["a_uvs"],
                     "lb_active": getattr(lb.objects.active, "name", None)}
    checks[tag + "_ran_and_laid_a_out"] = run["seen"] and bool(inside) and after != run["a_uvs"] and not card.error
    checks[tag + "_a_back_in_object_mode"] = a.mode == "OBJECT"
    checks[tag + "_b_untouched"] = b.mode == run["b_mode"] and uvs(b) == run["b_uvs"] and lb.objects.active == b


def start_layer_gone(tag, a_in_lb):
    scene, la, lb, a, b = build(160, False, a_in_lb=a_in_lb)   # A slow pack in LA; LA goes while it runs.
    x = bpy.data.objects.new("X", None)   # LA's active before the run, shown in both layers: borrowed for A.
    scene.collection.objects.link(x)
    la.objects.active, lb.objects.active = x, b
    run.update(tag=tag, scene=scene, la=la, lb=lb, a=a, b=b, before=uvs(a), sync=scene.tool_settings.use_uv_select_sync,
               started=time.monotonic(), seen=False)
    with bpy.context.temp_override(window=window()), bpy.context.temp_override(
            scene=scene, view_layer=la, active_object=a, object=a, selected_objects=[a]):
        bpy.ops.angelo.uv_layout_run("INVOKE_DEFAULT", spec=json.dumps(
            {"texture_size": 1024, "unwrap": "KEEP", "search": 32, "packer": "QUALITY"}), objects=json.dumps(["A"]))


def busy():
    from _bpy import _angelo_jobs
    return running() or uv_layout_ui._draining or _angelo_jobs.progress(run["scene"], "UV_PACK") is not None


def armature_case():
    """The dialog's own path: C selected, an armature active in the window's layer (LB)."""
    scene, la, lb, a, b = build(30, False)
    arm = bpy.data.objects.new("Rig", bpy.data.armatures.new("Rig"))
    scene.collection.objects.link(arm)
    for obj in lb.objects:
        obj.select_set(obj == b, view_layer=lb)
    lb.objects.active = arm
    run.update(scene=scene, lb=lb, b=b, arm=arm, b_uvs=uvs(b), started=time.monotonic(), seen=False)
    with bpy.context.temp_override(window=window()):
        bpy.ops.angelo.uv_layout_run("INVOKE_DEFAULT", spec=json.dumps(
            {"texture_size": 1024, "unwrap": "KEEP", "search": 0, "packer": "QUALITY"}), objects=json.dumps(["B"]))


def r3_linked_dup_obj_case():
    """R3 MUST 1a: Alt+D linked duplicates [A, A_Dup] both in OBJECT mode through real angelo.uv_layout_run."""
    scene, la, lb, a, _b = build(30, False)
    win = window()
    win.view_layer = la
    a_dup = bpy.data.objects.new("A_Dup", a.data)
    bpy.data.collections["CA"].objects.link(a_dup)
    for obj in la.objects:
        obj.select_set(obj in (a, a_dup), view_layer=la)
    la.objects.active = a
    run.update(scene=scene, la=la, lb=lb, a=a, a_dup=a_dup, a_uvs=uvs(a), started=time.monotonic(), seen=False)
    area, region = view3d_area(win)
    with bpy.context.temp_override(window=win, area=area, region=region):
        bpy.ops.angelo.uv_layout_run("INVOKE_DEFAULT", spec=json.dumps(
            {"texture_size": 1024, "unwrap": "SMART", "search": 0, "packer": "QUALITY"}),
            objects=json.dumps(["A", "A_Dup"]))
    run["seen"] = running()


def r3_linked_dup_active_case():
    """R3 MUST 1b: DupA in EDIT mode, DupA_Linked active OBJECT, both requested via real angelo.uv_layout_run."""
    scene, la, lb, a, _b = build(30, False)
    win = window()
    win.view_layer = la
    a_dup = bpy.data.objects.new("A_Dup", a.data)
    bpy.data.collections["CA"].objects.link(a_dup)
    for obj in la.objects:
        obj.select_set(obj == a, view_layer=la)
    la.objects.active = a
    area, region = view3d_area(win)
    with bpy.context.temp_override(window=win, area=area, region=region):
        bpy.ops.object.mode_set(mode="EDIT")
    a_dup.select_set(True, view_layer=la)
    la.objects.active = a_dup
    run.update(scene=scene, la=la, lb=lb, a=a, a_dup=a_dup, a_uvs=uvs(a), started=time.monotonic(), seen=False)
    with bpy.context.temp_override(window=win, area=area, region=region):
        bpy.ops.angelo.uv_layout_run("INVOKE_DEFAULT", spec=json.dumps(
            {"texture_size": 1024, "unwrap": "SMART", "search": 0, "packer": "QUALITY"}),
            objects=json.dumps(["A_Dup", "A"]))
    run["seen"] = running()


def r3_bake_local_view_case():
    """R3 MUST 2: Bake Maps Unwrap in real Local View via real card_host.Host + Host.origin()."""
    scene, la, lb, a, b = build(30, True, b_in_la=True)
    win = window()
    win.view_layer = la
    for obj in la.objects:
        obj.select_set(obj == a, view_layer=la)
    la.objects.active = a
    area, region = view3d_area(win)
    with bpy.context.temp_override(window=win, area=area, region=region):
        bpy.ops.view3d.localview(frame_selected=False)
    space = area.spaces.active
    checks["r3_local_view_setup_isolated_a"] = (
        space.local_view is not None
        and a.visible_get(view_layer=la, viewport=space)
        and not b.visible_get(view_layer=la, viewport=space)
        and b.visible_get(view_layer=la))
    card, host = card_for(scene, la, a, with_origin=True)
    run.update(tag="r3_bake_local_view", scene=scene, la=la, lb=lb, a=a, b=b, card=card,
               a_uvs=uvs(a), b_uvs=uvs(b), b_mode=b.mode, started=time.monotonic(), seen=False)
    bake_maps_card_unwrap.unwrap(card, "A", host)
    run["seen"] = running()


def r3_bake_sculpt_case():
    """R3 MUST 3a: Bake Maps Unwrap from real SCULPT mode via real card_host.Host."""
    scene, la, lb, a, b = build(30, False)
    win = window()
    win.view_layer = la
    for obj in la.objects:
        obj.select_set(obj == a, view_layer=la)
    la.objects.active = a
    area, region = view3d_area(win)
    with bpy.context.temp_override(window=win, area=area, region=region):
        bpy.ops.object.mode_set(mode="SCULPT")
    checks["r3_sculpt_setup"] = a.mode == "SCULPT"
    after_calls = []
    card, host = card_for(scene, la, a, with_origin=True, after_calls=after_calls)
    run.update(tag="r3_bake_sculpt", scene=scene, la=la, lb=lb, a=a, b=b, card=card, after_calls=after_calls,
               a_uvs=uvs(a), b_uvs=uvs(b), b_mode=b.mode, started=time.monotonic(), seen=False)
    bake_maps_card_unwrap.unwrap(card, "A", host)
    run["seen"] = running()


def split_panes(win):
    """The window's first 3D view (the card's, ``card_for``) and a second one split from it (made once)."""
    views = [area for area in win.screen.areas if area.type == "VIEW_3D"]
    if len(views) < 2:
        area, region = view3d_area(win)
        with bpy.context.temp_override(window=win, area=area, region=region):
            bpy.ops.screen.area_split(direction="VERTICAL", factor=0.5)
        views = [area for area in win.screen.areas if area.type == "VIEW_3D"]
    return views[0], views[1]


def isolate(win, area, obj, layer):
    """``area`` in Local View of ``obj`` alone (the layer synced first: a just-linked object has no base yet)."""
    layer.update()
    for other in layer.objects:
        other.select_set(other == obj, view_layer=layer)
    layer.objects.active = obj
    region = next(r for r in area.regions if r.type == "WINDOW")
    with bpy.context.temp_override(window=win, area=area, region=region):
        bpy.ops.view3d.localview(frame_selected=False)


def leave_local_views(win):
    for area in [a for a in win.screen.areas if a.type == "VIEW_3D" and a.spaces.active.local_view is not None]:
        region = next(r for r in area.regions if r.type == "WINDOW")
        with bpy.context.temp_override(window=win, area=area, region=region):
            bpy.ops.view3d.localview(frame_selected=False)


def uv_area(obj):
    """The summed UV area of ``obj``'s faces on its active map (0 for none: a default map is all zero), read
    through bmesh so an object still in Edit Mode reads its live map."""
    editing = obj.mode == "EDIT"
    bm = bmesh.from_edit_mesh(obj.data) if editing else bmesh.new()
    if not editing:
        bm.from_mesh(obj.data)
    layer = bm.loops.layers.uv.active
    total = 0.0
    for face in bm.faces if layer is not None else ():
        pts = [loop[layer].uv for loop in face.loops]
        total += abs(sum(p.x * q.y - q.x * p.y for p, q in zip(pts, pts[1:] + pts[:1]))) / 2
    if not editing:
        bm.free()
    return total


def final_split_case(tag):
    """W-20 final review MUST: Bake Maps Unwrap of a mesh without UVs in a split view. ``other_pane``: the card's
    pane is in Local View of another mesh and only the other pane shows the target; ``card_pane``: the target is in
    the card pane's Local View; ``no_pane``: both panes are in Local View of another mesh (the window alone)."""
    scene, la, lb, a, b = build(30, False)
    win = window()
    win.view_layer = la
    target = plates("T", 12, 11, bpy.data.collections["CA"])
    target.data.uv_layers.remove(target.data.uv_layers[0])
    la.update()   # Linked just now: its base exists once the layer syncs (W-20 final review follow-up).
    card_pane, other_pane = split_panes(win)
    isolate(win, card_pane, target if tag == "card_pane" else a, la)
    if tag == "no_pane":
        isolate(win, other_pane, a, la)
    for obj in la.objects:
        obj.select_set(obj == a, view_layer=la)
    la.objects.active = a
    la.update()   # Local View bits reach the objects on evaluation, as a redraw does before any click.
    shown = [target.visible_get(view_layer=la, viewport=area.spaces.active) for area in (card_pane, other_pane)]
    checks["final_split_%s_setup" % tag] = (
        not target.data.uv_layers and card_pane.spaces.active.local_view is not None
        and shown == {"other_pane": [False, True], "card_pane": [True, True], "no_pane": [False, False]}[tag])
    card, host = card_for(scene, la, target, with_origin=True)
    run.update(tag=tag, scene=scene, la=la, lb=lb, a=a, t=target, card=card, a_uvs=uvs(a),
               started=time.monotonic(), seen=False)
    bake_maps_card_unwrap.unwrap(card, "T", host)
    run["seen"] = running()


def finish_split_case():
    tag, t, a, card = run["tag"], run["t"], run["a"], run["card"]
    after = uvs(t)
    inside = after and all(-1e-4 <= c <= 1 + 1e-4 for uv in after for c in uv) and len(set(after)) > 3
    from _bpy import _angelo_jobs
    observed["final_split_" + tag] = {"ran": run["seen"], "error": card.error, "t_mode": t.mode, "running": running(),
                                      "pack_job": _angelo_jobs.progress(run["scene"], "UV_PACK"),
                                      "seconds": round(time.monotonic() - run["started"], 2),
                                      "maps": [layer.name for layer in t.data.uv_layers], "uv_area": uv_area(t)}
    checks["final_split_%s_unwrapped_with_real_uvs" % tag] = (
        run["seen"] and not card.error and t.mode == "OBJECT" and len(t.data.uv_layers) == 1 and bool(inside)
        and uv_area(t) > 1e-3)
    checks["final_split_%s_others_untouched" % tag] = a.mode == "OBJECT" and uvs(a) == run["a_uvs"]
    leave_local_views(window())


def faces_selected(obj):
    return [face.select for face in bmesh.from_edit_mesh(obj.data).faces]


def cancelled_setup(tag):
    """A pack Blender itself cancels: T (no UV map, in Edit Mode) laid out from a 3D view whose Local View hides
    it, so Smart Project skips it and Pack Islands finds no UVs (W-20 final review follow-up)."""
    from _bpy import _angelo_uv_inspect
    scene, la, lb, a, b = build(30, False)
    win = window()
    win.view_layer = la
    target = plates("T", 12, 11, bpy.data.collections["CA"])
    target.data.uv_layers.remove(target.data.uv_layers[0])
    la.update()
    area, _other = split_panes(win)
    isolate(win, area, a, la)
    for obj in la.objects:
        obj.select_set(obj == target, view_layer=la)
    la.objects.active = target
    with bpy.context.temp_override(window=win):   # Edit Mode from the window, which no Local View filters.
        bpy.ops.object.mode_set(mode="EDIT")
    la.update()
    space = area.spaces.active
    checks["cancelled_%s_setup" % tag] = (
        space.local_view is not None and not target.visible_get(view_layer=la, viewport=space)
        and target.mode == "EDIT" and target.select_get(view_layer=la) and not target.data.uv_layers)
    settings = scene.tool_settings
    before = {"sync": settings.use_uv_select_sync, "native": repr(_angelo_uv_inspect.unwrap_settings(scene)),
              "faces": faces_selected(target)}
    region = next(r for r in area.regions if r.type == "WINDOW")
    run.update(tag=tag, scene=scene, la=la, a=a, t=target, before=before, started=time.monotonic(), seen=False)
    return win, area, region


def finish_cancelled(tag, failure):
    """The refusal, no UV map left, the face selection, active object and the scene's UV settings as they were."""
    from _bpy import _angelo_uv_inspect
    from angelo_agent import uv_layout_refusals
    scene, la, t, before = run["scene"], run["la"], run["t"], run["before"]
    maps = list(bmesh.from_edit_mesh(t.data).loops.layers.uv.keys()) if t.mode == "EDIT" else None
    faces = faces_selected(t) if t.mode == "EDIT" else None
    after = {"sync": scene.tool_settings.use_uv_select_sync, "native": repr(_angelo_uv_inspect.unwrap_settings(scene))}
    observed["cancelled_" + tag] = {"failure": repr(failure), "maps": maps, "t_mode": t.mode, "running": running(),
                                    "faces_back": faces == before["faces"], "settings_back": after == {
                                        "sync": before["sync"], "native": before["native"]}}
    checks["cancelled_%s_refused_nothing_packed" % tag] = (
        isinstance(failure, uv_layout_refusals.Refusal) and failure.template is uv_layout_refusals.NOTHING_PACKED)
    checks["cancelled_%s_no_new_uv_map" % tag] = maps == []
    checks["cancelled_%s_selection_and_settings_back" % tag] = (
        faces == before["faces"] and la.objects.active == t and t.select_get(view_layer=la)
        and after["sync"] == before["sync"] and after["native"] == before["native"])
    with bpy.context.temp_override(window=window()):
        bpy.ops.object.mode_set(mode="OBJECT")
    leave_local_views(window())


def cancelled_sync_case():
    """The synchronous driver (``uv_layout.run``, as Pixel Art and the agent's job use it)."""
    from angelo_agent import uv_layout, uv_layout_refusals
    win, area, region = cancelled_setup("sync")
    failure = None
    try:
        with bpy.context.temp_override(window=win, area=area, region=region):
            uv_layout.run([run["t"]], {"texture_size": 1024, "unwrap": "SMART", "search": 0, "packer": "FAST"})
    except uv_layout_refusals.Refusal as error:
        failure = error
    finish_cancelled("sync", failure)


def cancelled_modal_start():
    """The modal driver (``angelo.uv_layout_run``, each pack a Pack Islands job)."""
    win, area, region = cancelled_setup("modal")
    t, la = run["t"], run["la"]
    with bpy.context.temp_override(window=win, area=area, region=region), bpy.context.temp_override(
            scene=run["scene"], view_layer=la, active_object=t, object=t, selected_objects=[t]):
        started = bpy.ops.angelo.uv_layout_run("INVOKE_DEFAULT", spec=json.dumps(
            {"texture_size": 1024, "unwrap": "SMART", "search": 0, "packer": "FAST"}), objects=json.dumps(["T"]))
    held = uv_layout_ui._running[-1] if uv_layout_ui._running else None
    run.update(layout=getattr(held, "layout", None), seen=running(), invoked=sorted(started))


def r3_bake_failed_restore_case():
    """R3 MUST 3b: Failed Bake Maps Unwrap restores borrowed selection immediately without scheduling _watch."""
    scene, la, lb, a, b = build(30, True, b_in_la=True)
    win = window()
    win.view_layer = la
    prev = plates("Prev", 6, 9, bpy.data.collections["CA"])
    la.update()   # Linked just now: selecting before the layer syncs set nothing (W-20 final review follow-up).
    for obj in la.objects:
        obj.select_set(obj == prev, view_layer=la)
    la.objects.active = prev
    checks["r3_failed_restore_setup_prev_selected"] = (
        la.objects.active == prev and prev.select_get(view_layer=la) and not a.select_get(view_layer=la))
    b_before = uvs(b)
    after_calls, redraws = [], []
    card, host = card_for(scene, la, a, with_origin=True, after_calls=after_calls, redraws=redraws)
    bake_maps_card_unwrap.unwrap(card, "A", host)
    observed["r3_bake_failed_restore"] = {
        "error": card.error, "running": running(),
        "active": getattr(la.objects.active, "name", None),
        "prev_selected": prev.select_get(view_layer=la),
        "a_selected": a.select_get(view_layer=la),
        "after_calls": len(after_calls), "redraws": len(redraws),
    }
    checks["r3_failed_restore_refused_b"] = "B" in card.error and not running()
    checks["r3_failed_restore_immediate_selection"] = (
        la.objects.active == prev and prev.select_get(view_layer=la)
        and not a.select_get(view_layer=la) and card.unwrap_selection is None)
    checks["r3_failed_restore_no_watch_and_b_untouched"] = (
        len(after_calls) == 0 and len(redraws) >= 1 and b.mode == "EDIT" and uvs(b) == b_before)
    win.view_layer = lb
    with bpy.context.temp_override(window=win):
        bpy.ops.object.mode_set(mode="OBJECT")


def tick():
    try:
        phase = state["phase"]
        if phase == "setup":
            bpy.context.preferences.view.show_splash = False
            if not hasattr(bpy.types, "ANGELO_OT_uv_layout_run"):
                bpy.utils.register_class(uv_layout_ui.ANGELO_OT_uv_layout_run)
            start_case("b_object", False)
            state["phase"] = "b_object"
            return TICK
        run["seen"] = run.get("seen") or running()
        if phase in ("b_object", "b_edit"):
            if (running() or run["a"].mode != "OBJECT") and time.monotonic() - run["started"] < ALLOWANCE["run"]:
                return TICK
            finish_case(phase)
            if phase == "b_object":
                start_case("b_edit", True)
                state["phase"] = "b_edit"
                return TICK
            with bpy.context.temp_override(window=window()):
                bpy.ops.object.mode_set(mode="OBJECT")
            start_case("b_shared_edit", True, b_in_la=True)   # B in Edit Mode, shown in LA too: refused.
            state["phase"] = "b_shared_edit"
            return TICK
        if phase == "b_shared_edit":
            a, b, card = run["a"], run["b"], run["card"]
            observed[phase] = {"error": card.error, "ran": run["seen"], "b_mode": b.mode, "a_mode": a.mode}
            checks["b_shared_edit_refused_naming_b"] = "B" in card.error and not run["seen"]
            checks["b_shared_edit_nothing_changed"] = b.mode == "EDIT" and uvs(b) == run["b_uvs"] and \
                a.mode == "OBJECT" and uvs(a) == run["a_uvs"]
            with bpy.context.temp_override(window=window()):
                bpy.ops.object.mode_set(mode="OBJECT")
            armature_case()
            state["phase"] = "armature"
            return TICK
        if phase == "armature":
            if (running() or run["b"].mode != "OBJECT") and time.monotonic() - run["started"] < ALLOWANCE["run"]:
                return TICK
            arm, b, lb = run["arm"], run["b"], run["lb"]
            observed[phase] = {"ran": run["seen"], "arm_mode": arm.mode, "b_mode": b.mode,
                               "active": getattr(lb.objects.active, "name", None), "b_changed": uvs(b) != run["b_uvs"]}
            checks["armature_never_enters_edit_mode"] = run["seen"] and arm.mode == "OBJECT" and b.mode == "OBJECT"
            checks["armature_active_given_back"] = lb.objects.active == arm
            r3_linked_dup_obj_case()
            state["phase"] = "r3_linked_dup_obj"
            return TICK
        if phase == "r3_linked_dup_obj":
            if (running() or run["a"].mode != "OBJECT") and time.monotonic() - run["started"] < ALLOWANCE["run"]:
                return TICK
            a, a_dup = run["a"], run["a_dup"]
            after = uvs(a)
            inside = after and all(-1e-4 <= c <= 1 + 1e-4 for uv in after for c in uv) and len(set(after)) > 3
            observed[phase] = {"ran": run["seen"], "a_mode": a.mode, "dup_mode": a_dup.mode,
                               "a_changed": after != run["a_uvs"]}
            checks["r3_linked_dup_obj_ran_and_packed"] = run["seen"] and bool(inside) and after != run["a_uvs"]
            checks["r3_linked_dup_obj_back_in_object"] = a.mode == "OBJECT" and a_dup.mode == "OBJECT"
            r3_linked_dup_active_case()
            state["phase"] = "r3_linked_dup_active"
            return TICK
        if phase == "r3_linked_dup_active":
            if running() and time.monotonic() - run["started"] < ALLOWANCE["run"]:
                return TICK
            a, a_dup, la = run["a"], run["a_dup"], run["la"]
            after = uvs(a)
            inside = after and all(-1e-4 <= c <= 1 + 1e-4 for uv in after for c in uv) and len(set(after)) > 3
            observed[phase] = {"ran": run["seen"], "a_mode": a.mode, "dup_mode": a_dup.mode,
                               "a_changed": after != run["a_uvs"]}
            checks["r3_linked_dup_active_ran_and_kept_owner_edit"] = (
                run["seen"] and bool(inside) and after != run["a_uvs"] and a.mode == "EDIT" and a_dup.mode == "OBJECT")
            # Negative check: only A_Dup requested while A stays in EDIT outside the request -> refused naming A.
            win = window()
            area, region = view3d_area(win)
            before_neg = uvs(a)
            neg_err = ""
            try:
                with bpy.context.temp_override(window=win, area=area, region=region):
                    neg_res = bpy.ops.angelo.uv_layout_run("INVOKE_DEFAULT", spec=json.dumps(
                        {"texture_size": 1024, "unwrap": "SMART", "search": 0, "packer": "FAST"}),
                        objects=json.dumps(["A_Dup"]))
                    neg_refused = False   # A silent cancellation is not the refusal (W-20 final review NIT).
            except RuntimeError as error:
                neg_err = str(error)
                from angelo_agent import uv_layout_refusals   # Exactly the owner, never "A_Dup" (final review NIT).
                neg_refused = uv_layout_refusals.text(uv_layout_refusals.Refusal(
                    uv_layout_refusals.OTHER_EDITING, name="A")) in [
                    line.strip().removeprefix("Error: ") for line in neg_err.splitlines()]
            checks["r3_linked_dup_outside_owner_refused"] = (
                neg_refused and not running() and a.mode == "EDIT" and uvs(a) == before_neg)
            observed["r3_linked_dup_outside_owner"] = {"refused": neg_refused, "error": neg_err, "a_mode": a.mode}
            la.objects.active = a
            with bpy.context.temp_override(window=win, area=area, region=region):
                bpy.ops.object.mode_set(mode="OBJECT")
            r3_bake_local_view_case()
            state["phase"] = "r3_bake_local_view"
            return TICK
        if phase == "r3_bake_local_view":
            if (running() or run["a"].mode != "OBJECT") and time.monotonic() - run["started"] < ALLOWANCE["run"]:
                return TICK
            a, b, card = run["a"], run["b"], run["card"]
            after = uvs(a)
            inside = after and all(-1e-4 <= c <= 1 + 1e-4 for uv in after for c in uv) and len(set(after)) > 3
            observed[phase] = {"ran": run["seen"], "a_mode": a.mode, "b_mode": b.mode,
                               "error": card.error, "a_changed": after != run["a_uvs"]}
            checks["r3_bake_local_view_ran_and_packed"] = (
                run["seen"] and bool(inside) and after != run["a_uvs"] and not card.error)
            checks["r3_bake_local_view_a_object_b_untouched"] = (
                a.mode == "OBJECT" and b.mode == "EDIT" and uvs(b) == run["b_uvs"])
            win = window()
            area, region = view3d_area(win)
            if area.spaces.active.local_view is not None:
                with bpy.context.temp_override(window=win, area=area, region=region):
                    bpy.ops.view3d.localview(frame_selected=False)
            win.view_layer = run["lb"]
            with bpy.context.temp_override(window=win):
                bpy.ops.object.mode_set(mode="OBJECT")
            r3_bake_sculpt_case()
            state["phase"] = "r3_bake_sculpt"
            return TICK
        if phase == "r3_bake_sculpt":
            if (running() or run["a"].mode != "OBJECT" or run["card"].unwrap_selection is not None) \
                    and time.monotonic() - run["started"] < ALLOWANCE["run"]:
                return TICK
            a, card = run["a"], run["card"]
            after = uvs(a)
            inside = after and all(-1e-4 <= c <= 1 + 1e-4 for uv in after for c in uv) and len(set(after)) > 3
            observed[phase] = {"ran": run["seen"], "a_mode": a.mode, "error": card.error,
                               "a_changed": after != run["a_uvs"]}
            checks["r3_bake_sculpt_ran_and_packed"] = (
                run["seen"] and bool(inside) and after != run["a_uvs"] and not card.error and a.mode == "OBJECT")
            # The card's watcher (moved here from the background suite, whose fixture cannot start the modal
            # runner: W-20 final review SHOULD): scheduled once, it ends with the selection given back.
            checks["r3_bake_sculpt_watch_scheduled_and_finished"] = (
                run["after_calls"][:1] == [0.5] and card.unwrap_selection is None
                and run["la"].objects.active == a and a.select_get(view_layer=run["la"]))
            final_split_case("other_pane")
            state["phase"] = "final_split"
            return TICK
        if phase == "final_split":
            if (running() or run["t"].mode != "OBJECT") and time.monotonic() - run["started"] < ALLOWANCE["split"]:
                return TICK   # A Quality pack's search on a slow machine: a hang still ends the case, named.
            finish_split_case()
            following = {"other_pane": "card_pane", "card_pane": "no_pane"}.get(run["tag"])
            if following:
                final_split_case(following)
                return TICK
            cancelled_sync_case()
            cancelled_modal_start()
            state["phase"] = "cancelled_modal"
            return TICK
        if phase == "cancelled_modal":
            if running() and time.monotonic() - run["started"] < ALLOWANCE["cancelled"]:
                return TICK
            layout = run.get("layout")
            checks["cancelled_modal_ran_as_a_job_run"] = run["seen"] and run["invoked"] == ["RUNNING_MODAL"]
            finish_cancelled("modal", getattr(layout, "failure", None))
            r3_bake_failed_restore_case()
            start_layer_gone("layer_gone_shown", True)
            state["phase"] = "layer_gone"
            return TICK
        if phase == "layer_gone":
            from _bpy import _angelo_jobs
            run["seen_pack"] = run.get("seen_pack") or _angelo_jobs.progress(run["scene"], "UV_PACK") is not None
            if not run["seen_pack"] and running() and time.monotonic() - run["started"] < ALLOWANCE["layer_gone"]:
                return TICK
            run["mid_pack"] = run["seen_pack"] and running()
            run["scene"].view_layers.remove(run["la"])
            run["removed_at"] = time.monotonic()
            state["phase"] = "draining"
            return TICK
        if phase == "draining":
            if busy() and time.monotonic() - run["removed_at"] < ALLOWANCE["drain"]:
                return TICK
            a, tag = run["a"], run["tag"]
            observed[tag] = {"mid_pack": run["mid_pack"], "mode": a.mode, "uvs_back": uvs(a) == run["before"],
                             "sync_back": run["scene"].tool_settings.use_uv_select_sync == run["sync"],
                             "seconds": round(time.monotonic() - run["removed_at"], 2),
                             "lb_active": getattr(run["lb"].objects.active, "name", None)}
            checks[tag + "_mid_pack"] = run["mid_pack"]
            checks[tag + "_lb_active_kept"] = run["lb"].objects.active == run["b"]
            checks[tag + "_put_back"] = not busy() and a.mode == "OBJECT" and uvs(a) == run["before"] and \
                run["scene"].tool_settings.use_uv_select_sync == run["sync"]
            if tag == "layer_gone_shown":   # Again with A excluded from every other layer.
                run["seen_pack"] = False
                start_layer_gone("layer_gone_excluded", False)
                state["phase"] = "layer_gone"
                return TICK
            state["phase"] = "complete"
            state["success"] = all(checks.values()) and len(checks) >= 48
            write()
            bpy.ops.wm.quit_blender()
            return None
    except Exception:
        state["error"] = traceback.format_exc()
        write()
        bpy.ops.wm.quit_blender()
        return None
    write()
    return TICK


bpy.app.timers.register(tick, first_interval=1)
