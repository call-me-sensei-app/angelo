# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Decal Bake card with two windows in the running app (2.2.0 audit; doc/angelo/decals.rst, "Baking decals
down"): window 1 shows scene A, window 2 scene B, and the card is opened from window 2 for a mesh in B only. The bake's
steps run in Blender's own timers, whose context is window 1 (scene A), so every step must bake in the card's scene,
view layer and window:

1. no switch: the card's bake finishes on its mesh in B; A's engine and samples never change, B's are B's own
   between steps; the decals are hidden in B's view layer;
   Undo of the bake gives back the originals exactly; Redo brings back the same records, ownership token and
   outputs (by session_uid, which memfile Undo keeps);
2. Show Decals Again: refused by the card's gate while window 2 shows A (nothing changes); with window 2 back on B
   (window 1, where the timers run, still on A) the decals show again in B's view layer, the mesh's material back;
   its Undo restores the bake exactly and its Redo the originals;
3. a switch mid-bake: after the first step both windows show A (so the timers' context is A whichever window Blender
   runs them in); the bake still finishes on its mesh in B, A untouched.

Run through ``run_native_suites.py --gui --include test_blender_decal_bake_windows``; check
``decal-bake-windows.json`` for ``success`` and ``phase == "complete"``.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json  # noqa: E402
import tempfile  # noqa: E402
import time  # noqa: E402
import traceback  # noqa: E402
from pathlib import Path  # noqa: E402
from types import SimpleNamespace  # noqa: E402

import bmesh  # noqa: E402
import bpy  # noqa: E402

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-decal-bake-windows-qa"))
OUT.mkdir(parents=True, exist_ok=True)
import qa_boot  # noqa: E402
import qa_waits  # noqa: E402
from angelo_agent import card_host, card_scene, decal, decal_bake, decal_spec, product_env  # noqa: E402

product_env.clear('DISABLE_DEFAULT_CHAT')   # The default startup (the manifest's default_chat): Director and the chat.

bpy.context.preferences.view.show_splash = False
bpy.context.preferences.use_preferences_save = False
REPORT = OUT / "decal-bake-windows.json"
state = {"phase": "boot", "success": False, "checks": {}, "observed": {}, "seen_a": []}
checks = state["checks"]
held = {}
started = time.monotonic()


def check(name, ok, **observed):
    checks[name] = bool(ok)
    if observed:
        state["observed"][name] = observed


def finish(error=None):
    if error:
        state["error"] = "".join(traceback.format_exception(error)).replace("Traceback (most recent", "Trace (most recent")
    state["success"] = not error and state["phase"] == "complete" and bool(checks) and all(checks.values())
    state["failed_checks"] = [name for name, ok in checks.items() if not ok]
    state["elapsed_seconds"] = round(time.monotonic() - started, 1)
    REPORT.write_text(json.dumps(state, indent=2, default=str))
    print("ANGELO_DECAL_BAKE_WINDOWS", json.dumps({"success": state["success"], "phase": state["phase"],
                                                  "failed": state["failed_checks"]}), flush=True)
    bpy.ops.wm.quit_blender()


def wait(phase, condition, limit=120):
    since = state.setdefault("since", {}).setdefault(phase, time.monotonic())
    if condition():
        return True
    if time.monotonic() - since > limit * qa_waits.timeout_scale():
        raise AssertionError("Timed out in " + phase)
    return False


def _host(name, scene):
    """A UV-mapped plane with its own material and a decal, made in ``scene``'s window's scene, then moved to B."""
    mesh = bpy.data.meshes.new(name)
    bm = bmesh.new()
    bmesh.ops.create_grid(bm, x_segments=2, y_segments=2, size=1.0)
    bm.to_mesh(mesh)
    bm.free()
    obj = bpy.data.objects.new(name, mesh)
    scene.collection.objects.link(obj)
    uv = mesh.uv_layers.new(name="UVMap")
    for loop in mesh.loops:
        co = mesh.vertices[loop.vertex_index].co
        uv.data[loop.index].uv = (co.x + 0.5, co.y + 0.5)
    material = bpy.data.materials.new(name + " Paint")
    material.use_nodes = True
    mesh.materials.append(material)
    bpy.context.view_layer.update()
    made = [o for o, _ in decal.place(obj, decal_spec.validate({"decal": "vent", "size": [0.4, 0.2]}))]
    return obj, material, made


