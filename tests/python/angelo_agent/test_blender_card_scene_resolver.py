# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Every card launcher, run by a script under ``temp_override(scene=A)`` in a window showing scene B, resolves its
targets in A alone (``card_scene.resolve``; W-20, reviews r4 and r5 of the sky star merge).

Under that override Blender gives the scene and view layer of A but the selection of the window's own view layer
(``screen_context.cc``), so a launcher that read ``context.selected_objects`` beside A's active object wrote both
scenes (Tension Map added its modifier to B's mesh too). Here the window shows B, with B's mesh and rig selected; A has
its own mesh (active, selected), rig and camera. Each launcher runs from a script twice, with the window's 3D view as
the area and with no area (as ``EXEC_SCREEN`` leaves it). Checked for each: nothing in B changed (its objects'
modifiers, materials, data, shape keys, custom properties, transforms and animation, its engine, World, camera and
object count), and every card it asked for is bound to A with every target it took in A. A launcher that changes what
a window's views draw (UV Checker, Photo Drop, placing a light) refuses while the window shows another scene.

Factory-startup GUI, isolated state; cards are recorded as asked for, never shown; no provider, account or network.
Run through ``run_native_suites.py --gui --include test_blender_card_scene_resolver``; ``card-scene-resolver.json``
has ``success`` and ``phase == "complete"``.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).
import qa_boot  # noqa: E402  (Angelo's start-up is over: the shared boot gate)

import json
import tempfile
import traceback
from pathlib import Path

import addon_utils
import bpy

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-card-scene-resolver-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.setdefault("ANGELO_STATE_DIR", str(OUT / "state"))
os.environ.setdefault("ANGELO_CONNECTIONS_DIR", str(OUT / "accounts"))
os.environ["ANGELO_DISABLE_KEYCHAIN"] = "1"
os.environ["ANGELO_DISABLE_INTRO"] = "1"
REPORT = OUT / "card-scene-resolver.json"
state = {"phase": "startup", "checks": {}, "details": {}}

