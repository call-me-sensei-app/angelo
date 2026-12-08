# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Detail Kit's bounds and edge cases in the running app (doc/angelo/detail_kit.rst, "Limits").

Background. Every case is a held-out shape the kit was not built on. The work bound reads what reaches the modifier:
a 512-sided cap, a Subdivision Surface modifier above it, a second Add Panels on the first one's output. The node's
own limit holds a live edit (Panel Size lowered on the modifier, a modifier moved above it) and passes an over-limit
region through. Pipes refuse couplings closer than two radii or too many in all, and the node keeps a live edit under
``detail_spec.MAX_COUPLINGS``. Two Selected calls keep their own faces. FACING picks the same faces in the node and
the estimate under non-uniform scale; sizes are world metres on a scaled object; a long quad makes square panels; a
concave n-gon's panels stay inside it; the gap is a distance on both axes. Linked data, anchors in another scene and
the cables' collection. Writes detail-limits.json under ANGELO_QA_DIR.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import hashlib  # noqa: F401  (digests)
import json
import tempfile
import time
import traceback
from pathlib import Path

import bpy
import numpy as np

from angelo_agent import detail_nodes, detail_pieces_ui, detail_spec, detail_system, detail_ui  # noqa: E402

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-detail-limits"))
OUT.mkdir(parents=True, exist_ok=True)
REPORT = {"phase": "start", "success": False, "checks": {}, "details": {}, "facts": {}}


def check(name, passed, detail=""):
    REPORT["checks"][name] = bool(passed)
    REPORT["details"][name] = str(detail)


def fresh():
    bpy.ops.wm.read_factory_settings(use_empty=True)


def evaluated(obj):
    """World positions, face count and the top faces' world corner lists of ``obj``'s evaluated mesh."""
    depsgraph = bpy.context.evaluated_depsgraph_get()
    source = obj.evaluated_get(depsgraph)
    mesh = source.to_mesh()
    try:
        co = detail_system._world_points(mesh, obj.matrix_world)
        role = detail_system._attribute(mesh, detail_spec.ROLE_ATTRIBUTE, "FACE")
        tops = [[co[v] for v in poly.vertices] for poly in mesh.polygons
                if role is not None and role[poly.index] == detail_spec.ROLES["top"]]
        return co, len(mesh.polygons), tops
    finally:
        source.to_mesh_clear()


def digest(obj):
    co, faces, _ = evaluated(obj)
    return hashlib.sha256(np.round(co, 5).tobytes()).hexdigest() + ":%d" % faces


def refused(label, call, reason):
    groups = len(bpy.data.node_groups)
    try:
        call()
    except detail_spec.DetailError as error:
        got = (error.details or {}).get("reason")
        check(label, got == reason and len(bpy.data.node_groups) == groups, "%s: %s" % (got, error))
        return
    check(label, False, "no refusal")


def all_passed(label, receipt):
    failed = [c for c in receipt["checks"] if not c["passed"]]
    check(label + "_checks", not failed, failed)


def mesh_object(name, verts, faces):
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(verts, [], faces)
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    bpy.context.view_layer.objects.active = obj
    return obj


def grid(name, cuts, size):
    bpy.ops.mesh.primitive_grid_add(x_subdivisions=cuts, y_subdivisions=cuts, size=size)
    obj = bpy.context.active_object
    obj.name = name
    return obj