def _move(objects, scene):
    """Into ``scene`` only, in a collection of their own that its first view layer excludes: the bake must use the
    window's other layer."""
    shelf = bpy.data.collections.new("Wing parts")
    scene.collection.children.link(shelf)
    for obj in objects:
        shelf.objects.link(obj)
        for collection in list(obj.users_collection):
            if collection != shelf:
                collection.objects.unlink(obj)
    lit = scene.view_layers.new("Lit")
    first = scene.view_layers[0]
    with bpy.context.temp_override(scene=scene, view_layer=first):
        first.update()   # Its layer collections are made on first use.
    first.layer_collection.children[shelf.name].exclude = True
    return lit


def _view3d(window):
    area = next((a for a in window.screen.areas if a.type == 'VIEW_3D'), None)
    return area, (next((r for r in area.regions if r.type == 'WINDOW'), None) if area else None)


def settings(scene):
    return scene.render.engine, scene.cycles.samples


def setup():
    wm = bpy.context.window_manager
    w1 = wm.windows[0]
    a = w1.scene
    a.render.engine, a.cycles.samples = 'BLENDER_WORKBENCH', 37
    b = bpy.data.scenes.new("Hangar")
    b.render.engine, b.cycles.samples = 'BLENDER_EEVEE_NEXT' if 'BLENDER_EEVEE_NEXT' in {
        e.identifier for e in b.render.bl_rna.properties["engine"].enum_items} else 'BLENDER_EEVEE', 21
    with bpy.context.temp_override(window=w1):
        wing, paint, decals = _host("Wing", a)
    lit = _move([wing, *decals], b)   # In B only (its second layer): a bake in A has nothing to bake.
    with bpy.context.temp_override(window=w1):
        bpy.ops.wm.window_new_main()   # A main window of its own (window_new's child would share w1's scene).
    w2 = next(w for w in wm.windows if w != w1)
    w2.scene = b
    w2.view_layer = lit
    lit.objects.active = wing
    check("two_windows_show_two_scenes", w1.scene == a and w2.scene == b and w2.view_layer == lit,
          w1=w1.scene.name, w2=w2.scene.name, layer=w2.view_layer.name)
    # By session_uid, which Blender keeps across memfile Undo (Python references to IDs do not survive it).
    held.update(a=a.session_uid, b=b.session_uid, w1=w1.as_pointer(), w2=w2.as_pointer(), wing=wing.session_uid,
                paint=paint.session_uid, decals=[obj.session_uid for obj in decals],
                a_settings=settings(a), b_settings=settings(b))
    with bpy.context.temp_override(window=w1):
        bpy.ops.ed.undo_push(message="Decal suite setup")   # The step a bake's Undo goes back to.


def _uid(collection, uid):
    return next((block for block in collection if block.session_uid == uid), None)


def A():  # noqa: N802 - the scenes' and objects' names in the docstring
    return _uid(bpy.data.scenes, held["a"])


def B():  # noqa: N802
    return _uid(bpy.data.scenes, held["b"])


def WING():  # noqa: N802
    return _uid(bpy.data.objects, held["wing"])


def PAINT():  # noqa: N802
    return _uid(bpy.data.materials, held["paint"])


def DECALS():  # noqa: N802
    return [_uid(bpy.data.objects, uid) for uid in held["decals"]]


def dispatch(action):
    """A click on the card in window 2, through the card host's own gate (``card_scene.refused``): a scene action
    runs only while window 2 shows the card's scene. Returns whether it ran."""
    card = held["card"]
    host = SimpleNamespace(window=lambda: window(held["w2"]), close=lambda how=None: None, redraw=lambda: None)
    if card_scene.refused(card, action, host):
        return False
    with bpy.context.temp_override(window=window(held["w2"])):
        card.act(action, None, host)
    return True


def _undo(kind):
    with bpy.context.temp_override(window=window(held["w2"])):
        result = bpy.ops.ed.undo() if kind == "undo" else bpy.ops.ed.redo()
    state["observed"].setdefault("undo_calls", []).append([kind, sorted(result)])