# (operator, how it runs, its properties). Every launcher that goes through card_scene.resolve (the host scanner,
# test_native_card_scene_resolver, keeps this list whole).
CASES = (
    ("tension_map", "EXEC_DEFAULT", {}), ("anime_card", "EXEC_DEFAULT", {}), ("shape_key_card", "EXEC_DEFAULT", {}),
    ("hand_grab_card", "EXEC_DEFAULT", {}), ("render_engine_set", "EXEC_DEFAULT", {"engine": "CYCLES"}),
    ("motion_combo", "EXEC_DEFAULT", {}), ("ai_inbetween", "EXEC_DEFAULT", {}),
    ("ai_motion", "EXEC_DEFAULT", {}), ("decals", "INVOKE_DEFAULT", {}),
    ("uv_checker", "EXEC_DEFAULT", {}), ("photo_drop", "INVOKE_DEFAULT", {"filepath": "PICTURE"}),
    ("bake_maps", "EXEC_DEFAULT", {}), ("detail_card", "EXEC_DEFAULT", {}), ("detail_panels", "INVOKE_DEFAULT", {}),
    ("detail_cables", "INVOKE_DEFAULT", {}), ("detail_pieces", "INVOKE_DEFAULT", {}),
    ("face_card", "EXEC_DEFAULT", {}), ("light_list", "INVOKE_DEFAULT", {}),
    ("light_place", "INVOKE_DEFAULT", {}), ("pixel_art", "INVOKE_DEFAULT", {}), ("scatter", "INVOKE_DEFAULT", {}),
    ("skeleton_check", "EXEC_DEFAULT", {}), ("sky", "INVOKE_DEFAULT", {}), ("camera_look", "INVOKE_DEFAULT", {}),
    ("ai_render", "EXEC_DEFAULT", {}), ("bevel_edit_tool", "EXEC_DEFAULT", {}),
    ("stylized_hair_card", "EXEC_DEFAULT", {}), ("cloth_refit_card", "EXEC_DEFAULT", {}),
    ("garment_studio_card", "EXEC_DEFAULT", {}), ("char_precision_card", "EXEC_DEFAULT", {}),
    ("char_conform_card", "EXEC_DEFAULT", {}), ("rig_transfer_card", "EXEC_DEFAULT", {}),
    ("takes_card", "EXEC_DEFAULT", {}), ("light_mixer_card", "EXEC_DEFAULT", {}),
    ("animator_pack_card", "EXEC_DEFAULT", {}), ("volume_array_card", "EXEC_DEFAULT", {}),
    ("shelves_migrator_card", "EXEC_DEFAULT", {}),
)
VIEW_CHANGERS = {"uv_checker", "photo_drop", "light_place"}   # They change what the window's views draw.
# What each launch must do on this fixture, asserted exactly (W-20 r2: no case passes by asking for nothing): the
# kind of card it opens for A and the objects it takes there (each by name, all in A), or None for no card.
KITS = {"A Mesh", "A Rig"}
EXPECT = {
    "tension_map": ("tension_map", {"A Mesh"}), "anime_card": ("anime_toolkit", {"A Mesh"}),
    "shape_key_card": ("shape_keys", {"A Mesh"}), "hand_grab_card": ("hand_grab", {"A Rig", "A Mesh"}),
    "render_engine_set": (None, set()), "motion_combo": ("motion_combo", set()),
    "ai_inbetween": ("ai_inbetween", set()), "ai_motion": ("ai_motion", set()),
    "decals": ("decals", {"A Mesh"}), "bake_maps": ("bake_maps", {"A Mesh"}), "detail_card": ("detail_kit", KITS),
    "detail_panels": ("detail_kit", KITS), "detail_cables": ("detail_kit", KITS), "detail_pieces": ("detail_kit", KITS),
    "face_card": ("face_expressions", {"A Mesh"}), "light_list": ("light_list", set()),
    "pixel_art": ("pixel_art", {"A Mesh"}), "scatter": ("scatter", KITS), "skeleton_check": ("skeleton_check", {"A Rig"}),
    "sky": ("sky", set()), "camera_look": ("camera_look", {"A Camera"}), "ai_render": ("ai_render", set()),
    "bevel_edit_tool": ("bevel_edit", {"A Mesh"}),
    "stylized_hair_card": ("stylized_hair", KITS), "cloth_refit_card": ("cloth_refit", {"A Mesh"}),
    "garment_studio_card": ("garment_studio", {"A Mesh"}), "char_precision_card": ("char_precision", {"A Mesh"}),
    "char_conform_card": ("char_conform", {"A Mesh"}), "rig_transfer_card": ("rig_transfer", {"A Mesh"}),
    "takes_card": ("takes", set()), "light_mixer_card": ("light_mixer", set()),
    "animator_pack_card": ("animator_pack", KITS), "volume_array_card": ("volume_array", {"A Mesh"}),
    "shelves_migrator_card": ("shelves_migrator", set()),
}
# Each launch's own result (an INVOKE or a card that only opens ends CANCELLED: opening changes nothing, no Undo step).
FINISHES = {"tension_map", "anime_card", "shape_key_card", "hand_grab_card", "render_engine_set", "ai_inbetween",
            "ai_motion", "motion_combo", "bake_maps", "face_card", "skeleton_check", "ai_render", "bevel_edit_tool",
            "stylized_hair_card", "cloth_refit_card", "garment_studio_card", "char_precision_card",
            "char_conform_card", "rig_transfer_card", "takes_card",
            "light_mixer_card", "animator_pack_card", "volume_array_card", "shelves_migrator_card"}
# Guarded launchers (grant_guard: only the person's click): a script's call refuses; the person's, stood in for by
# C's harness scope (this suite runs with --enable-event-simulate), launches.
GRANTED = {"ai_render"}
NOT_SHOWN = "This window shows another scene than"
NOT_YOURS = "Only your own click in Angelo can do this"
WRITES = {"render_engine_set": lambda a: a.render.engine == "CYCLES"}   # A launch's own write, in A.


def mesh(scene, name, location):
    data = bpy.data.meshes.new(name)
    data.from_pydata([(-1, -1, 0), (1, -1, 0), (1, 1, 0), (-1, 1, 0), (-1, -1, 2), (1, -1, 2), (1, 1, 2), (-1, 1, 2)],
                     [], [(0, 1, 2, 3), (4, 7, 6, 5), (0, 4, 5, 1), (1, 5, 6, 2), (2, 6, 7, 3), (3, 7, 4, 0)])
    data.uv_layers.new(name="UVMap")
    data.materials.append(bpy.data.materials.new(name + " Material"))
    obj = bpy.data.objects.new(name, data)
    obj.location = location
    scene.collection.objects.link(obj)
    return obj


