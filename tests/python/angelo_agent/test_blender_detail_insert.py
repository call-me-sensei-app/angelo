# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Insert Detail in Blender (angelo.insert_detail, doc/angelo/bevel_edit.rst, "Inserting a detail").

Run by ``run_native_suites.py --include test_blender_detail_insert`` (BACKGROUND). On a cylinder's curved side and on
a flat slab, with details of different kinds (a closed box, a button open at its base, a ring with a hole):

* every detail vertex follows the surface (cast onto it, raised by its height along the surface's normal);
* the result is one closed solid (no more open edges than before) whose volume grew by about the detail's own;
* the surface around the seam keeps its true shading: near the detail, the result's shading normals on the surface
  match the smooth tank's radial normal and the slab's +Z within 2 degrees (the tank's 24 facets differ by 15);
* the detail object is gone (one Undo is the GUI suite's);
* refusals: no detail selected, a surface with shape keys, each with nothing changed;
* far from the detail, shading stays automatic: a corner on the tank's far side follows a later edit of its vertex
  (no custom normal frozen there);
* recorded, not asserted: milliseconds on a 2,000 and a 30,000 face surface.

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
from unittest.mock import patch

import bmesh
import bpy
from mathutils import Matrix, Vector

assert bpy.app.background and "--factory-startup" in sys.argv
ROOT = Path(__file__).resolve().parents[3]
OUT = Path(os.environ["ANGELO_QA_DIR"])
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(ANGELO_DISABLE_DEFAULT_CHAT="1", ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
                  ANGELO_STATE_DIR=str(OUT / "state"))
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
from angelo_agent import detail_insert, detail_insert_tool  # noqa: E402

report = {"checks": {}, "observed": {}, "binary": bpy.app.binary_path, "success": False}


def check(name, condition, **observed):
    report["checks"][name] = bool(condition)
    if observed:
        report["observed"][name] = observed


def fresh():
    for obj in list(bpy.data.objects):
        bpy.data.objects.remove(obj, do_unlink=True)
    for mesh in list(bpy.data.meshes):
        bpy.data.meshes.remove(mesh)


def from_bm(name, bm, matrix=Matrix()):
    mesh = bpy.data.meshes.new(name)
    bm.to_mesh(mesh)
    bm.free()
    obj = bpy.data.objects.new(name, mesh)
    obj.matrix_world = matrix
    bpy.context.scene.collection.objects.link(obj)
    return obj


def cylinder(segments=24, rings=12):
    """A smooth-shaded tank with flat caps (sharp rims): coarse enough that faceting shows without the blend."""
    bm = bmesh.new()
    bmesh.ops.create_cone(bm, cap_ends=True, segments=segments, radius1=1.0, radius2=1.0, depth=2.0)
    side = [e for e in bm.edges if abs(e.verts[0].co.z - e.verts[1].co.z) > 1.0]
    bmesh.ops.subdivide_edges(bm, edges=side, cuts=rings, use_grid_fill=True)
    for face in bm.faces:
        face.smooth = abs(face.normal.z) < 0.5
    obj = from_bm("Tank", bm)
    sharp = obj.data.attributes.new("sharp_edge", 'BOOLEAN', 'EDGE')
    for edge in obj.data.edges:
        a, b = (obj.data.vertices[i].co for i in edge.vertices)
        sharp.data[edge.index].value = abs(a.z) > 0.999 and abs(b.z) > 0.999
    return obj


def slab():
    bm = bmesh.new()
    bmesh.ops.create_grid(bm, x_segments=20, y_segments=20, size=1.5)
    bmesh.ops.solidify(bm, geom=bm.faces[:], thickness=0.3)
    bm.normal_update()   # recalc_face_normals reads each face's normal (asserted valid).
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    return from_bm("Slab", bm)


def box_detail(name, matrix):
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0, matrix=Matrix.Diagonal((0.4, 0.25, 0.12, 1.0)) @ Matrix.Translation((0, 0, 0.5)))
    return from_bm(name, bm, matrix)


def button_detail(name, matrix):
    """A round button open at its base (no bottom face), as kit parts often come."""
    bm = bmesh.new()
    bmesh.ops.create_cone(bm, cap_ends=True, segments=24, radius1=0.15, radius2=0.12, depth=0.08,
                          matrix=Matrix.Translation((0, 0, 0.04)))
    bottom = [f for f in bm.faces if f.normal.z < -0.9]
    bmesh.ops.delete(bm, geom=bottom, context='FACES_ONLY')
    return from_bm(name, bm, matrix)


def ring_detail(name, matrix):
    bm = bmesh.new()
    outer = bmesh.ops.create_circle(bm, cap_ends=False, segments=24, radius=0.2)["verts"]
    inner = bmesh.ops.create_circle(bm, cap_ends=False, segments=24, radius=0.1)["verts"]
    bmesh.ops.bridge_loops(bm, edges=[e for e in bm.edges])
    geom = bmesh.ops.extrude_face_region(bm, geom=bm.faces[:])["geom"]
    bmesh.ops.translate(bm, vec=(0, 0, 0.06), verts=[v for v in geom if isinstance(v, bmesh.types.BMVert)])
    bm.normal_update()   # recalc_face_normals reads each face's normal (asserted valid).
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    del outer, inner
    return from_bm(name, bm, matrix)


def on_side(angle, z):
    """A detail frame on the cylinder's side: Z out of the surface."""
    out = Vector((math.cos(angle), math.sin(angle), 0.0))
    return Matrix.Translation(out * 1.0 + Vector((0, 0, z))) @ out.to_track_quat('Z', 'Y').to_matrix().to_4x4()


def run(target, source, **properties):
    """``source`` is the detail object; ``detail=<name>`` in ``properties`` is the operator's own property."""
    bpy.context.view_layer.update()   # Synchronize newly linked objects before selecting their view-layer bases.
    for obj in bpy.context.scene.objects:   # The scene's own objects (a view layer's list may hold removed ones).
        if bpy.context.view_layer.objects.get(obj.name) == obj:
            obj.select_set(obj in (target, source))
    bpy.context.view_layer.objects.active = target
    with bpy.context.temp_override(active_object=target, object=target, selected_objects=[target, source]):
        result = bpy.ops.angelo.insert_detail('EXEC_DEFAULT', **properties)
    return result, dict(target.get("_angelo_insert_detail", {}))


def normal_error(target, expected, centre, radius):
    """Largest angle (degrees) between the result's shading normals and the surface's true normal (``expected``)
    on the corners of surface faces near the detail: within ``radius`` of its ``centre``, on the old surface."""
    depsgraph = bpy.context.evaluated_depsgraph_get()
    evaluated = target.evaluated_get(depsgraph).data
    normals = evaluated.corner_normals
    worst, counted = 0.0, 0
    for face in evaluated.polygons:
        for corner in face.loop_indices:
            co = target.matrix_world @ evaluated.vertices[evaluated.loops[corner].vertex_index].co
            truth = expected(co)
            if truth is None or (co - centre).length > radius:
                continue
            n = (target.matrix_world.to_3x3() @ normals[corner].vector).normalized()
            if n.dot(truth) < 0.5:
                continue   # A corner of the detail's own walls or top: not the surface.
            worst = max(worst, math.degrees(n.angle(truth)))
            counted += 1
    return worst, counted


def tank_normal(co):
    """The tank's side, smooth: radial. Its caps are not near any detail."""
    radial = Vector((co.x, co.y, 0.0))
    return radial.normalized() if abs(radial.length - 1.0) < 0.02 and abs(co.z) < 0.99 else None


def slab_normal(co):
    return Vector((0.0, 0.0, 1.0)) if abs(co.z) < 1e-3 else None   # The slab's top (solidify goes down).


def volume_above(detail):
    """The detail's own volume (closed over its base when open): what a union onto a surface should add."""
    bm = bmesh.new()
    bm.from_mesh(detail.data)
    boundary = [e for e in bm.edges if e.is_boundary]
    if boundary:
        bmesh.ops.holes_fill(bm, edges=boundary)
    volume = abs(bm.calc_volume())
    bm.free()
    return volume


def detail_cases():
    cases = [("tank_box", cylinder, box_detail, on_side(0.3, 0.2), tank_normal),
             ("tank_button", cylinder, button_detail, on_side(2.0, -0.4), tank_normal),
             ("slab_ring", slab, ring_detail, Matrix.Translation((0.2, -0.3, 0.15)), slab_normal)]
    for name, make_target, make_detail, frame, expected in cases:
        fresh()
        target = make_target()
        before = (len(target.data.polygons), [tuple(v.co) for v in target.data.vertices])
        detail = make_detail("Detail", frame)
        detail_vertices = len(detail.data.vertices)
        part_volume = volume_above(detail)
        result, facts = run(target, detail)
        check("%s_inserted" % name, result == {'FINISHED'} and facts.get("seam_on_surface"),
              expected="finished with a validated seam", status=sorted(result), facts=facts)
        check("%s_stays_closed" % name, facts.get("non_manifold_after", 1) <= facts.get("non_manifold_before", 0),
              facts=facts)
        grown = facts.get("volume_after", 0) - facts.get("volume_before", 0)
        check("%s_volume_grew_by_the_detail" % name, 0.6 * part_volume < grown < 1.4 * part_volume,
              grown=grown, detail=part_volume)
        check("%s_surface_vertex_count" % name, facts.get("detail_vertices") == detail_vertices,
              expected=detail_vertices, observed=facts.get("detail_vertices"))
        centre = frame.translation
        error, counted = normal_error(target, expected, centre, 0.25 + 0.5 * facts.get("blend", 0.0))
        check("%s_seam_keeps_old_shading" % name, counted > 0 and error < 2.0, degrees=error, corners=counted)
        check("%s_detail_object_removed" % name, "Detail" not in bpy.data.objects)
        del before


def refusals():
    fresh()
    target = cylinder()
    faces = len(target.data.polygons)
    try:
        result = run(target, target)[0]
    except RuntimeError as error:
        result = str(error)
    check("refuses_without_a_detail", "detail" in str(result) and len(target.data.polygons) == faces, result=str(result))
    target.shape_key_add(name="Basis")
    detail = box_detail("Detail", on_side(0.0, 0.0))
    try:
        result = run(target, detail)[0]
    except RuntimeError as error:
        result = str(error)
    check("refuses_shape_keys", "shape keys" in str(result) and len(target.data.polygons) == faces, result=str(result))


def _scene_signature():
    """Check the datablocks as well as the geometry. Temporary operands must all be gone."""
    objects = []
    for obj in bpy.data.objects:
        mesh = obj.data
        in_layer = bpy.context.view_layer.objects.get(obj.name) == obj
        bindings = (obj.parent.name if obj.parent else None, obj.parent_type, tuple(obj.parent_vertices),
                    tuple((mod.name, tuple(mod.vertex_indices), tuple(mod.center))
                          for mod in obj.modifiers if mod.type == 'HOOK'))
        if obj.type != 'MESH':
            objects.append((obj.session_uid, obj.name, tuple(obj.matrix_world.translation), bindings))
            continue
        objects.append((obj.session_uid, obj.name, mesh.session_uid, tuple(obj.matrix_world.translation),
                        obj.select_get() if in_layer else None, obj.hide_get() if in_layer else None,
                        obj.hide_viewport, obj.hide_render, bindings,
                        tuple(sorted(c.name for c in obj.users_collection)),
                        tuple((slot.link, slot.material.name if slot.material else None)
                              for slot in obj.material_slots),
                        tuple(material.name if material else None for material in mesh.materials),
                        tuple(tuple(v.co) for v in mesh.vertices),
                        tuple(tuple(e.vertices) for e in mesh.edges),
                        tuple((tuple(p.vertices), p.material_index) for p in mesh.polygons),
                        tuple(sorted((a.name, a.domain, a.data_type) for a in mesh.attributes)),
                        obj.get("_angelo_insert_detail").to_dict() if "_angelo_insert_detail" in obj else None))
    return (tuple(objects), tuple(m.session_uid for m in bpy.data.meshes), bpy.context.view_layer.objects.active.name)


def _assert_cancelled(name, target, source, reason, *, paint_target=True, **properties):
    """``source`` is the detail object (``detail`` is also the operator's own property, a name)."""
    bpy.context.view_layer.update()   # New objects get their bases first, so the selection below sticks.
    for obj in (target, source):
        if bpy.context.view_layer.objects.get(obj.name) == obj:
            obj.select_set(True)
        if paint_target or obj == source:
            obj.data.materials.append(bpy.data.materials.new(obj.name + " paint"))
    bpy.context.view_layer.objects.active = target
    target["_angelo_insert_detail"] = {"previous": 1}
    bpy.context.view_layer.update()
    before = _scene_signature()
    with patch.object(detail_insert_tool, "rpt_", wraps=detail_insert_tool.rpt_) as translate:
        status, _facts = run(target, source, **properties)
    observed = translate.call_args.args[0] if translate.called else None
    after = _scene_signature()
    changed = [repr(entry)[:300] for entry in after if entry not in before][:3] if after != before else []
    check(name, status == {'CANCELLED'} and observed == reason and after == before,
          expected_reason=reason, status=sorted(status), message=observed, changed=changed,
          missing=[repr(entry)[:300] for entry in before if entry not in after][:3])


def rejected_unions():
    for conform, factory in ((False, box_detail), (True, button_detail)):
        fresh()
        target = cylinder()
        # The detail lies outside the tank's footprint, so even the conformance rays miss.
        detail = factory("Disjoint detail", Matrix.Translation((3.0, 0.0, 0.5)))
        _assert_cancelled("disjoint_follow_%s_leaves_scene_intact" % conform, target, detail,
                          detail_insert.OFF_SURFACE if conform else detail_insert.DISJOINT,
                          conform=conform, keep_detail=conform)
    for name, evaluate in (
        ("unchanged_holder", lambda holder, _depsgraph: holder.data.copy()),
        ("solver_error", RuntimeError("test: solver failed")),
    ):
        fresh()
        target = cylinder()
        detail = box_detail("Placed detail", on_side(0.5, 0.0))
        with patch.object(detail_insert, "_evaluate_union", side_effect=evaluate):
            _assert_cancelled(name + "_leaves_scene_intact", target, detail, detail_insert.UNION_FAILED)


def material_and_large_face_blend():
    fresh()
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0, matrix=Matrix.Diagonal((12.0, 10.0, 1.0, 1.0)))
    target = from_bm("Wide plate", bm)
    detail = box_detail("Elevated detail", Matrix.Translation((3.5, 2.5, 2.0)))
    surface_mat = bpy.data.materials.new("Surface override")
    detail_mat = bpy.data.materials.new("Detail override")
    target.data.materials.append(detail_mat)
    target.material_slots[0].link = 'OBJECT'
    target.material_slots[0].material = surface_mat
    detail.data.materials.append(surface_mat)
    detail.material_slots[0].link = 'OBJECT'
    detail.material_slots[0].material = detail_mat
    retained = target.data.attributes.new("_angelo_detail_origin", 'INT', 'FACE')
    retained.data.foreach_set("value", [19] * len(target.data.polygons))
    status, facts = run(target, detail, blend=0.1, keep_detail=True)
    materials = [slot.material for slot in target.material_slots]
    upper = [face for face in target.data.polygons if face.center.z > 0.51]
    check("conformed_bounds_blend_a_large_surface",
          status == {'FINISHED'} and facts.get("blended_corners", 0) > 0 and bool(upper), facts=facts)
    check("evaluated_detail_material_reaches_its_faces",
          bool(upper) and all(materials[face.material_index] == detail_mat for face in upper) and
          materials[0] == surface_mat and detail.hide_get(), materials=[m.name for m in materials if m])
    check("detail_provenance_does_not_replace_matching_artist_attribute",
          "_angelo_detail_origin.1" not in target.data.attributes and
          any(value.value == 19 for value in target.data.attributes["_angelo_detail_origin"].data))


def far_shading_stays_automatic(mixed=False, free_detail=False):
    fresh()
    target = cylinder(48, 16)
    if mixed:
        mesh = target.data
        # Give one smooth fan an explicit tilt. The other fans, including the far side, start automatic.
        chosen = max((v for v in mesh.vertices if abs(v.co.z) < 0.9), key=lambda v: v.co.y)
        explicit = (chosen.normal + Vector((0.0, 0.0, 0.4))).normalized()
        normals = [tuple(explicit) if loop.vertex_index == chosen.index else (0.0, 0.0, 0.0)
                   for loop in mesh.loops]
        mesh.normals_split_custom_set(normals)
    detail = box_detail("Detail", on_side(0.5, 0.0))
    if free_detail:
        custom = detail.data.attributes.new("custom_normal", 'FLOAT_VECTOR', 'CORNER')
        for face in detail.data.polygons:
            requested = (face.normal + Vector((0.2, 0.0, 0.0))).normalized()
            for index in face.loop_indices:
                custom.data[index].vector = requested
    status, facts = run(target, detail)
    mesh = target.data
    # The side vertex furthest from the detail (not on a cap's sharp rim, where a corner takes the flat cap's own
    # normal, which one moved vertex barely tilts), and its corner on a smooth face of the side.
    far = max((v for v in mesh.vertices if abs(v.co.z) < 0.9),
              key=lambda v: (target.matrix_world @ v.co - on_side(0.5, 0.0).translation).length)
    corner = next(index for polygon in mesh.polygons if polygon.use_smooth for index in polygon.loop_indices
                  if mesh.loops[index].vertex_index == far.index)
    before = mesh.corner_normals[corner].vector.copy()
    # A later edit there: out and up (moved only along its own normal, the corner's normal would stay radial by
    # symmetry, frozen or not; only along the side, it would barely tilt).
    far.co += far.normal * 0.2 + Vector((0.0, 0.0, 0.06))
    mesh.update()
    after = mesh.corner_normals[corner].vector.copy()
    suffix = "_with_free_detail_normals" if free_detail else "_with_mixed_custom_normals" if mixed else ""
    check("far_shading_follows_later_edits" + suffix,
          status == {'FINISHED'} and before.angle(after, 0.0) > math.radians(1.0),
          expected="successful insert and over one degree of automatic normal change",
          status=sorted(status), facts=facts, degrees=math.degrees(before.angle(after, 0.0)))


def authored_detail_normals():
    for angle in (0.0, 0.63):
        fresh()
        target = slab()
        z = max(v.co.z for v in target.data.vertices)
        matrix = Matrix.Translation((0.13, -0.08, z)) @ Matrix.Rotation(angle, 4, 'Z')
        source = box_detail("Painted top", matrix)
        material = bpy.data.materials.new("Detail face")
        source.data.materials.append(material)
        custom = source.data.attributes.new("custom_normal", 'FLOAT_VECTOR', 'CORNER')
        requested = Vector((0.22, -0.11, 1.0)).normalized()
        expected = matrix.to_3x3() @ requested
        for face in source.data.polygons:
            if face.normal.z > 0.9:
                for index in face.loop_indices:
                    custom.data[index].vector = requested
        status, facts = run(target, source)
        mesh = target.data
        top = [index for face in mesh.polygons if face.normal.z > 0.9 and face.center.z > z + 0.05 and
               target.material_slots[face.material_index].material == material for index in face.loop_indices]
        errors = [math.degrees(mesh.corner_normals[index].vector.angle(expected, math.pi)) for index in top]
        check(f"explicit_detail_top_normals_survive_rotation_{angle}", status == {'FINISHED'} and
              bool(errors) and max(errors) < 0.1, expected_direction=tuple(expected), max_degrees=0.1,
              status=sorted(status), facts=facts, observed_degrees=errors)


def timings():
    for segments, rings in ((40, 24), (160, 90)):
        fresh()
        target = cylinder(segments, rings)
        detail = box_detail("Detail", on_side(0.5, 0.0))
        start = time.perf_counter()
        _result, facts = run(target, detail)
        report["observed"]["timing_%d_faces" % facts.get("faces_before", 0)] = {
            "operator_ms": round((time.perf_counter() - start) * 1000, 1),
            "insert_ms": round(facts.get("milliseconds", 0), 1)}


def linked_source_admission():
    fresh()
    target = slab()
    standalone = box_detail("Library source", Matrix.Translation((0.09, 0.04, -0.03)))
    name = standalone.name
    path = OUT / "insert-detail-library-source.blend"
    bpy.data.libraries.write(str(path), {standalone})
    bpy.data.objects.remove(standalone)
    with bpy.data.libraries.load(str(path), link=True) as (_available, loaded):
        loaded.objects = [name]
    source = loaded.objects[0]
    bpy.context.scene.collection.objects.link(source)
    bpy.context.view_layer.update()
    with patch.object(detail_insert_tool, "rpt_", wraps=detail_insert_tool.rpt_) as translate:
        denied, _ = run(target, source, detail=name, conform=False)
    message = translate.call_args.args[0] if translate.called else None
    kept, facts = run(target, source, detail=name, conform=False, keep_detail=True)
    check("library_detail_requires_keep_and_retains_membership", denied == {'CANCELLED'} and
          message == detail_insert.KEEP_REQUIRED and kept == {'FINISHED'} and source.library is not None and
          bpy.context.scene.objects.get(name) == source and source.hide_get(),
          expected=detail_insert.KEEP_REQUIRED, observed=message, denied=sorted(denied), kept=sorted(kept), facts=facts)


def finish(cases):
    try:
        bpy.utils.register_class(detail_insert_tool.ANGELO_OT_insert_detail)
        bpy.context.preferences.edit.use_global_undo = True
        for case in cases:
            case()
        report["success"] = all(report["checks"].values()) and bool(report["checks"])
    except Exception:
        report["error"] = traceback.format_exc()
        traceback.print_exc()
    finally:
        (OUT / "results.json").write_text(json.dumps(report, indent=2, default=str))
    print("DETAIL_INSERT failed checks:", json.dumps(sorted(name for name, passed in report["checks"].items()
                                                           if not passed)))


def normals_and_falloff():
    far_shading_stays_automatic()
    far_shading_stays_automatic(mixed=True)
    far_shading_stays_automatic(free_detail=True)
    authored_detail_normals()
    check("falloff_is_smooth", detail_insert.falloff(0.0, 1.0) == 1.0 and detail_insert.falloff(1.0, 1.0) == 0.0
          and abs(detail_insert.falloff(0.5, 1.0) - 0.5) < 1e-9)


if __name__ == "__main__":
    finish((detail_cases, refusals, rejected_unions, material_and_large_face_blend, normals_and_falloff,
            linked_source_admission, timings))
    assert report["success"], report.get("error") or sorted(n for n, passed in report["checks"].items() if not passed)