def _baked_record():
    """The host's bake as identities: its slot's material, the outputs' token and the outputs, the originals."""
    wing = WING()
    record, originals = wing.get(decal_bake.OUTPUTS), wing.get(decal_bake.UNBAKED)
    return {"material": wing.material_slots[0].material.session_uid if wing.material_slots[0].material else None,
            "token": record.get("token") if record is not None else None,
            "outputs": sorted(record[k].session_uid for k in ("base", "orm", "normal", "material")
                              if record.get(k) is not None) if record is not None else [],
            "original": originals.get("0").session_uid if originals is not None and originals.get("0") else None}


def _layer():
    return B().view_layers["Lit"]   # The window's layer the bake runs in (the first one excludes the mesh).


def _unbaked():
    layer = _layer()
    wing = WING()
    return (wing.material_slots[0].material == PAINT() and decal_bake.UNBAKED not in wing
            and decal_bake.OUTPUTS not in wing
            and not any(obj.hide_get(view_layer=layer) or obj.angelo_decal.baked for obj in DECALS()))


def window(pointer):
    return next((w for w in bpy.context.window_manager.windows if w.as_pointer() == pointer), None)


def watch():
    """Between steps (this timer runs between the bake's ticks): A as it was, B as the person left it."""
    a, b = A(), B()
    state["seen_a"].append(settings(a) == held["a_settings"])
    held.setdefault("seen_b", []).append(settings(b) == held["b_settings"])


def baked_in_b():
    layer = _layer()
    wing = WING()
    return (wing.material_slots[0].material is not None
            and wing.material_slots[0].material.name.startswith(decal_bake.PREFIX)
            and all(obj.hide_get(view_layer=layer) for obj in DECALS()))