def rig(scene, name):
    obj = bpy.data.objects.new(name, bpy.data.armatures.new(name))
    scene.collection.objects.link(obj)
    return obj


def camera(scene, name):
    obj = bpy.data.objects.new(name, bpy.data.cameras.new(name))
    obj.location = (0.0, -10.0, 2.0)
    obj.rotation_euler = (1.4, 0.0, 0.0)
    scene.collection.objects.link(obj)
    scene.camera = obj
    return obj


def build():
    window = bpy.context.window_manager.windows[0]
    b = window.scene
    b.name = "Resolver B"
    for obj in list(b.objects):
        bpy.data.objects.remove(obj)
    a = bpy.data.scenes.new("Resolver A")
    a.world = bpy.data.worlds.new("A World")
    for scene, prefix in ((a, "A"), (b, "B")):
        body, bones = mesh(scene, prefix + " Mesh", (0, 0, 0)), rig(scene, prefix + " Rig")
        camera(scene, prefix + " Camera")
        scene.render.engine = "BLENDER_EEVEE"
        layer = scene.view_layers[0]
        for obj in (body, bones):
            obj.select_set(True, view_layer=layer)
        layer.objects.active = body
    picture = OUT / "picture.png"
    if not picture.exists():
        image = bpy.data.images.new("Resolver Picture", 4, 4)
        image.filepath_raw, image.file_format = str(picture), "PNG"
        image.save()
        bpy.data.images.remove(image)
    return a, b, window, str(picture)


def fingerprint(scene):
    rows = []
    for obj in sorted(scene.objects, key=lambda o: o.name):
        keys = getattr(getattr(obj.data, "shape_keys", None), "key_blocks", ())
        rows.append((obj.name, obj.type, tuple(m.type for m in obj.modifiers),
                     tuple(s.material.name if s.material else None for s in obj.material_slots),
                     getattr(obj.data, "name", None), len(keys), tuple(sorted(obj.keys())),
                     tuple(round(v, 6) for v in obj.location), tuple(round(v, 6) for v in obj.scale),
                     bool(obj.animation_data and obj.animation_data.action), obj.parent.name if obj.parent else None))
    views = []   # What the window's views draw (B's): an overlay a launcher turned on there is a write to B too.
    for window in bpy.context.window_manager.windows:
        if window.scene != scene:
            continue
        for area in [a for a in window.screen.areas if a.type == 'VIEW_3D']:
            space = area.spaces.active
            views.append((space.overlay.show_overlays, getattr(space.overlay, "show_tension", None),
                          getattr(getattr(space, "uv_checker", None), "show", None), space.shading.type))
    return {"objects": rows, "engine": scene.render.engine, "world": scene.world.name if scene.world else None,
            "camera": scene.camera.name if scene.camera else None, "keys": sorted(scene.keys()), "views": views}


def registration(op):
    """How the operator is found: by ``bpy.ops`` and by its RNA type (a wrapper exists for any name)."""
    try:
        rna = getattr(bpy.ops.angelo, op).get_rna_type().identifier
    except (AttributeError, KeyError, RuntimeError) as failure:
        rna = "%s: %s" % (type(failure).__name__, failure)
    return {"ops": hasattr(bpy.ops.angelo, op), "rna": rna == "ANGELO_OT_" + op,
            "types": hasattr(bpy.types, "ANGELO_OT_" + op)}, rna