# -- the work bound reads what reaches the modifier ---------------------------------------------------------------
def bound():
    fresh()
    bpy.ops.mesh.primitive_cylinder_add(vertices=512, radius=1.0, depth=0.2)
    cap = bpy.context.active_object   # Its top is one 512-cornered face: once estimated as 4,096 panels at most.
    top = {"faces": "FACING", "direction": [0.0, 0.0, 1.0], "angle": 5.0}
    receipt = detail_ui.apply_panels(bpy.context, cap, dict(top, panel_size=0.004, greeble_chance=0.0))
    check("ngon_cap_estimate_covers_the_node", 4096 * 4 < receipt["panels"] <= receipt["estimate"]
          and not receipt["capped"], "%d panels, estimate %d" % (receipt["panels"], receipt["estimate"]))
    cap.modifiers.clear()
    refused("ngon_cylinder_refused", lambda: detail_ui.apply_panels(bpy.context, cap, dict(
        top, angle=180.0, panel_size=0.001)), "too_many_panels")   # Its 512 long sides too, as strips.
    check("ngon_refusal_adds_nothing", not cap.modifiers)
    all_passed("ngon_cap", receipt)

    fresh()
    hull = grid("Hull", 100, 10.0)
    hull.modifiers.new("Smooth", "SUBSURF").levels = 3   # The normal hard-surface stack: 64 faces per base face.
    base = len(hull.data.polygons)
    _, upstream, _ = evaluated(hull)
    refused("subsurf_above_refused", lambda: detail_ui.apply_panels(bpy.context, hull, {"panel_size": 1.0}),
            "too_many_panels")
    hull.modifiers["Smooth"].levels = 1
    receipt = detail_ui.apply_panels(bpy.context, hull, {"panel_size": 1.0, "greeble_chance": 0.0})
    _, level1, _ = evaluated(hull)
    check("subsurf_input_counted", receipt["input_faces"] == base * 4 and receipt["unchosen_faces"] == 0,
          "input %d, base %d, level 3 made %d" % (receipt["input_faces"], base, upstream))
    all_passed("subsurf", receipt)

    fresh()
    plate = grid("Plate", 4, 4.0)
    first = detail_ui.apply_panels(bpy.context, plate, {"panel_size": 1.0, "variation": 0.0, "greeble_chance": 0.0})
    _, made, _ = evaluated(plate)
    second = detail_ui.apply_panels(bpy.context, plate, {"panel_size": 1.0, "variation": 0.0, "greeble_chance": 0.0})
    check("second_call_reads_the_first", second["input_faces"] == made and second["estimate"] >= made,
          "first made %d faces; the second read %d, estimated %d" % (made, second["input_faces"], second["estimate"]))
    REPORT["facts"]["two_calls"] = {"first_panels": first["panels"], "second_input": second["input_faces"]}


def live_edits():
    fresh()
    plate = grid("Deck", 10, 10.0)   # 100 faces of 1 m2.
    receipt = detail_ui.apply_panels(bpy.context, plate, {"panel_size": 1.0, "greeble_chance": 0.0})
    start = time.perf_counter()
    detail_system.set_inputs(plate, receipt["modifier"], {"Panel Size": 0.001})
    facts = detail_system.panel_facts(plate, bpy.context.evaluated_depsgraph_get())
    seconds = time.perf_counter() - start
    check("live_edit_stays_under_the_limit", facts["capped"] and 0 < facts["panels"] <= detail_spec.MAX_PANELS,
          "%d panels, capped %s, %.2f s" % (facts["panels"], facts["capped"], seconds))
    REPORT["facts"]["live_edit_s"] = round(seconds, 2)
    detail_system.set_inputs(plate, receipt["modifier"], {"Panel Size": 1.0})
    smooth = plate.modifiers.new("Smooth", "SUBSURF")
    smooth.levels = 6   # 409,600 faces reach the panels: over the limit before any split.
    bpy.ops.object.modifier_move_to_index(modifier="Smooth", index=0)
    _, faces, _ = evaluated(plate)
    facts = detail_system.panel_facts(plate, bpy.context.evaluated_depsgraph_get())
    check("over_limit_region_passes_through", facts["capped"] and facts["panels"] == 0 and faces == 100 * 4 ** 6,
          "%d faces, %d panels" % (faces, facts["panels"]))


