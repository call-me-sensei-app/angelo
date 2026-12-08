# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Edit Bevels in Blender (mesh.bevel_edit, mesh.select_bevels, doc/angelo/bevel_edit.rst).

Run by ``run_native_suites.py --include test_blender_bevel_edit`` (BACKGROUND). Held-out shapes the GTest never saw
(``bmesh_bevel_edit_test.cc`` uses a box, an L prism and a cylinder), each beveled by Blender's own bevel:

* a hexagonal prism (120 degree side corners), a box with a raised boss (convex and concave rims), a wedge (an acute
  45 degree edge) and a 7-sided pyramid frustum (tilted supports): Remove gives the sharp shape back, vertex for
  vertex; Rebuild at another width and segment count equals Blender's bevel of the sharp shape;
* the agent's route in Object Mode (EXEC_DEFAULT, as the typed-operation pattern runs it): facts on the object, and
  ``bevel_edit_ops.bevel_edit_checks`` passing on them; a mesh with shape keys refused in Object Mode with nothing
  changed;
* Edit Mode: Select Bevels finds every strip; with one strip face selected, Remove changes only that bevel's group;
* surfaces with no bevel (an icosphere, a UV sphere, a torus, a subdivided monkey) yield none;
* ``bevel_edit_bg_cases``: mixed bevels, shape keys in Edit Mode, hidden geometry, hooks, two meshes in Edit Mode;
* recorded, not asserted: milliseconds for detection plus rebuild at about 1k, 10k and 100k faces.

No provider, account or network. Writes results.json under ANGELO_QA_DIR.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import math
import time
import traceback
from pathlib import Path

import bmesh
import bpy

assert bpy.app.background and "--factory-startup" in sys.argv
ROOT = Path(__file__).resolve().parents[3]
OUT = Path(os.environ["ANGELO_QA_DIR"])
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(ANGELO_DISABLE_DEFAULT_CHAT="1", ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
                  ANGELO_STATE_DIR=str(OUT / "state"))
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
from angelo_agent import bevel_edit_ops  # noqa: E402
import bevel_edit_bg_cases  # noqa: E402
import bevel_edit_mixed_scene as review  # noqa: E402
from bevel_edit_round4_cases import corner_only_never_guesses, shared_curves, soften_vertex_parents  # noqa: E402
from bevel_edit_hook_cases import hooks  # noqa: E402

report = {"checks": {}, "observed": {}, "binary": bpy.app.binary_path, "success": False}


def check(name, condition, **observed):
    report["checks"][name] = bool(condition)
    if observed:
        report["observed"][name] = observed


def fresh():
    if bpy.context.object and bpy.context.object.mode != "OBJECT":
        bpy.ops.object.mode_set(mode="OBJECT")
    for obj in list(bpy.data.objects):
        bpy.data.objects.remove(obj, do_unlink=True)
    for mesh in list(bpy.data.meshes):
        bpy.data.meshes.remove(mesh)


def prism(sides, radius_bottom, radius_top, height):
    bm = bmesh.new()
    bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=sides, radius1=radius_bottom,
                          radius2=radius_top, depth=height)
    return bm


def boss():
    """A 2 x 2 x 1 m box with a 1 x 1 x 0.4 m boss on top: convex rims, and the concave rim where the boss meets the
    top (whose ring of four faces has flat diagonals running into the boss's corners)."""
    bm = bmesh.new()
    outer_bottom = [bm.verts.new((x, y, 0.0)) for x, y in ((-1, -1), (1, -1), (1, 1), (-1, 1))]
    outer_top = [bm.verts.new((x, y, 1.0)) for x, y in ((-1, -1), (1, -1), (1, 1), (-1, 1))]
    inner = [bm.verts.new((x, y, 1.0)) for x, y in ((-.5, -.5), (.5, -.5), (.5, .5), (-.5, .5))]
    boss_top = [bm.verts.new((x, y, 1.4)) for x, y in ((-.5, -.5), (.5, -.5), (.5, .5), (-.5, .5))]
    bm.faces.new(list(reversed(outer_bottom)))
    bm.faces.new(boss_top)
    for i in range(4):
        j = (i + 1) % 4
        bm.faces.new((outer_bottom[i], outer_bottom[j], outer_top[j], outer_top[i]))
        bm.faces.new((outer_top[i], outer_top[j], inner[j], inner[i]))
        bm.faces.new((inner[i], inner[j], boss_top[j], boss_top[i]))
    bm.normal_update()   # recalc_face_normals reads each face's normal (asserted valid).
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    return bm