def run(a, b, window, picture):
    from angelo_agent import card_host, card_scene, grant_guard
    asked = []
    original = card_host.request, card_host.pump, card_host.is_active, card_host.close

    def request(card, scene=None, scope=None):   # Bound as the host binds it, then kept instead of shown.
        card_scene.bind(card, scene, scope)
        asked.append((card, scene, scope))
    card_host.request = request
    card_host.pump = lambda *args, **kwargs: None
    card_host.is_active = lambda *args, **kwargs: False
    card_host.close = lambda *args, **kwargs: None
    area = max((x for x in window.screen.areas if x.type == 'VIEW_3D'), key=lambda x: x.width * x.height)
    region = next(r for r in area.regions if r.type == 'WINDOW')
    results = {}
    try:
        for op, how, props in CASES:
            props = {k: (picture if v == "PICTURE" else v) for k, v in props.items()}
            variants = [("area", {"area": area, "region": region}, False), ("no_area", {}, False)]
            if op in GRANTED:   # The person's launch, and a script's that must refuse.
                variants = [(name, extra, True) for name, extra, _ in variants] + [("script", {}, False)]
            for variant, extra, person in variants:
                key = "%s %s" % (op, variant)
                before, asked[:] = fingerprint(b), []
                error = None
                registered, rna = registration(op)
                if not all(registered.values()):   # Says which lookup failed, and what the RNA lookup found.
                    results[key] = {"missing": True, **registered, "rna_found": rna}
                    continue
                seen = returned = None
                a.render.engine = "BLENDER_EEVEE"   # Fresh for each variant: a write is this run's own.
                operators = grant_guard.stand_in() if person else bpy.ops.angelo
                try:   # A window override resets the scene: the scene override goes inside it, as a script's does.
                    with bpy.context.temp_override(window=window, **extra):
                        with bpy.context.temp_override(scene=a, view_layer=a.view_layers[0]):
                            seen = (bpy.context.scene.name, window.scene.name)
                            returned = sorted(getattr(operators, op)(how, **props))
                except (RuntimeError, TypeError) as failure:   # A refusal, or a poll that A's context fails.
                    error = str(failure).splitlines()[0][:200] if str(failure) else type(failure).__name__
                bound = []
                for card, scene, scope in asked:
                    held = getattr(card, "scene_scope", None)
                    taken = held.taken() if held is not None else []
                    opened = getattr(card, "opened_scene", None)
                    bound.append({"kind": getattr(card, "kind", type(card).__name__),
                                  "bound_scene": getattr(opened() if opened else None, "name", None),
                                  "scope_scene": getattr(getattr(held, "scene", None), "name", None),
                                  "explicit_scene": getattr(scene, "name", None),
                                  "targets": [o.name for o in taken if o is not None],
                                  "targets_in_a": all(o is None or a.objects.get(o.name) == o for o in taken)})
                results[key] = {"b_unchanged": fingerprint(b) == before, "cards": bound, "error": error,
                                "seen": seen, "returned": returned,
                                "wrote_a": WRITES[op](a) if op in WRITES else None}
    finally:
        card_host.request, card_host.pump, card_host.is_active, card_host.close = original
    return results


def check(results):
    checks = state["checks"]
    for op, _how, _props in CASES:
        for variant in ("area", "no_area") + (("script",) if op in GRANTED else ()):
            key = "%s %s" % (op, variant)
            result = results.get(key, {})
            if result.get("missing"):
                checks[key + " registered"] = False
                continue
            cards = result.get("cards", [])
            checks[key + " ran under the override"] = result.get("seen") == ("Resolver A", "Resolver B")
            checks[key + " leaves B unchanged"] = bool(result.get("b_unchanged"))
            checks[key + " binds its cards to A"] = all(
                c["bound_scene"] == "Resolver A" and c["scope_scene"] == "Resolver A" and c["targets_in_a"]
                for c in cards)
            error = result.get("error") or ""
            if op in VIEW_CHANGERS:   # The window shows B: a launcher that changes its views refuses, saying why.
                checks[key + " refuses a window showing another scene"] = not cards and NOT_SHOWN in error
                continue
            if op in GRANTED and variant == "script":   # Only the person's click launches it.
                checks[key + " refuses a script"] = not cards and NOT_YOURS in error
                continue
            kind, targets = EXPECT[op]
            expected = ["FINISHED"] if op in FINISHES else ["CANCELLED"]
            checks[key + " ran without a refusal"] = not error and result.get("returned") == expected
            kinds = [c["kind"] for c in cards]
            checks[key + " opened exactly its card for A"] = kinds == ([kind] if kind else [])
            checks[key + " took exactly its targets in A"] = {t for c in cards for t in c["targets"]} == targets
            if op in WRITES:
                checks[key + " wrote A"] = bool(result.get("wrote_a"))
    state["details"]["results"] = results
    state["details"]["opened_a_card"] = sorted({key for key, r in results.items() if r.get("cards")})