def pipes():
    fresh()
    names = []
    for i in range(16):
        empty = bpy.data.objects.new("Post %d" % i, None)
        bpy.context.scene.collection.objects.link(empty)
        empty.location = (100.0 * i, 0.0, 0.0)
        names.append(empty.name)
    refused("couplings_too_close", lambda: detail_ui.apply_cables(
        bpy.context, names[:2], [], {"style": "PIPE", "count": 64, "coupling_spacing": 0.001}), "couplings_too_close")
    refused("too_many_couplings", lambda: detail_ui.apply_cables(
        bpy.context, names, [], {"style": "PIPE", "count": 64, "coupling_spacing": 1.2}), "too_many_couplings")
    receipt = detail_ui.apply_cables(bpy.context, names[:2], [], {"style": "PIPE", "count": 64})
    obj = bpy.data.objects[receipt["object"]]
    _, plain, _ = evaluated(obj)
    detail_system.set_inputs(obj, detail_system.CABLES_MODIFIER, {"Coupling Spacing": 0.001, "Radius": 1e-4})
    _, coupled, _ = evaluated(obj)
    couplings = (coupled - plain) / detail_spec.RING_FACES
    check("live_couplings_bounded", 0 < couplings <= detail_spec.MAX_COUPLINGS + 64, "%d couplings" % couplings)


# -- choices, sizes and shapes --------------------------------------------------------------------------------------
def selections():
    fresh()
    deck = grid("Deck", 6, 3.0)
    for poly in deck.data.polygons:
        poly.select = poly.index < 6
    first = detail_ui.apply_panels(bpy.context, deck, {"faces": "SELECTED", "seed": 1})
    before = digest(deck)
    for poly in deck.data.polygons:
        poly.select = poly.index >= 30
    second = detail_ui.apply_panels(bpy.context, deck, {"faces": "SELECTED", "seed": 1})
    deck.modifiers[second["modifier"]].show_viewport = False
    check("second_selected_keeps_the_first", digest(deck) == before and first["attribute"] != second["attribute"]
          and first["chosen_faces"] == 6 and second["chosen_faces"] == 6, "%s, %s" % (first["attribute"],
                                                                                     second["attribute"]))

    fresh()
    bpy.ops.mesh.primitive_uv_sphere_add(segments=32, ring_count=16)
    pod = bpy.context.active_object
    pod.scale = (1.0, 1.0, 3.0)   # Non-uniform: a local angle is not the world one.
    bpy.context.view_layer.update()
    receipt = detail_ui.apply_panels(bpy.context, pod, {"faces": "FACING", "direction": [0.0, 0.0, 1.0],
                                                        "angle": 40.0, "greeble_chance": 0.0})
    check("facing_node_matches_estimate", receipt["chosen_faces"] == receipt["input_faces"] - receipt["roles"]["base"],
          "estimate chose %d, node %d" % (receipt["chosen_faces"], receipt["input_faces"] - receipt["roles"]["base"]))

    fresh()
    bpy.ops.mesh.primitive_plane_add(size=100.0)
    tiny = bpy.context.active_object
    tiny.scale = (0.01, 0.01, 0.01)   # An import in centimetres: 1 m across in the world.
    receipt = detail_ui.apply_panels(bpy.context, tiny, {"panel_size": 0.25, "variation": 0.0, "greeble_chance": 0.0})
    check("world_metres", receipt["panels"] == 16, "%d panels of 0.25 m on a 1 m plane" % receipt["panels"])