def subdivided_prism():
    """A hexagonal prism whose edges are each cut twice, so every bevel has cross-sections along it."""
    bm = prism(6, 1.0, 1.0, 1.5)
    bmesh.ops.subdivide_edges(bm, edges=list(bm.edges), cuts=2, use_grid_fill=True)
    return bm


def wedge():
    bm = bmesh.new()
    v = [bm.verts.new(co) for co in ((0, 0, 0), (2, 0, 0), (0, 0, 2), (0, 1.5, 0), (2, 1.5, 0), (0, 1.5, 2))]
    for face in ((0, 1, 2), (3, 5, 4), (0, 3, 4, 1), (0, 2, 5, 3), (1, 4, 5, 2)):
        bm.faces.new([v[i] for i in face])
    bm.normal_update()   # recalc_face_normals reads each face's normal (asserted valid).
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    return bm


def extruded(outline, height):
    """A prism from a counter-clockwise outline (seen from +Z)."""
    bm = bmesh.new()
    bottom = [bm.verts.new((x, y, 0.0)) for x, y in outline]
    top = [bm.verts.new((x, y, height)) for x, y in outline]
    bm.faces.new(list(reversed(bottom)))
    bm.faces.new(top)
    for i in range(len(outline)):
        j = (i + 1) % len(outline)
        bm.faces.new((bottom[i], bottom[j], top[j], top[i]))
    bm.normal_update()   # recalc_face_normals reads each face's normal (asserted valid).
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    return bm


def two_adjacent_edges():
    """A box with only two edges beveled, meeting at one corner whose third edge stays sharp."""
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=2.0)
    corner = max(bm.verts, key=lambda v: (v.co.x + v.co.y + v.co.z))
    picked = [e for e in corner.link_edges if abs(e.other_vert(corner).co.z - corner.co.z) < 1e-6]
    bmesh.ops.bevel(bm, geom=picked, offset=0.15, offset_type="OFFSET", segments=3, profile=0.5, affect="EDGES",
                    clamp_overlap=True)
    return bm


def two_adjacent_edges_sharp():
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=2.0)
    return bm


# Added after the shapes above had exposed and fixed bugs (2026-11-26), and never developed on: run once, reported
# as they came out (doc/angelo/bevel_edit.rst, "Validation").
FRESH = {
    "staircase": lambda: extruded([(0, 0), (3, 0), (3, 0.6), (2, 0.6), (2, 1.2), (1, 1.2), (1, 1.8), (0, 1.8)], 1.2),
    "pentagon_frustum": lambda: prism(5, 1.0, 0.6, 0.9),
    "plus_prism": lambda: extruded([(1, 0), (2, 0), (2, 1), (3, 1), (3, 2), (2, 2), (2, 3), (1, 3), (1, 2), (0, 2),
                                    (0, 1), (1, 1)], 0.8),
}


SHAPES = {
    "hex_prism": lambda: prism(6, 1.0, 1.0, 1.5),
    "boss": boss,
    "wedge": wedge,
    "frustum7": lambda: prism(7, 1.2, 0.7, 1.0),
}
# Held-out shapes whose 2-segment bevels the reproduction gate does not get back (observed on the gate's first run).
NOT_REPRODUCED = set()


def as_object(name, bm):
    mesh = bpy.data.meshes.new(name)
    bm.to_mesh(mesh)
    bm.free()
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    bpy.context.view_layer.objects.active = obj
    obj.select_set(True)
    return obj