def extras(a, b, window):
    """Held-out case beyond the launcher list (W-20 r3): B's 3D view hides meshes by type; a launch for A reads A's
    selection with A's own visibility, so Tension Map takes both of A's selected meshes and writes both. (Scatter's
    and Pixel Art's direct execution across scenes are the per-card lane's, fix/v2.3.0-card-scope-actions.)"""
    from angelo_agent import card_host, card_scene
    checks, details = state["checks"], state["details"]
    second = mesh(a, "A Mesh 2", (4.0, 0.0, 0.0))
    layer = a.view_layers[0]
    second.select_set(True, view_layer=layer)
    layer.objects.active = a.objects["A Mesh"]
    views = [x.spaces.active for x in window.screen.areas if x.type == 'VIEW_3D']
    for space in views:
        space.show_object_viewport_mesh = False
    original = card_host.request, card_host.pump, card_host.is_active, card_host.close
    asked = []
    card_host.request = lambda card, scene=None, scope=None: (card_scene.bind(card, scene, scope),
                                                               asked.append(card))
    card_host.pump = lambda *args, **kwargs: None
    card_host.is_active = lambda *args, **kwargs: False
    card_host.close = lambda *args, **kwargs: None
    area = max((x for x in window.screen.areas if x.type == 'VIEW_3D'), key=lambda x: x.width * x.height)
    region = next(r for r in area.regions if r.type == 'WINDOW')
    try:
        for variant, extra in (("area", {"area": area, "region": region}), ("no_area", {})):
            asked[:] = []
            for obj in (a.objects["A Mesh"], second):
                for modifier in [m for m in obj.modifiers if m.type == 'TENSION']:
                    obj.modifiers.remove(modifier)
            with bpy.context.temp_override(window=window, **extra):
                with bpy.context.temp_override(scene=a, view_layer=layer):
                    bpy.ops.angelo.tension_map("EXEC_DEFAULT")
            taken = {o.name for c in asked for o in c.scene_scope.taken() if o is not None}
            written = {o.name for o in (a.objects["A Mesh"], second) if any(m.type == 'TENSION' for m in o.modifiers)}
            details["filtered " + variant] = {"taken": sorted(taken), "written": sorted(written)}
            checks["tension_map %s under B's type filter takes A's two meshes" % variant] = \
                taken == {"A Mesh", "A Mesh 2"} and written == taken
        # W-20 r5: another view layer of the window's own scene B, its two meshes selected there, the window's view
        # hiding meshes: the launch reads that layer's own visibility.
        other = b.view_layers.new("Resolver B Other")
        extra = mesh(b, "B Mesh 2", (4.0, 0.0, 0.0))
        for obj in (b.objects["B Mesh"], extra):
            obj.select_set(True, view_layer=other)
        other.objects.active = b.objects["B Mesh"]
        asked[:] = []
        with bpy.context.temp_override(window=window, area=area, region=region):
            with bpy.context.temp_override(scene=b, view_layer=other):
                bpy.ops.angelo.tension_map("EXEC_DEFAULT")
        taken = {o.name for c in asked for o in c.scene_scope.taken() if o is not None}
        written = {o.name for o in (b.objects["B Mesh"], extra) if any(m.type == 'TENSION' for m in o.modifiers)}
        details["other layer"] = {"taken": sorted(taken), "written": sorted(written)}
        checks["tension_map in another layer of the window's scene takes its two meshes"] = \
            taken == {"B Mesh", "B Mesh 2"} and written == taken
    finally:
        for space in views:
            space.show_object_viewport_mesh = True
        card_host.request, card_host.pump, card_host.is_active, card_host.close = original


def finish():
    state["success"] = state["phase"] == "complete" and bool(state["checks"]) and all(state["checks"].values())
    REPORT.write_text(json.dumps(state, indent=2, default=str))
    print("ANGELO_CARD_SCENE_RESOLVER", json.dumps({"success": state["success"], "phase": state["phase"]}),
          flush=True)
    bpy.ops.wm.quit_blender()


def tick():
    try:
        import angelo_agent
        state["checks"]["angelo enabled"] = bool(addon_utils.check("angelo_agent")[1])
        angelo_agent.ensure_deferred_registered(catch_errors=True)   # Its launchers register after the first frame.
        a, b, window, picture = build()
        state["phase"] = "launchers"
        check(run(a, b, window, picture))
        state["phase"] = "extras"
        extras(a, b, window)
        state["phase"] = "complete"
    except Exception:
        state["details"]["error"] = traceback.format_exc()
    finish()
    return None


# Factory start-up enables no add-on: Angelo is enabled here (its launchers, the cards' host), as other GUI suites do.
addon_utils.enable("angelo_agent", default_set=False, persistent=False)
bpy.app.timers.register(qa_boot.gated(tick), first_interval=1.0)   # Acts once start-up's tab build is over.