def shapes():
    fresh()
    bpy.ops.mesh.primitive_plane_add(size=1.0)
    strip = bpy.context.active_object
    strip.scale = (10.0, 1.0, 1.0)   # A 10:1 face: once split into 10:1 slivers.
    receipt = detail_ui.apply_panels(bpy.context, strip, {"panel_size": 0.5, "variation": 0.0, "gap": 0.01,
                                                          "greeble_chance": 0.0})
    _, _, tops = evaluated(strip)
    aspects = []
    for top in tops:
        edges = [np.linalg.norm(top[(i + 1) % len(top)] - top[i]) for i in range(len(top))]
        aspects.append(max(edges) / max(min(edges), 1e-9))
    check("long_face_square_panels", receipt["panels"] == 40 and receipt["estimate"] == 40 and max(aspects) < 1.5,
          "%d panels (estimate %d), worst aspect %.2f" % (receipt["panels"], receipt["estimate"], max(aspects)))

    fresh()
    ell = mesh_object("Ell", [(0, 0, 0), (2, 0, 0), (2, 1, 0), (1, 1, 0), (1, 2, 0), (0, 2, 0)], [(0, 1, 2, 3, 4, 5)])
    receipt = detail_ui.apply_panels(bpy.context, ell, {"panel_size": 0.25, "greeble_chance": 0.0})
    _, _, tops = evaluated(ell)
    centres = np.array([np.mean(top, axis=0) for top in tops])
    outside = (centres[:, 0] > 1.0 + 1e-4) & (centres[:, 1] > 1.0 + 1e-4)
    check("concave_ngon_inside", len(tops) > 0 and not outside.any() and receipt["panels"] == len(tops),
          "%d of %d panels in the notch" % (int(outside.sum()), len(tops)))

    fresh()
    plate = mesh_object("Plate", [(0, 0, 0), (1.5, 0, 0), (1.5, 1, 0), (0, 1, 0)], [(0, 1, 2, 3)])
    detail_ui.apply_panels(bpy.context, plate, {"panel_size": 2.0, "gap": 0.1, "depth": 0.05, "raise_chance": 0.0,
                                                "recess_chance": 0.0, "greeble_chance": 0.0})
    _, _, tops = evaluated(plate)
    top = np.array(tops[0]) if tops else np.zeros((1, 3))
    size = np.ptp(top, axis=0)
    check("gap_is_a_distance", len(tops) == 1 and abs(size[0] - 1.3) < 1e-3 and abs(size[1] - 0.8) < 1e-3,
          "top %.4f x %.4f (1.3 x 0.8 asked)" % (size[0], size[1]))


def ownership():
    fresh()
    path = str(OUT / "library.blend")
    bpy.ops.mesh.primitive_cube_add()
    bpy.context.active_object.name = "Crate"
    bpy.data.libraries.write(path, {bpy.context.active_object}, fake_user=True)
    fresh()
    with bpy.data.libraries.load(path, link=True) as (source, target):
        target.objects = ["Crate"]
    crate = target.objects[0]
    bpy.context.scene.collection.objects.link(crate)
    refused("linked_refused", lambda: detail_ui.apply_panels(bpy.context, crate, {}), "not_editable")

    fresh()
    for name, x in (("A", 0.0), ("B", 6.0)):
        empty = bpy.data.objects.new(name, None)
        bpy.context.scene.collection.objects.link(empty)
        empty.location = (x, 0.0, 2.0)
    elsewhere = bpy.data.scenes.new("Elsewhere")
    stray = bpy.data.objects.new("Stray", None)
    elsewhere.collection.objects.link(stray)
    refused("anchor_in_another_scene", lambda: detail_ui.apply_cables(bpy.context, ["A", "Stray"], [], {}),
            "not_in_scene")
    rigging = bpy.data.collections.new("Rigging")
    bpy.context.scene.collection.children.link(rigging)
    layer = bpy.context.view_layer.layer_collection.children["Rigging"]
    bpy.context.view_layer.active_layer_collection = layer
    receipt = detail_ui.apply_cables(bpy.context, ["A", "B"], [], {"count": 2})
    obj = bpy.data.objects[receipt["object"]]
    check("cables_in_the_active_collection", receipt["collection"] == "Rigging" and obj.name in rigging.objects
          and bpy.context.view_layer.objects.active == obj, receipt["collection"])
    all_passed("cables_rigging", receipt)
    layer.exclude = True
    receipt = detail_ui.apply_cables(bpy.context, ["A", "B"], [], {})
    check("excluded_collection_falls_back", receipt["collection"] == bpy.context.scene.collection.name,
          receipt["collection"])


