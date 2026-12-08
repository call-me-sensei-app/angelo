# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Detail Kit in the running app (doc/angelo/detail_kit.rst, "Validation").

Background. Panels: the quadtree's exact counts on planes whose areas are known (16 and 64 panels at variation 0),
the choice of faces (FACING in world space on a rotated, unevenly scaled object; SELECTED as a face attribute; an
ATTRIBUTE), the faces outside the choice kept, the mesh's geometry unchanged, detail within reach of its depth, the
same seed giving the same result and another seed another, a curved mesh with triangles (a UV sphere), refusals
(no faces chosen, too many panels). Cables: a level span's centreline against ``detail_spec.cable_points`` (the
catenary), its mid-span drop, ends at the anchors, spread bundles, a chain of three anchors continuous through the
middle one, draping over a box (never inside it), hugging a sphere (one radius from it), points made into empties.
Pipes: bridge height and couplings. The kit: six groups as modifier/field assets, a second call adding none. The
agent's checks (``detail_ops``) on every receipt. Timings per size. Writes detail.json under ANGELO_QA_DIR.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import hashlib
import json
import math
import tempfile
import time
import traceback
from pathlib import Path

import bpy
import numpy as np
from mathutils import Matrix

from angelo_agent import detail_kit, detail_ops, detail_spec, detail_system, detail_ui  # noqa: E402

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-detail"))
OUT.mkdir(parents=True, exist_ok=True)
REPORT = {"phase": "start", "success": False, "checks": {}, "details": {}, "facts": {}}


def write_report():
    (OUT / "detail.json").write_text(json.dumps(REPORT, indent=1, default=float), encoding="utf-8")


def check(name, passed, detail=""):
    REPORT["checks"][name] = bool(passed)
    REPORT["details"][name] = detail


def fresh():
    bpy.ops.wm.read_factory_settings(use_empty=True)


def evaluated_digest(obj):
    mesh = obj.evaluated_get(bpy.context.evaluated_depsgraph_get()).to_mesh()
    co = np.zeros(len(mesh.vertices) * 3)
    mesh.vertices.foreach_get("co", co)
    obj.evaluated_get(bpy.context.evaluated_depsgraph_get()).to_mesh_clear()
    return hashlib.sha256(np.round(co, 5).tobytes()).hexdigest()


def snapshot(obj):
    return {"digest": detail_system.mesh_digest(obj.data), "modifiers": [[m.name, m.type] for m in obj.modifiers]}


def run_checks(label, checks):
    failed = [c["name"] for c in checks if not c["passed"]]
    check(label + "_agent_checks", not failed, "; ".join(c["name"] + ": " + c["detail"] for c in checks))


def panels(obj, **params):
    before = snapshot(obj)
    receipt = detail_ui.apply_panels(bpy.context, obj, params)
    run_checks("panels_%s" % obj.name, detail_ops.panel_checks(params, {"target": before},
                                                              {"target": snapshot(obj), "detail": receipt}))
    check("panels_%s_receipt_checks" % obj.name, receipt["checks"] and all(c["passed"] for c in receipt["checks"]),
          str([c for c in receipt["checks"] if not c["passed"]]))
    return receipt


def plane(name, size):
    bpy.ops.mesh.primitive_plane_add(size=size)
    obj = bpy.context.active_object
    obj.name = name
    return obj


def panel_counts():
    for size, panel, expected in ((4.0, 1.0, 16), (4.0, 0.5, 64), (3.0, 3.0, 1)):
        fresh()
        obj = plane("Plate", size)
        receipt = panels(obj, panel_size=panel, variation=0.0, greeble_chance=0.0)
        check("quadtree_%g_%g" % (size, panel), receipt["panels"] == expected,
              "%d panels, expected %d" % (receipt["panels"], expected))
    fresh()
    obj = plane("Mixed", 8.0)
    receipt = panels(obj, panel_size=1.0, variation=1.0, seed=4)
    check("variation_mixes_sizes", 16 <= receipt["panels"] <= 1024 and receipt["panels"] != 64,
          "%d panels at variation 1 (64 is the even grid)" % receipt["panels"])