def tick():
    try:
        phase = state["phase"]
        if phase == "boot":
            if not wait("boot", lambda: qa_boot.started() and hasattr(bpy.types.Object, "angelo_decal")):
                return 0.2
            setup()
            state["phase"] = "open"
        elif phase == "open":
            w2 = window(held["w2"])
            area, region = _view3d(w2)
            with bpy.context.temp_override(window=w2, area=area, region=region):
                context_window = bpy.context.window
                state["observed"]["invoked_from"] = {
                    "windows": len(bpy.context.window_manager.windows), "same_as_w1": held["w1"] == held["w2"],
                    "window": context_window.as_pointer() == held["w2"] if context_window else None,
                    "scene": context_window.scene.name if context_window else None, "area": area is not None}
                state["observed"]["invoke"] = sorted(bpy.ops.angelo.decals('INVOKE_DEFAULT'))
            state["observed"]["queued"] = [sorted(vars(card)) [:40] for card in card_host.queued("decals")]
            state["phase"] = "opened"
        elif phase == "opened":
            if not wait("opened", lambda: card_host.is_active("decals") or card_host.active_card() is not None):
                return 0.2
            card = held["card"] = card_host.active_card()
            bound = getattr(card, "opened_scene", None)
            check("the_card_is_bound_to_scene_b", bound is not None and bound() == B(),
                  scene=bound().name if bound is not None and bound() is not None else None,
                  attributes=sorted(vars(card))[:60])
            if bound is None:
                raise AssertionError("the card was not bound to a scene")
            ran = dispatch("bake")   # As its button does, from window 2 (showing B).
            check("the_bake_starts", ran and not card.error and card.phase == "baking", error=card.error)
            state["phase"] = "baking"
        elif phase == "baking":
            card = held["card"]
            watch()
            if not wait("baking", lambda: card.phase != "baking"):
                return 0.1
            check("no_switch_the_bake_finishes_on_its_mesh_in_b", not card.error and baked_in_b(), error=card.error)
            check("no_switch_a_never_changes_and_b_is_its_own_between_steps", all(state["seen_a"])
                  and all(held["seen_b"]) and settings(A()) == held["a_settings"],
                  a=settings(A()), seen=len(state["seen_a"]))
            held["baked"] = _baked_record()
            _undo("undo")   # Undo of the bake: the originals and nothing of the bake.
            state["phase"] = "undone"
        elif phase == "undone":
            check("after_undo_the_card_reads_not_baked", not held["card"].baked)
            check("undo_of_the_bake_gives_back_the_originals_exactly", _unbaked(),
                  slot=WING().material_slots[0].material.name if WING().material_slots[0].material else None)
            _undo("redo")
            state["phase"] = "redone"
        elif phase == "redone":
            again = _baked_record()
            check("after_redo_the_card_reads_baked", held["card"].baked)
            check("redo_of_the_bake_brings_back_the_same_records_token_and_outputs", again == held["baked"]
                  and again["original"] == held["paint"] and again["token"] and len(again["outputs"]) == 4,
                  before=held["baked"], after=again)
            window(held["w2"]).scene = A()   # Window 2 switched to A.
            state["phase"] = "unbake"
        elif phase == "unbake":
            card = held["card"]
            refused = not dispatch("unbake")   # Window 2 shows A: the card's gate refuses, nothing changes.
            check("show_decals_again_from_a_window_on_another_scene_is_refused_changing_nothing", refused
                  and bool(card.error) and _baked_record() == held["baked"], error=card.error)
            # Back on B: the click runs; the timers' window 1 still shows A.
            window(held["w2"]).scene, window(held["w2"]).view_layer = B(), _layer()
            card.error = ""
            ran = dispatch("unbake")
            layer = _layer()
            check("unbake_in_a_switched_window_shows_the_decals_in_b", ran and not card.error
                  and WING().material_slots[0].material == PAINT()
                  and not any(obj.hide_get(view_layer=layer) for obj in DECALS()),
                  error=card.error, hidden=[obj.hide_get(view_layer=layer) for obj in DECALS()])
            _undo("undo")   # Undo of Show Decals Again: baked again, the same records.
            state["phase"] = "unbake_undone"
        elif phase == "unbake_undone":
            check("undo_of_show_decals_again_restores_the_bake_exactly", _baked_record() == held["baked"],
                  before=held["baked"], after=_baked_record())
            _undo("redo")
            state["phase"] = "unbake_redone"
        elif phase == "unbake_redone":
            check("redo_of_show_decals_again_gives_back_the_originals", _unbaked())
            window(held["w2"]).scene, window(held["w2"]).view_layer = B(), _layer()
            state["seen_a"], held["seen_b"] = [], []
            dispatch("bake")
            state["phase"] = "switch"
        elif phase == "switch":
            card = held["card"]
            if not wait("switch", lambda: card.phase != "baking" or card.step[0] >= 1):
                return 0.01
            # Strictly mid-bake (a pass done, more to come): no window shows B any more, so whichever window Blender
            # runs the timers in shows A.
            check("the_switch_comes_mid_bake", card.phase == "baking" and 1 <= card.step[0] < card.step[1],
                  step=list(card.step), phase=card.phase)
            held["switched_at"] = card.step[0]
            window(held["w2"]).scene = window(held["w1"]).scene = A()
            state["observed"]["timer_windows"] = "every window shows A"
            state["phase"] = "switched"
        elif phase == "switched":
            card = held["card"]
            watch()
            held["reached"] = max(held.get("reached", 0), card.step[0])
            if not wait("switched", lambda: card.phase != "baking"):
                return 0.1
            check("a_switch_mid_bake_still_finishes_on_its_mesh_in_b", not card.error and baked_in_b()
                  and held.get("reached", 0) > held["switched_at"], error=card.error,
                  switched_at=held["switched_at"], reached=held.get("reached"))
            check("a_switch_mid_bake_never_changes_a", all(state["seen_a"])
                  and settings(A()) == held["a_settings"], a=settings(A()))
            held["switched_bake"] = _baked_record()
            _undo("undo")   # Its Undo step: the bake undone, wherever the windows are now.
            state["phase"] = "switched_undone"
        elif phase == "switched_undone":
            check("undo_of_the_switched_bake_gives_back_the_originals", _unbaked())
            _undo("redo")
            state["phase"] = "switched_redone"
        elif phase == "switched_redone":
            check("redo_of_the_switched_bake_brings_it_back", _baked_record() == held["switched_bake"]
                  and baked_in_b(), before=held["switched_bake"], after=_baked_record())
            state["phase"] = "complete"
            finish()
            return None
        return 0.1
    except Exception as error:   # noqa: BLE001 - reported, then the app quits
        finish(error)
        return None


bpy.app.timers.register(tick, first_interval=1.0)