def fixture():
    """The live eval's scene: built once (a second task finds it and adds nothing), and its baseline switch."""
    import eval_detail_tasks as tasks
    from angelo_agent import capabilities_host, feature_guide
    fresh()
    scene = bpy.context.scene
    tasks.make_scene(bpy, scene, {"kind": "detail_scene"})
    first = sorted(obj.name for obj in scene.objects)
    bpy.data.objects.remove(scene.objects[tasks.TANK])   # The agent removed one: only it comes back.
    steps, _ = tasks.make_scene(bpy, scene, {"kind": "detail_scene"})
    check("fixture_built_once", sorted(obj.name for obj in scene.objects) == first == sorted(tasks.FIXTURE_OBJECTS)
          and steps == ["fixture:detail_scene"], sorted(obj.name for obj in scene.objects))
    offered = {g.id for g in feature_guide.offered(capabilities_host._feature_facts()[0])}
    detail_ui.unregister()
    os.environ["ANGELO_DISABLE_DETAIL_KIT"] = "1"   # The baseline arm's launch: the kit never registers.
    try:
        detail_ui.register()
        steps, _ = tasks.make_scene(bpy, scene, {"kind": "detail_scene"})
    finally:
        del os.environ["ANGELO_DISABLE_DETAIL_KIT"]
    gone = {g.id for g in feature_guide.offered(capabilities_host._feature_facts()[0])}
    related = capabilities_host.agent_capabilities("ACTIONS", ["mesh_inset"]).get("see_also")
    check("baseline_has_no_kit", "detail_kit" in offered and "detail_kit" not in gone and not related
          and not hasattr(bpy.types, "ANGELO_OT_detail_panels") and "fixture:no_detail_kit" in steps,
          "%s -> %s, see_also %s" % (sorted(offered & {"detail_kit"}), sorted(gone & {"detail_kit"}), related))
    detail_ui.unregister()   # Twice is harmless (the add-on's own unregister at quit).
    detail_ui.register()
    related = capabilities_host.agent_capabilities("ACTIONS", ["mesh_inset"]).get("see_also") or []
    plain = capabilities_host.agent_capabilities("ACTIONS", ["mesh_bevel"])
    check("see_also_on_inset_only", [r["feature"] for r in related] == ["detail_kit"] and "see_also" not in plain,
          related)


def renamed():
    """A renamed modifier keeps its Selected faces through a later Selected call."""
    fresh()
    deck = grid("Deck", 6, 3.0)
    for poly in deck.data.polygons:
        poly.select = poly.index < 6
    first = detail_ui.apply_panels(bpy.context, deck, {"faces": "SELECTED", "seed": 1})
    deck.modifiers[first["modifier"]].name = "Top Panels"
    before = digest(deck)
    for poly in deck.data.polygons:
        poly.select = poly.index >= 30
    second = detail_ui.apply_panels(bpy.context, deck, {"faces": "SELECTED", "seed": 1})
    deck.modifiers[second["modifier"]].show_viewport = False
    check("renamed_modifier_keeps_its_faces", digest(deck) == before and first["attribute"] in deck.data.attributes,
          first["attribute"])
    deck.modifiers.remove(deck.modifiers["Top Panels"])   # Its maker gone: the next Selected call clears its faces.
    third = detail_ui.apply_panels(bpy.context, deck, {"faces": "SELECTED", "seed": 2})
    check("removed_modifiers_faces_cleared", first["attribute"] not in deck.data.attributes
          and third["attribute"] not in (first["attribute"], second["attribute"])
          and second["attribute"] in deck.data.attributes, [a.name for a in deck.data.attributes])