def choices():
    fresh()
    bpy.ops.mesh.primitive_cube_add(size=2.0)
    cube = bpy.context.active_object
    cube.name = "Box"
    cube.rotation_euler = (math.radians(90.0), 0.0, 0.0)   # Local +Y now faces world up.
    cube.scale = (1.0, 2.0, 0.5)
    bpy.context.view_layer.update()
    receipt = panels(cube, faces="FACING", direction=[0.0, 0.0, 1.0], angle=10.0, seed=1)
    check("facing_world_up", receipt["chosen_faces"] == 1 and receipt["roles"]["base"] == 5,
          "chosen %d, kept %d" % (receipt["chosen_faces"], receipt["roles"]["base"]))
    top = receipt["bounds"][1][2]   # World space, as the depth is.
    reach = detail_ops.DEPTH_REACH * receipt["depth"]
    check("facing_detail_on_top", 2.0 - 1e-4 <= top <= 2.0 + reach + 1e-4, "world top %.4f" % top)
    first = evaluated_digest(cube)
    detail_system.set_inputs(cube, receipt["modifier"], {"Seed": 1})
    check("same_seed_same_detail", evaluated_digest(cube) == first)
    detail_system.set_inputs(cube, receipt["modifier"], {"Seed": 2})
    check("other_seed_other_detail", evaluated_digest(cube) != first)

    fresh()
    bpy.ops.mesh.primitive_grid_add(x_subdivisions=6, y_subdivisions=6, size=3.0)
    grid = bpy.context.active_object
    grid.name = "Deck"
    picked = [i for i in range(len(grid.data.polygons)) if i % 3 == 0]
    for poly in grid.data.polygons:
        poly.select = poly.index in picked
    receipt = panels(grid, faces="SELECTED", seed=3)
    attribute = grid.data.attributes.get(receipt["attribute"])
    check("selected_attribute", attribute is not None and attribute.domain == "FACE"
          and receipt["attribute"].startswith(detail_spec.FACE_ATTRIBUTE + "_"), receipt["attribute"])
    check("selected_faces", receipt["chosen_faces"] == len(picked)
          and receipt["roles"]["base"] == len(grid.data.polygons) - len(picked), str(receipt["roles"]))

    fresh()
    grid = plane("Marked", 2.0)
    marks = grid.data.attributes.new("panel_here", "FLOAT", "FACE")
    marks.data[0].value = 1.0
    receipt = panels(grid, faces="ATTRIBUTE", attribute="panel_here")
    check("attribute_faces", receipt["chosen_faces"] == 1 and receipt["panels"] > 0)

    fresh()
    bpy.ops.mesh.primitive_uv_sphere_add(radius=1.0, segments=24, ring_count=12)
    sphere = bpy.context.active_object
    sphere.name = "Pod"
    receipt = panels(sphere, seed=5)
    check("sphere_panels", receipt["panels"] > 0 and receipt["greebles"] >= 0, "%d panels, %d greebles"
          % (receipt["panels"], receipt["greebles"]))

    fresh()
    up = plane("Floor", 2.0)
    try:
        detail_ui.apply_panels(bpy.context, up, {"faces": "FACING", "direction": [0.0, 0.0, -1.0], "angle": 5.0})
        check("refuses_no_faces", False, "no refusal")
    except detail_spec.DetailError as error:
        check("refuses_no_faces", error.code == "VALIDATION" and not up.modifiers
              and error.details.get("reason") == "no_faces", str(error))
    bpy.ops.mesh.primitive_grid_add(x_subdivisions=120, y_subdivisions=120, size=2.0)
    dense = bpy.context.active_object   # 14,161 faces, each split to the 4,096-panel cap at this size.
    try:
        detail_ui.apply_panels(bpy.context, dense, {"panel_size": 1e-5})
        check("refuses_too_many", False, "no refusal")
    except detail_spec.DetailError as error:
        check("refuses_too_many", error.code == "LIMIT_EXCEEDED" and not dense.modifiers
              and error.details.get("reason") == "too_many_panels", str(error))