def bevel_all(bm, offset, segments, profile=0.5):
    """Bevel every edge where the surface turns (a flat edge, such as an inset's diagonals, is no bevel's place)."""
    bm.normal_update()
    turning = [e for e in bm.edges if e.is_manifold and e.calc_face_angle(0.0) > 1e-3]
    bmesh.ops.bevel(bm, geom=turning, offset=offset, offset_type="OFFSET", segments=segments,
                    profile=profile, affect="EDGES", clamp_overlap=True)
    return bm


def positions(obj):
    return sorted(tuple(round(c, 4) for c in v.co) for v in obj.data.vertices)


def same(a, b, tolerance=2e-4):
    pa, pb = positions(a), positions(b)
    return len(pa) == len(pb) and all(max(abs(x - y) for x, y in zip(p, q)) <= tolerance for p, q in zip(pa, pb))


def counts(obj):
    return (len(obj.data.vertices), len(obj.data.edges), len(obj.data.polygons))


def run(obj, **properties):
    bpy.context.view_layer.objects.active = obj
    with bpy.context.temp_override(active_object=obj, object=obj, selected_objects=[obj]):
        bpy.ops.mesh.bevel_edit("EXEC_DEFAULT", **properties)
    return obj["_angelo_bevel_edit"].to_dict()


def held_out_shapes():
    for name, make in SHAPES.items():
        fresh()
        # Remove: back to the sharp shape, vertex for vertex.
        beveled = as_object(name, bevel_all(make(), 0.08, 3))
        sharp = as_object(name + "_sharp", make())
        facts = run(beveled, action="REMOVE")
        check("%s_remove_restores_sharp" % name, same(beveled, sharp) and counts(beveled) == counts(sharp),
              facts=facts, counts=[counts(beveled), counts(sharp)])
        check("%s_width_measured" % name, abs(facts["measured_width"] - 0.08) < 2e-3,
              width=facts["measured_width"])
        # Rebuild at another width and segment count: Blender's bevel of the sharp shape.
        fresh()
        beveled = as_object(name, bevel_all(make(), 0.08, 2))
        direct = as_object(name + "_direct", bevel_all(make(), 0.05, 4))
        before = counts(beveled), [tuple(v.co) for v in beveled.data.vertices]
        facts = run(beveled, action="REBUILD", width=0.05, segments=4, profile=0.5)
        if name in NOT_REPRODUCED:
            # Rebuilt with its own settings this bevel does not come back within the gate's tolerance (its 2-segment
            # corner reading), so every Rebuild of it refuses and leaves it exactly (bevel_edit.rst, ruled for 2.2.0).
            check("%s_rebuild_refuses_unreproduced" % name, facts.get("refused_not_reproduced", 0) > 0 and
                  (counts(beveled), [tuple(v.co) for v in beveled.data.vertices]) == before, facts=facts)
            continue
        check("%s_rebuild_matches_direct_bevel" % name, same(beveled, direct) and counts(beveled) == counts(direct),
              facts=facts, counts=[counts(beveled), counts(direct)])
        failed = [c["name"] for c in bevel_edit_ops.bevel_edit_checks(
            {"action": "REBUILD", "width": 0.05, "segments": 4, "profile": 0.5}, {"target": {}},
            {"target": {"bevel_edit": facts}}) if not c["passed"]]
        check("%s_agent_checks_pass" % name, not failed, failed=failed)