def readded():
    """#152 (BL:605): a modifier re-added under a removed one's name (or an untagged modifier on a linked duplicate)
    gets its persistent_uid; stale masks are still cleared by the next Selected call, while a mask a live modifier
    names (Faces switched away and back, or copied to a linked duplicate under a different uid) is kept, and a
    pre-tag record with an untagged group keeps its uid's mask (to be safe)."""
    fresh()
    deck = grid("Deck", 6, 3.0)
    masks = lambda: sorted(a.name for a in deck.data.attributes if a.name.startswith(detail_spec.FACE_ATTRIBUTE))
    rounds = []
    for seed in (1, 2, 3):
        for poly in deck.data.polygons:
            poly.select = poly.index < 6 + seed
        made = detail_ui.apply_panels(bpy.context, deck, {"faces": "SELECTED", "seed": seed})
        deck.modifiers.remove(deck.modifiers[made["modifier"]])
        again = detail_ui.apply_panels(bpy.context, deck, {"faces": "ALL", "seed": seed})   # Its name, its uid.
        latest = detail_ui.apply_panels(bpy.context, deck, {"faces": "SELECTED", "seed": seed})
        rounds.append((made["attribute"], masks()))
        for name in (again["modifier"], latest["modifier"]):
            deck.modifiers.remove(deck.modifiers[name])
    check("readded_modifier_leaves_no_stale_mask", all(len(now) == 1 and made not in now for made, now in rounds),
          rounds)

    # Linked duplicate with untagged Fasteners (All Faces) shares the default-name uid with Panels on the original.
    fresh()
    deck = grid("Deck", 6, 3.0)
    for obj in bpy.context.scene.objects:
        obj.select_set(False)
    deck.select_set(True)
    bpy.context.view_layer.objects.active = deck
    bpy.ops.object.duplicate(linked=True)   # Alt+D: shares deck.data, no modifiers on either yet.
    dup = bpy.context.active_object
    fasteners = detail_pieces_ui.apply_pieces(bpy.context, dup, {"kind": "FASTENERS", "faces": "ALL", "seed": 1})
    dup_uid = dup.modifiers[fasteners["modifier"]].persistent_uid
    linked_rounds = []
    uids_matched = True
    for seed in (1, 2, 3):
        for poly in deck.data.polygons:
            poly.select = poly.index < 6 + seed
        made = detail_ui.apply_panels(bpy.context, deck, {"faces": "SELECTED", "seed": seed})
        uids_matched = uids_matched and deck.modifiers[made["modifier"]].persistent_uid == dup_uid
        linked_rounds.append((made["attribute"], masks()))
        deck.modifiers.remove(deck.modifiers[made["modifier"]])
    check("linked_fasteners_leaves_no_stale_mask",
          uids_matched and all(now == [made] for made, now in linked_rounds),
          "dup_uid %s, rounds %s" % (dup_uid, linked_rounds))

    # String-input guard tested independently of the maker's uid and tag: copied modifier gets a different uid.
    fresh()
    deck = grid("Deck", 6, 3.0)
    for obj in bpy.context.scene.objects:
        obj.select_set(False)
    deck.select_set(True)
    bpy.context.view_layer.objects.active = deck
    bpy.ops.object.duplicate(linked=True)
    linked = bpy.context.active_object
    linked.location = (5.0, 0.0, 0.0)
    for poly in deck.data.polygons:
        poly.select = poly.index < 6
    first = detail_ui.apply_panels(bpy.context, deck, {"faces": "SELECTED", "seed": 1})
    orig_uid = deck.modifiers[first["modifier"]].persistent_uid
    for obj in bpy.context.scene.objects:
        obj.select_set(False)
    deck.select_set(True)
    linked.select_set(True)
    bpy.context.view_layer.objects.active = deck
    bpy.ops.object.modifier_copy_to_selected(modifier=first["modifier"])
    copied_mod = linked.modifiers[0]
    copy_uid = copied_mod.persistent_uid
    before_copy = digest(linked)
    before_panels = detail_system.panel_facts(linked, bpy.context.evaluated_depsgraph_get())["panels"]
    deck.modifiers.remove(deck.modifiers[first["modifier"]])
    for poly in deck.data.polygons:
        poly.select = poly.index >= 30
    later = detail_ui.apply_panels(bpy.context, deck, {"faces": "SELECTED", "seed": 2})
    after_copy = digest(linked)
    check("copied_selected_modifier_keeps_its_mask",
          copy_uid != orig_uid and before_panels > 0 and first["attribute"] in deck.data.attributes
          and after_copy == before_copy and later["attribute"] != first["attribute"],
          "uids %s -> %s, panels %d, masks %s" % (orig_uid, copy_uid, before_panels, masks()))
    linked.modifiers.remove(copied_mod)   # Once the copy is gone too, the next Selected Add clears its mask.
    after_gone = detail_ui.apply_panels(bpy.context, deck, {"faces": "SELECTED", "seed": 3})
    check("copied_selected_modifier_cleared_once_removed",
          first["attribute"] not in deck.data.attributes and later["attribute"] in deck.data.attributes
          and after_gone["attribute"] in deck.data.attributes, masks())

    fresh()
    deck = grid("Deck", 6, 3.0)
    for poly in deck.data.polygons:
        poly.select = poly.index < 6
    first = detail_ui.apply_panels(bpy.context, deck, {"faces": "SELECTED", "seed": 1})
    detail_system.set_inputs(deck, first["modifier"], {"Faces": detail_nodes.FACE_CHOICE["ALL"]})   # Away.
    second = detail_ui.apply_panels(bpy.context, deck, {"faces": "SELECTED", "seed": 2})
    detail_system.set_inputs(deck, first["modifier"], {"Faces": detail_nodes.FACE_CHOICE["SELECTED"]})   # Back.
    check("faces_switched_away_and_back_keep_the_mask", first["attribute"] in deck.data.attributes
          and second["attribute"] in deck.data.attributes, masks())
    group = deck.modifiers[second["modifier"]].node_group
    del group[detail_system.MASK]   # As made before the tag: no group tag and no tagged provenance.
    deck.data[detail_system.TAGGED] = json.dumps(
        [n for n in json.loads(deck.data[detail_system.TAGGED]) if n != second["attribute"]])
    detail_system.set_inputs(deck, second["modifier"], {"Attribute": ""})
    third = detail_ui.apply_panels(bpy.context, deck, {"faces": "SELECTED", "seed": 3})
    check("untagged_group_keeps_its_mask", second["attribute"] in deck.data.attributes
          and third["attribute"] in deck.data.attributes, masks())

    # Count bpy.data.objects traversals during mask cleanup (6 at 3818ba59b03, 1 at head).
    fresh()
    deck = grid("Deck", 6, 3.0)
    stale = []
    for seed in range(1, 6):
        for poly in deck.data.polygons:
            poly.select = poly.index == seed
        made = detail_ui.apply_panels(bpy.context, deck, {"faces": "SELECTED", "panel_size": 0.5,
                                                          "greeble_chance": 0.0, "seed": seed})
        stale.append(made["attribute"])
    deck.modifiers.clear()
    traversals = 0

    class CountedObjects:
        def __init__(self, real):
            self._real = real

        def __iter__(self):
            nonlocal traversals
            traversals += 1
            return iter(self._real)

        def values(self):
            nonlocal traversals
            traversals += 1
            return self._real.values()

        def items(self):
            nonlocal traversals
            traversals += 1
            return self._real.items()

        def keys(self):
            nonlocal traversals
            traversals += 1
            return self._real.keys()

        def __len__(self):
            return len(self._real)

        def __getitem__(self, key):
            return self._real[key]

        def __contains__(self, item):
            return item in self._real

        def __getattr__(self, name):
            return getattr(self._real, name)

    class ProxyData:
        def __init__(self, real, objects):
            self._real = real
            self.objects = objects

        def __getattr__(self, name):
            return getattr(self._real, name)

    class ProxyBpy:
        def __init__(self, real, data):
            self._real = real
            self.data = data

        def __getattr__(self, name):
            return getattr(self._real, name)

    real_bpy = detail_system.bpy
    detail_system.bpy = ProxyBpy(real_bpy, ProxyData(real_bpy.data, CountedObjects(real_bpy.data.objects)))
    try:
        fresh_one = detail_ui.apply_panels(bpy.context, deck, {"faces": "SELECTED", "panel_size": 0.5,
                                                               "greeble_chance": 0.0, "seed": 6})
    finally:
        detail_system.bpy = real_bpy
    check("cleanup_scans_mesh_users_once",
          traversals == 1 and len(set(stale)) == 5 and masks() == [fresh_one["attribute"]]
          and not (set(stale) & set(masks())),
          "traversals %d, stale %d, remaining %s" % (traversals, len(stale), masks()))