def empty(name, location):
    obj = bpy.data.objects.new(name, None)
    bpy.context.scene.collection.objects.link(obj)
    obj.location = location
    return obj


def cables_checked(label, anchors=(), points=(), surface="", **params):
    receipt = detail_ui.apply_cables(bpy.context, list(anchors), list(points), params, surface, label)
    obj = bpy.data.objects[receipt["object"]]
    created = [{"name": obj.name, "type": obj.type, "modifiers": [m.type for m in obj.modifiers]}]
    run_checks("cables_" + label, detail_ops.cable_checks(params, {}, {"created": created, "detail": receipt}))
    return receipt, obj


def cables():
    fresh()
    empty("A", (0.0, 0.0, 3.0))
    empty("B", (10.0, 0.0, 3.0))
    receipt, obj = cables_checked("Line", ["A", "B"], sag=0.1, sag_variation=0.0, radius_variation=0.0, resolution=64)
    sides = detail_system.get_input(obj, detail_system.CABLES_MODIFIER, "Sides")
    line = detail_system.cable_facts(obj, bpy.context.evaluated_depsgraph_get(), sides)["lines"][0]
    spec = detail_spec.cable_points((0.0, 0.0, 3.0), (10.0, 0.0, 3.0), 0.1, len(line))
    deviation = float(np.linalg.norm(line - spec, axis=1).max())
    check("catenary_matches_spec", deviation < 0.01 * 10.0, "max deviation %.5f m" % deviation)
    check("mid_span_drop", abs(receipt["drops"][0] - 1.0) < 0.02, "drop %.4f m" % receipt["drops"][0])
    REPORT["facts"]["line"] = {"length": receipt["lengths"][0], "drop": receipt["drops"][0]}

    receipt, _ = cables_checked("Bundle", ["A", "B"], count=3, spread=0.3, seed=7)
    check("three_cables", receipt["runs"] == 3)
    ends = np.array(receipt["ends"])
    check("bundle_spread", float(np.ptp(ends[:, 0, 1:], axis=0).max()) > 0.01, "ends spread")

    empty("C", (10.0, 8.0, 5.0))
    receipt, obj = cables_checked("Chain", ["A", "B", "C"], count=2, spread=0.2, seed=3)
    check("chain_runs", receipt["runs"] == 4)
    ends = receipt["ends"]
    joined = min(np.linalg.norm(np.array(ends[0][1]) - np.array(ends[i][0])) for i in (2, 3))
    check("chain_continuous", joined < 1e-3, "gap %.5f at the middle anchor" % joined)

    fresh()
    empty("P1", (-4.0, 0.0, 2.0))
    empty("P2", (4.0, 0.0, 2.0))
    bpy.ops.mesh.primitive_cube_add(size=1.5, location=(0.0, 0.0, 0.75))
    bpy.context.active_object.name = "Crate"
    # Free, this cable's middle (0.8 m below z = 2) would cut through the crate's top half; draped, it rests on top.
    receipt, obj = cables_checked("Draped", ["P1", "P2"], surface="Crate", rest="DRAPE", sag=0.1, sag_variation=0.0)
    line = detail_system.cable_facts(obj, bpy.context.evaluated_depsgraph_get(), 8)["lines"][0]
    inside = (np.abs(line[:, 0]) < 0.74) & (np.abs(line[:, 1]) < 0.74) & (line[:, 2] < 1.5 - 1e-3)
    check("drape_not_inside", not inside.any(), "%d points inside the crate" % int(inside.sum()))
    check("drape_rests_on_top", bool(((np.abs(line[:, 0]) < 0.7) & (line[:, 2] > 1.49)).any()))

    fresh()
    bpy.ops.mesh.primitive_uv_sphere_add(radius=2.0, segments=48, ring_count=24)
    bpy.context.active_object.name = "Globe"
    receipt, obj = cables_checked("Hugging", points=[[-3.0, 0.0, 0.5], [3.0, 0.0, 0.5]], surface="Globe",
                                  rest="HUG", radius=0.02, radius_variation=0.0)
    line = detail_system.cable_facts(obj, bpy.context.evaluated_depsgraph_get(), 8)["lines"][0]
    gap = np.abs(np.linalg.norm(line, axis=1) - 2.02)
    check("hug_one_radius_out", float(gap.max()) < 0.03, "max %.4f from 2.02" % float(gap.max()))
    check("points_made_empties", receipt["made_anchors"] and all(bpy.data.objects[name].parent == obj
                                                                 for name in receipt["anchors"]))

    fresh()
    empty("V1", (0.0, 0.0, 0.0))
    empty("V2", (6.0, 2.0, 1.0))
    receipt, obj = cables_checked("Pipes", ["V1", "V2"], style="PIPE", route="BRIDGE", rise=1.5, count=2,
                                  spread=0.3, radius=0.08, coupling_spacing=0.8)
    mesh = obj.evaluated_get(bpy.context.evaluated_depsgraph_get()).to_mesh()
    co = np.zeros(len(mesh.vertices) * 3)
    mesh.vertices.foreach_get("co", co)
    with_couplings = len(mesh.polygons)
    obj.evaluated_get(bpy.context.evaluated_depsgraph_get()).to_mesh_clear()
    top = co.reshape(-1, 3)[:, 2].max()
    check("bridge_height", abs(top - (1.0 + 1.5 + 0.08 * 1.35)) < 0.05, "top %.4f" % top)
    check("pipes_runs", receipt["runs"] == 2)
    detail_system.set_inputs(obj, detail_system.CABLES_MODIFIER, {"Coupling Spacing": 0.0})
    plain = len(obj.evaluated_get(bpy.context.evaluated_depsgraph_get()).to_mesh().polygons)
    obj.evaluated_get(bpy.context.evaluated_depsgraph_get()).to_mesh_clear()
    check("couplings_add_faces", plain < with_couplings, "%d faces without, %d with" % (plain, with_couplings))
    try:
        detail_ui.apply_cables(bpy.context, ["V1", "V1"], [], {})
        check("refuses_zero_span", False)
    except detail_spec.DetailError as error:
        check("refuses_zero_span", error.code == "VALIDATION" and error.details.get("reason") == "same_place",
              str(error))