def fresh_shapes():
    for name, make in FRESH.items():
        fresh()
        beveled = as_object(name, bevel_all(make(), 0.07, 3))
        sharp = as_object(name + "_sharp", make())
        facts = run(beveled, action="REMOVE")
        check("fresh_%s_remove_restores_sharp" % name, same(beveled, sharp) and counts(beveled) == counts(sharp),
              facts=facts, counts=[counts(beveled), counts(sharp)])
        fresh()
        beveled = as_object(name, bevel_all(make(), 0.07, 3))
        direct = as_object(name + "_direct", bevel_all(make(), 0.04, 2, 0.7))
        facts = run(beveled, action="REBUILD", width=0.04, segments=2, profile=0.7)
        check("fresh_%s_rebuild_matches_direct_bevel" % name,
              same(beveled, direct) and counts(beveled) == counts(direct), facts=facts,
              counts=[counts(beveled), counts(direct)])
    fresh()
    beveled = as_object("TwoEdges", two_adjacent_edges())
    sharp = as_object("TwoEdges_sharp", two_adjacent_edges_sharp())
    facts = run(beveled, action="REMOVE")
    check("fresh_two_adjacent_edges_remove_restores_sharp",
          same(beveled, sharp) and counts(beveled) == counts(sharp), facts=facts,
          counts=[counts(beveled), counts(sharp)])


def profiles():
    """The profile is read exactly where a bevel has cross-sections along it (the subdivided prism's vertical edges,
    away from the corners); at corners alone it is approximate (the Bevel tool's corner fill moves the end
    profiles), and only recorded."""
    for profile in (0.35, 0.5, 0.75):
        fresh()
        obj = as_object("Prism", bevel_all(subdivided_prism(), 0.06, 4, profile))
        facts = run(obj, action="REMOVE")
        check("profile_%.2f_read_along_the_strip" % profile, abs(facts["measured_profile"] - profile) < 0.02,
              measured=facts["measured_profile"])
        fresh()
        obj = as_object("Plain", bevel_all(prism(6, 1.0, 1.0, 1.5), 0.06, 4, profile))
        report["observed"]["profile_%.2f_at_corners_only" % profile] = run(obj, action="REMOVE")["measured_profile"]


def refusals():
    fresh()
    obj = as_object("Keyed", bevel_all(prism(6, 1, 1, 1), 0.05, 2))
    obj.shape_key_add(name="Basis")
    before = counts(obj)
    try:
        bpy.ops.mesh.bevel_edit("EXEC_DEFAULT", action="REMOVE")
        result = "ran"
    except RuntimeError as error:
        result = str(error)
    check("shape_keys_refused_in_object_mode", "shape keys" in result and counts(obj) == before, result=result)


def two_boxes():
    """Two beveled boxes, apart, in one mesh: two bevel groups."""
    bm = bmesh.new()
    for x in (0.0, 3.0):
        part = bevel_all(prism(4, 1.0, 1.0, 1.0), 0.06, 2)
        bmesh.ops.translate(part, vec=(x, 0, 0), verts=part.verts)
        mesh = bpy.data.meshes.new("part")
        part.to_mesh(mesh)
        part.free()
        bm.from_mesh(mesh)
        bpy.data.meshes.remove(mesh)
    return bm


def edit_mode():
    fresh()
    obj = as_object("Boxes", two_boxes())
    one_beveled = len(obj.data.polygons) // 2
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_mode(type="FACE")   # In vertex mode a support face with every vertex selected joins in.
    bpy.ops.mesh.select_all(action="DESELECT")
    bpy.ops.mesh.select_bevels()
    bpy.ops.object.mode_set(mode="OBJECT")
    flat = [p for p in obj.data.polygons if not p.select]
    check("select_bevels_selects_strips_and_corners", len(flat) == 12, unselected=len(flat))
    # One bevel face of the first box selected: Remove changes only that box.
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_mode(type="FACE")
    bpy.ops.mesh.select_all(action="DESELECT")
    bpy.ops.object.mode_set(mode="OBJECT")
    for p in obj.data.polygons:
        p.select = False
    pick = next(p for p in obj.data.polygons if p.center.x < 1.5 and p.area < 0.05)
    pick.select = True
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.bevel_edit("EXEC_DEFAULT", action="REMOVE")
    bpy.ops.object.mode_set(mode="OBJECT")
    facts = obj["_angelo_bevel_edit"].to_dict()
    check("edit_mode_selection_limits_the_edit", len(obj.data.polygons) == 6 + one_beveled and facts["groups"] == 1,
          facts=facts, faces=len(obj.data.polygons), expected=6 + one_beveled)