def instanced():
    """Instances from a modifier above are refused at Add; a live edit that brings them passes through."""
    fresh()
    plate = grid("Plate", 4, 4.0)
    receipt = detail_ui.apply_panels(bpy.context, plate, {"panel_size": 1.0, "greeble_chance": 0.0})
    tree = bpy.data.node_groups.new("Points To Cubes", "GeometryNodeTree")
    tree.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    tree.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    gin, gout = tree.nodes.new("NodeGroupInput"), tree.nodes.new("NodeGroupOutput")
    points = tree.nodes.new("GeometryNodeMeshToPoints")
    points.mode = "FACES"
    cube = tree.nodes.new("GeometryNodeMeshCube")
    on = tree.nodes.new("GeometryNodeInstanceOnPoints")
    join = tree.nodes.new("GeometryNodeJoinGeometry")
    tree.links.new(gin.outputs[0], points.inputs["Mesh"])
    tree.links.new(points.outputs[0], on.inputs["Points"])
    tree.links.new(cube.outputs["Mesh"], on.inputs["Instance"])
    tree.links.new(gin.outputs[0], join.inputs[0])
    tree.links.new(on.outputs[0], join.inputs[0])
    tree.links.new(join.outputs[0], gout.inputs[0])
    above = plate.modifiers.new("Scatter", "NODES")
    above.node_group = tree
    bpy.ops.object.modifier_move_to_index(modifier="Scatter", index=0)
    facts = detail_system.panel_facts(plate, bpy.context.evaluated_depsgraph_get())
    check("instanced_input_passes_through", facts["panels"] == 0 and receipt["panels"] > 0, facts["panels"])
    refused("instanced_input_refused", lambda: detail_ui.apply_panels(bpy.context, plate, {}), "has_instances")


def main():
    try:
        if not hasattr(bpy.types, "ANGELO_OT_detail_panels"):
            detail_ui.register()   # The add-on is not enabled in a factory-startup background run.
        for phase in (bound, live_edits, pipes, selections, shapes, ownership, renamed, readded, instanced,
                      fixture):   # fixture last: the kit is registered again at its end.
            REPORT["phase"] = phase.__name__
            try:
                phase()
            except Exception:
                check("phase_" + phase.__name__, False, traceback.format_exc())
        REPORT["phase"] = "complete"
        REPORT["failed_checks"] = [name for name, passed in REPORT["checks"].items() if not passed]
        REPORT["success"] = bool(REPORT["checks"]) and not REPORT["failed_checks"]
    except Exception:
        REPORT["error"] = traceback.format_exc()
    (OUT / "detail-limits.json").write_text(json.dumps(REPORT, indent=1, default=float), encoding="utf-8")
    print("ANGELO_DETAIL_LIMITS", "PASS" if REPORT["success"] else "FAIL", REPORT.get("failed_checks"))
    sys.exit(0 if REPORT["success"] else 1)


main()