def kit():
    fresh()
    first = detail_kit.add_kit()
    groups = detail_kit.kit_groups()
    check("kit_six_groups", len(first["added"]) == len(detail_kit.KIT) and len(groups) == len(detail_kit.KIT),
          ", ".join(first["added"]))
    check("kit_assets", all(g.asset_data is not None and "Detail Kit" in [t.name for t in g.asset_data.tags]
                            for g in groups.values()))
    check("kit_modifiers", all(g.is_modifier == detail_kit.KIT[k][2] for k, g in groups.items()))
    second = detail_kit.add_kit()
    check("kit_once", not second["added"] and len(second["present"]) == len(detail_kit.KIT))
    plate = plane("KitPlate", 2.0)
    mod = plate.modifiers.new("Panels", "NODES")
    mod.node_group = groups["panels"]
    mesh = plate.evaluated_get(bpy.context.evaluated_depsgraph_get()).to_mesh()
    check("kit_panels_evaluate", len(mesh.polygons) > 1, "%d faces" % len(mesh.polygons))
    plate.evaluated_get(bpy.context.evaluated_depsgraph_get()).to_mesh_clear()


def templates():
    """Each call gets a new group of its own, copied from a session template that has no user and is never saved."""
    from angelo_agent import detail_templates
    fresh()
    first, second = plane("T1", 2.0), plane("T2", 2.0)
    start = time.perf_counter()
    detail_ui.apply_panels(bpy.context, first, {})
    cold = (time.perf_counter() - start) * 1e3
    start = time.perf_counter()
    detail_ui.apply_panels(bpy.context, second, {})
    warm = (time.perf_counter() - start) * 1e3
    a, b = first.modifiers[0].node_group, second.modifiers[0].node_group
    check("each_call_its_own_group", a != b and a.users == 1 and b.users == 1, "%s, %s" % (a.name, b.name))
    template = [g for g in bpy.data.node_groups if g.get(detail_templates.PROPERTY)]
    check("one_template_without_users", len(template) == 1 and template[0].users == 0
          and template[0].name.startswith("."), str([(g.name, g.users) for g in template]))
    from angelo_agent import blend_file
    check("template_internal_copies_not", template and template[0].get(blend_file.INTERNAL)
          and not a.get(blend_file.INTERNAL) and not b.get(blend_file.INTERNAL))
    check("warm_call_cheaper", warm < cold, "cold %.1f ms, warm %.1f ms" % (cold, warm))
    REPORT["facts"]["template_ms"] = {"cold": round(cold, 1), "warm": round(warm, 1)}
    path = str(OUT / "templates.blend")
    bpy.ops.wm.save_as_mainfile(filepath=path)
    bpy.ops.wm.open_mainfile(filepath=path)
    saved = [g.name for g in bpy.data.node_groups if g.get(detail_templates.PROPERTY)]
    check("template_never_saved", not saved and len(bpy.data.node_groups) == 2, str(saved))
    third = plane("T3", 2.0)
    detail_ui.apply_panels(bpy.context, third, {})   # The template is gone with the old file: built again.
    check("template_rebuilt_after_load", third.modifiers[0].node_group is not None)