def no_bevels():
    found = {}
    makers = {
        "icosphere": lambda bm: bmesh.ops.create_icosphere(bm, subdivisions=4, radius=1.0),
        "uv_sphere": lambda bm: bmesh.ops.create_uvsphere(bm, u_segments=48, v_segments=24, radius=1.0),
        "monkey": lambda bm: bmesh.ops.create_monkey(bm),
    }
    for name, make in makers.items():
        fresh()
        bm = bmesh.new()
        make(bm)
        obj = as_object(name, bm)
        if name == "monkey":
            obj.modifiers.new("Subdivision", "SUBSURF").levels = 2
            with bpy.context.temp_override(object=obj, active_object=obj):
                bpy.ops.object.modifier_apply(modifier="Subdivision")
        facts = run(obj, action="REMOVE")
        found[name] = facts["strips"]
    fresh()
    bpy.ops.mesh.primitive_torus_add()
    facts = run(bpy.context.object, action="REMOVE")
    found["torus"] = facts["strips"]
    check("no_bevels_on_curved_surfaces", not any(found.values()), found=found)


def timings():
    for copies in (2, 20, 200):   # Beveled boxes in one mesh: about 1k, 10k and 100k faces at 4 segments.
        fresh()
        bm = bmesh.new()
        for i in range(copies):
            part = bmesh.new()
            bmesh.ops.create_cube(part, size=1.0)
            bevel_all(part, 0.05, 4)
            bmesh.ops.translate(part, vec=(1.5 * (i % 20), 1.5 * (i // 20), 0), verts=part.verts)
            mesh = bpy.data.meshes.new("part")
            part.to_mesh(mesh)
            part.free()
            bm.from_mesh(mesh)
            bpy.data.meshes.remove(mesh)
        obj = as_object("Boxes", bm)
        faces = len(obj.data.polygons)
        start = time.perf_counter()
        facts = run(obj, action="REBUILD", segments=2)
        report["observed"]["timing_%d_faces" % faces] = {
            "faces": faces, "operator_ms": round((time.perf_counter() - start) * 1000, 2),
            "core_ms": round(facts["milliseconds"], 2), "strips": facts["strips"]}


def card_uv_selection():
    from angelo_agent.bevel_edit_live import Live
    from bevel_edit_mixed_scene import set_uv_selection, uv_selection

    fresh()
    obj = as_object("UV selection", bevel_all(SHAPES["boss"](), 0.08, 3))
    obj.data.uv_layers.new()
    bpy.ops.object.mode_set(mode='EDIT')
    before = set_uv_selection(obj)
    live = Live(obj)
    live.set(segments=1, profile=0.5)
    previewed = live.changed
    live.cancel()
    after = uv_selection(obj)
    check("card_cancel_preserves_synced_uv_selection", previewed and obj.mode == 'EDIT' and after == before,
          previewed=previewed, mode=obj.mode, before=repr(before)[:400], after=repr(after)[:400])


try:
    held_out_shapes()
    fresh_shapes()
    profiles()
    refusals()
    edit_mode()
    no_bevels()
    card_uv_selection()
    suite = sys.modules[__name__]
    for case in (*bevel_edit_bg_cases.CASES, review.incompatible_clean_strips, review.zero_width_and_vertex_parents,
                 review.card_revision, review.card_deleted_object, shared_curves, soften_vertex_parents, hooks,
                 corner_only_never_guesses):
        case(suite)
    timings()
    report["success"] = all(report["checks"].values()) and bool(report["checks"])
except Exception:
    report["error"] = traceback.format_exc()
    traceback.print_exc()
finally:
    (OUT / "results.json").write_text(json.dumps(report, indent=2, default=str))
failed = sorted(name for name, passed in report["checks"].items() if not passed)
print("BEVEL_EDIT failed checks:", json.dumps(failed))
assert report["success"], failed or report.get("error")