def timings():
    """Build plus first evaluation, per size: what the agent's turn pays (no input_bound until measured on Mac 1 and
    the Windows VM, doc/angelo/wrapped_ops.rst)."""
    rows = {}
    for cuts in (10, 40, 100):
        fresh()
        bpy.ops.mesh.primitive_grid_add(x_subdivisions=cuts, y_subdivisions=cuts, size=10.0)
        obj = bpy.context.active_object
        samples = []
        for trial in range(5):
            while obj.modifiers:
                obj.modifiers.remove(obj.modifiers[0])
            start = time.perf_counter()
            detail_ui.apply_panels(bpy.context, obj, {"seed": trial})
            samples.append((time.perf_counter() - start) * 1e3)
        rows["panels_%d_faces" % (cuts * cuts)] = [round(s, 1) for s in samples]
    for count, resolution in ((1, 48), (16, 64), (64, 256)):
        fresh()
        empty("T1", (0.0, 0.0, 0.0))
        empty("T2", (20.0, 0.0, 0.0))
        samples = []
        for trial in range(5):
            start = time.perf_counter()
            detail_ui.apply_cables(bpy.context, ["T1", "T2"], [], {"count": count, "resolution": resolution,
                                                                  "seed": trial})
            samples.append((time.perf_counter() - start) * 1e3)
        rows["cables_%dx%d" % (count, resolution)] = [round(s, 1) for s in samples]
    REPORT["facts"]["timings_ms"] = rows


def main():
    try:
        if not hasattr(bpy.types, "ANGELO_OT_detail_panels"):
            detail_ui.register()   # The add-on is not enabled in a factory-startup background run.
        for phase in (panel_counts, choices, cables, kit, templates, timings):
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
    write_report()
    print("ANGELO_DETAIL", "PASS" if REPORT["success"] else "FAIL", REPORT.get("failed_checks"))
    sys.exit(0 if REPORT["success"] else 1)


main()
