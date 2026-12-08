# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Fasteners, grilles and cloth in the running app (doc/angelo/detail_kit.rst, "Fasteners, grilles and cloth").

Background, on held-out shapes (none is a shape the nodes were written on): a turned box scaled (2, 1, 0.5), a
20-sided cylinder, an L-shaped prism (concave n-gon caps), Suzanne (triangles and quads), a centimetre import
(scale 0.01), a mirrored box, a 40 m wall. Fasteners: heads counted as the estimate says, each head flush on the
surface (no vertex further out than its height, none sunk deeper than its seat), each head the asked kind (its
height), world metres on any scale, outward on a mirrored object, seeds. Grilles: cells as estimated, a closed box
staying closed (no open or non-manifold edge), openings exactly Depth deep, Through leaving them open, slots along
the longer side. Cloth: cells as estimated, a closed box staying closed, the puff within its height, every seam at
the face, Variation 0 giving every cell the same height, seeds. Every kind: FACING in world space on a turned
object, SELECTED, the faces outside the choice kept, the mesh unchanged, the agent's checks on every receipt,
refusals before anything changes, the node's own limit under a live edit, Apply Transform keeping the world shape
(the panels' frame keeping), the kit's assets. Timings: cold and warm calls and the evaluation at each limit (the
dense viewport's cost). Writes detail-pieces.json under ANGELO_QA_DIR.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import math
import tempfile
import time
import traceback
from pathlib import Path

import bmesh
import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree
from mathutils.kdtree import KDTree

from angelo_agent import detail_kit, detail_pieces_ops, detail_pieces_shapes, detail_pieces_spec as spec  # noqa: E402
from angelo_agent import detail_pieces_system, detail_pieces_ui, detail_spec, detail_system, detail_ui  # noqa: E402
from angelo_agent.scatter_nodes import _Tree as Tree  # noqa: E402

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-detail"))
OUT.mkdir(parents=True, exist_ok=True)
REPORT = {"phase": "start", "success": False, "checks": {}, "details": {}, "facts": {}}
HEIGHT = {"RIVET": 0.30, "SCREW": 0.17, "BOLT": 0.42}   # A head's top above its face, in head diameters.


def write_report():
    (OUT / "detail-pieces.json").write_text(json.dumps(REPORT, indent=1, default=float), encoding="utf-8")


def check(name, passed, detail=""):
    REPORT["checks"][name] = bool(passed)
    REPORT["details"][name] = str(detail)[:2000]


def fresh():
    bpy.ops.wm.read_factory_settings(use_empty=True)


def snapshot(obj):
    return {"digest": detail_system.mesh_digest(obj.data), "modifiers": [[m.name, m.type] for m in obj.modifiers]}


def whole_state(obj):
    """Everything an Add may touch: the mesh (geometry, attributes, properties), the object's own properties (the
    frame record and basis included), its modifiers and the node groups."""
    def plain(value):
        return value.to_list() if hasattr(value, "to_list") else value
    return (snapshot(obj), sorted(a.name for a in obj.data.attributes),
            {k: plain(v) for k, v in obj.data.items()}, {k: plain(v) for k, v in obj.items()},
            sorted(g.name for g in bpy.data.node_groups if not g.name.startswith(".")))


def pieces(label, obj, **params):
    """One call through the operator's own path; its receipt's checks and the declaration's must all pass."""
    before = snapshot(obj)
    receipt = detail_pieces_ui.apply_pieces(bpy.context, obj, params)
    again = detail_pieces_ops.piece_checks(params, {"target": before}, {"target": snapshot(obj), "detail": receipt})
    bad = [c for c in again + receipt["checks"] if not c["passed"]]
    check(label + "_agent_checks", not bad, bad)
    return receipt


def world_mesh(obj, evaluated=True):
    """(positions in world space, faces as vertex lists, the bmesh) of the evaluated or the source mesh."""
    source = obj.evaluated_get(bpy.context.evaluated_depsgraph_get()) if evaluated else obj
    mesh = source.to_mesh()
    bm = bmesh.new()
    bm.from_mesh(mesh)
    bm.transform(obj.matrix_world)
    if obj.matrix_world.determinant() < 0.0:   # A mirroring matrix turns the winding: outward stays outward.
        bmesh.ops.reverse_faces(bm, faces=bm.faces)
    bm.normal_update()   # transform() leaves the normals the local ones.
    source.to_mesh_clear()
    return bm


def attribute(obj, name):
    mesh = obj.evaluated_get(bpy.context.evaluated_depsgraph_get()).to_mesh()
    found = mesh.attributes.get(name)
    values = None
    if found is not None:
        values = np.zeros(len(found.data), dtype=np.float64)
        found.data.foreach_get("value", values)
        domain = found.domain
    obj.evaluated_get(bpy.context.evaluated_depsgraph_get()).to_mesh_clear()
    return (values, domain) if values is not None else (None, None)


def open_edges(obj):
    """Open or non-manifold edges of the evaluated mesh (a replaced region shares its border with the kept faces)."""
    bm = world_mesh(obj)
    count = sum(1 for e in bm.edges if not e.is_manifold)
    bm.free()
    return count


def cells(obj):
    """Each evaluated vertex's head or cell number (CELL_ATTRIBUTE of a face using it; 0 for none)."""
    mesh = obj.evaluated_get(bpy.context.evaluated_depsgraph_get()).to_mesh()
    found = mesh.attributes.get(spec.CELL_ATTRIBUTE)
    numbers = np.zeros(len(mesh.vertices), dtype=np.int64)
    if found is not None and found.domain == "FACE":
        face = np.zeros(len(found.data), dtype=np.int64)
        found.data.foreach_get("value", face)
        for polygon in mesh.polygons:
            for vertex in polygon.vertices:
                numbers[vertex] = max(numbers[vertex], face[polygon.index])
    obj.evaluated_get(bpy.context.evaluated_depsgraph_get()).to_mesh_clear()
    return numbers


def islands(obj):
    bm = world_mesh(obj)
    seen, count = set(), 0
    for face in bm.faces:
        if face.index in seen:
            continue
        count += 1
        stack = [face]
        seen.add(face.index)
        while stack:
            for edge in stack.pop().edges:
                for other in edge.link_faces:
                    if other.index not in seen:
                        seen.add(other.index)
                        stack.append(other)
    bm.free()
    return count


def signed_heights(obj, source_bm, selection=None):
    """Each evaluated vertex's signed distance from the source surface along its nearest point's normal."""
    tree = BVHTree.FromBMesh(source_bm)
    bm = world_mesh(obj)
    heights = []
    for index, vert in enumerate(bm.verts):
        if selection is not None and not selection[index]:
            continue
        hit, normal, _face, _distance = tree.find_nearest(vert.co)
        heights.append((vert.co - hit).dot(normal))
    bm.free()
    return np.array(heights)


def box(name, scale=(1.0, 1.0, 1.0), rotation=(0.0, 0.0, 0.0)):
    bpy.ops.mesh.primitive_cube_add(size=2.0)
    obj = bpy.context.active_object
    obj.name, obj.scale, obj.rotation_euler = name, scale, rotation
    bpy.context.view_layer.update()
    return obj


def ell(name, depth=0.6):
    """An L-shaped prism: two concave six-cornered caps and six side quads."""
    outline = [(0, 0), (2, 0), (2, 1), (1, 1), (1, 2), (0, 2)]
    verts = [(x, y, 0.0) for x, y in outline] + [(x, y, depth) for x, y in outline]
    faces = [tuple(reversed(range(6))), tuple(range(6, 12))]
    faces += [(i, (i + 1) % 6, 6 + (i + 1) % 6, 6 + i) for i in range(6)]
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(verts, [], faces)
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.collection.objects.link(obj)
    bpy.context.view_layer.objects.active = obj
    return obj


def _bm_islands(bm):
    seen, count = set(), 0
    bm.faces.ensure_lookup_table()
    for face in bm.faces:
        if face.index in seen:
            continue
        count += 1
        stack = [face]
        seen.add(face.index)
        while stack:
            for edge in stack.pop().edges:
                for other in edge.link_faces:
                    if other.index not in seen:
                        seen.add(other.index)
                        stack.append(other)
    return count


def _cyclic_bands(flags):
    if not flags or all(flags) or not any(flags):
        return 0
    return sum(1 for i, flag in enumerate(flags) if flag and not flags[i - 1])


def _check_screw_builder(builder, expect_cross):
    """Evaluate one screw head builder in unit space and verify it is one closed, contiguous, outward-facing shell
    with the intended slot or cross recess and no Mesh Boolean nodes."""
    mesh = bpy.data.meshes.new("ScrewProbeMesh")
    obj = bpy.data.objects.new("ScrewProbe", mesh)
    bpy.context.scene.collection.objects.link(obj)
    tree = bpy.data.node_groups.new("ScrewProbeTree", "GeometryNodeTree")
    tree.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    t = Tree(tree)
    tree.links.new(builder(t), t.node("NodeGroupOutput").inputs[0])
    booleans = [n.name for n in tree.nodes if n.bl_idname == "GeometryNodeMeshBoolean"]
    obj.modifiers.new("Screw", "NODES").node_group = tree
    bm = world_mesh(obj)
    bpy.data.objects.remove(obj)
    bpy.data.meshes.remove(mesh)
    bpy.data.node_groups.remove(tree)
    try:
        if not bm.verts or not bm.faces:
            return False, {"reason": "empty", "booleans": booleans}
        open_e = sum(1 for e in bm.edges if not e.is_manifold)
        non_contig = sum(1 for e in bm.edges if not e.is_contiguous)
        shells = _bm_islands(bm)
        volume = bm.calc_volume(signed=True)
        min_z = min(v.co.z for v in bm.verts)
        max_z = max(v.co.z for v in bm.verts)
        max_r = max(math.hypot(v.co.x, v.co.y) for v in bm.verts)
        bvh = BVHTree.FromBMesh(bm)

        def probe(x, y):
            loc, norm, _idx, _dist = bvh.ray_cast(Vector((x, y, 1.0)), Vector((0.0, 0.0, -1.0)))
            return (loc.z, norm.z) if loc is not None else (None, None)

        if expect_cross:
            recess_pts = [(0.0, 0.0), (0.20, 0.0), (-0.20, 0.0), (0.0, 0.20), (0.0, -0.20)]
            top_pts = [(0.40, 0.0), (-0.40, 0.0), (0.0, 0.40), (0.0, -0.40),
                       (0.20, 0.20), (-0.20, 0.20), (0.20, -0.20), (-0.20, -0.20)]
        else:
            recess_pts = [(0.0, 0.0), (0.0, 0.40), (0.0, -0.40)]
            top_pts = [(0.20, 0.0), (-0.20, 0.0),
                       (0.20, 0.20), (-0.20, 0.20), (0.20, -0.20), (-0.20, -0.20)]
        recess_hits = {pt: probe(*pt) for pt in recess_pts}
        top_hits = {pt: probe(*pt) for pt in top_pts}
        recess_ok = all(z is not None and abs(z - 0.10) <= 1e-3 and nz > 0.99 for z, nz in recess_hits.values())
        top_ok = all(z is not None and abs(z - 0.17) <= 1e-3 and nz > 0.99 for z, nz in top_hits.values())
        ok = (not booleans and open_e == 0 and non_contig == 0 and shells == 1
              and 0.195 < volume < 0.205 and abs(min_z + 0.10) < 1e-4 and abs(max_z - 0.17) < 1e-4
              and abs(max_r - 0.50) < 1e-4 and recess_ok and top_ok)
        info = {"booleans": booleans, "open": open_e, "non_contig": non_contig, "shells": shells,
                "volume": round(volume, 5), "z": (round(min_z, 5), round(max_z, 5)), "r": round(max_r, 5),
                "recess_ok": recess_ok, "top_ok": top_ok}
        return ok, info
    finally:
        bm.free()


def _verify_placed_screws(obj, size):
    """Split evaluated screw heads on the Z=0 plane by CELL_ATTRIBUTE, verify each head is one closed, contiguous,
    outward-facing shell with its intended recess, and return (slotted_count, cross_count, bad_heads)."""
    depsgraph = bpy.context.evaluated_depsgraph_get()
    source = obj.evaluated_get(depsgraph)
    mesh = source.to_mesh()
    try:
        found = mesh.attributes.get(spec.CELL_ATTRIBUTE)
        face_cells = np.zeros(len(mesh.polygons), dtype=np.int64)
        if found is not None and found.domain == "FACE":
            found.data.foreach_get("value", face_cells)
        coords = np.zeros(len(mesh.vertices) * 3, dtype=np.float64)
        mesh.vertices.foreach_get("co", coords)
        mat = np.array(obj.matrix_world)
        world_co = coords.reshape(-1, 3) @ mat[:3, :3].T + mat[:3, 3]
        by_cell = {}
        for poly in mesh.polygons:
            cid = int(face_cells[poly.index])
            if cid > 0:
                by_cell.setdefault(cid, []).append(tuple(poly.vertices))
    finally:
        source.to_mesh_clear()

    slotted, cross, bad = 0, 0, []
    scale3 = size ** 3
    for cid, polys in sorted(by_cell.items()):
        bm = bmesh.new()
        vmap = {}
        for verts in polys:
            bverts = []
            for vi in verts:
                bv = vmap.get(vi)
                if bv is None:
                    bv = bm.verts.new(world_co[vi])
                    vmap[vi] = bv
                bverts.append(bv)
            bm.faces.new(bverts)
        bm.normal_update()
        try:
            open_e = sum(1 for e in bm.edges if not e.is_manifold)
            non_contig = sum(1 for e in bm.edges if not e.is_contiguous)
            shells = _bm_islands(bm)
            volume = bm.calc_volume(signed=True)
            xs = [v.co.x for v in bm.verts]
            ys = [v.co.y for v in bm.verts]
            zs = [v.co.z for v in bm.verts]
            cx, cy = 0.5 * (min(xs) + max(xs)), 0.5 * (min(ys) + max(ys))
            bvh = BVHTree.FromBMesh(bm)
            cloc, cnorm, _, _ = bvh.ray_cast(Vector((cx, cy, 1.0)), Vector((0.0, 0.0, -1.0)))
            center_ok = cloc is not None and abs(cloc.z - 0.10 * size) <= 2e-3 * size and cnorm.z > 0.99
            shell_ok = (open_e == 0 and non_contig == 0 and shells == 1
                        and 0.195 * scale3 < volume < 0.205 * scale3
                        and abs(min(zs) + 0.10 * size) < 1e-3 * size
                        and abs(max(zs) - 0.17 * size) < 1e-3 * size and center_ok)

            def ring(radius):
                lows, bad_hits = [], 0
                for step in range(72):
                    ang = 2.0 * math.pi * step / 72.0
                    loc, norm, _, _ = bvh.ray_cast(
                        Vector((cx + radius * math.cos(ang), cy + radius * math.sin(ang), 1.0)),
                        Vector((0.0, 0.0, -1.0)))
                    if loc is None:
                        bad_hits += 1
                        continue
                    if norm.z < 0.9:
                        if norm.z < -0.5:
                            bad_hits += 1
                        continue   # Skip vertical recess wall graze.
                    if abs(loc.z - 0.10 * size) <= 2e-3 * size:
                        lows.append(True)
                    elif abs(loc.z - 0.17 * size) <= 2e-3 * size:
                        lows.append(False)
                    else:
                        bad_hits += 1
                return lows, bad_hits

            rim_lows, rim_bad = ring(0.40 * size)
            inner_lows, inner_bad = ring(0.20 * size)
            rings_ok = (rim_bad == 0 and inner_bad == 0 and len(rim_lows) >= 64 and len(inner_lows) >= 64)
            rim_bands, inner_bands = _cyclic_bands(rim_lows), _cyclic_bands(inner_lows)
            if shell_ok and rings_ok and rim_bands == 2 and inner_bands == 2 and any(rim_lows):
                slotted += 1
            elif shell_ok and rings_ok and rim_bands == 0 and not any(rim_lows) and inner_bands == 4:
                cross += 1
            else:
                bad.append((cid, open_e, non_contig, shells, round(volume / scale3, 5), center_ok,
                            rim_bands, inner_bands, rim_bad, inner_bad))
        finally:
            bm.free()
    return slotted, cross, bad


def fasteners():
    fresh()
    shapes = {"box": box("Box", (2.0, 1.0, 0.5), (0.3, 0.2, 0.7)),
              "cylinder": None, "ell": None, "suzanne": None}
    bpy.ops.mesh.primitive_cylinder_add(vertices=20, radius=0.8, depth=1.5, location=(5.0, 0.0, 0.0))
    shapes["cylinder"] = bpy.context.active_object
    shapes["ell"] = ell("Ell")
    shapes["ell"].location = (-5.0, 0.0, 0.0)
    bpy.ops.mesh.primitive_monkey_add(location=(0.0, 6.0, 0.0))
    shapes["suzanne"] = bpy.context.active_object
    bpy.context.view_layer.update()
    for label, obj in shapes.items():
        source = world_mesh(obj, evaluated=False)
        receipt = pieces("fasteners_" + label, obj, kind="FASTENERS", head="MIXED", seed=3)
        # Planar convex faces seat every head the estimate counts; elsewhere a head off its face is not made.
        exact = label in ("box", "cylinder")
        check("fasteners_%s_as_estimated" % label, 0 < receipt["pieces"] <= receipt["estimate"] and (
            not exact or receipt["pieces"] == receipt["estimate"]), (receipt["pieces"], receipt["estimate"]))
        role, domain = attribute(obj, detail_spec.ROLE_ATTRIBUTE)
        size = receipt["sizes"]["size"]
        piece = cells(obj)
        heights = signed_heights(obj, source, piece > 0)
        # Every head is seated: some vertex of it within its seat (0.1 of a head) of the surface.
        numbers = piece[piece > 0]
        away = np.abs(heights)
        loose = [int(n) for n in np.unique(numbers) if away[numbers == n].min() > 0.11 * size]
        check("fasteners_%s_seated" % label, not loose, "%d of %d heads off the surface" % (
            len(loose), len(np.unique(numbers))))
        if label != "suzanne":   # Planar faces: no higher than a bolt, no deeper than the seat. (Suzanne's faces
            # are not planar: a head follows its face's mean plane, and her eyes' nearest surface is another face.)
            check("fasteners_%s_flush" % label, 0.45 * size + 1e-6 >= heights.max() and heights.min() >= -0.15 * size,
                  "heads from %.4g to %.4g of a %.4g head above the surface" % (heights.min(), heights.max(), size))
        source.free()
    fresh()
    slotted_ok, slotted_info = _check_screw_builder(detail_pieces_shapes._slotted_screw, False)
    check("head_screw_slotted_profile", slotted_ok, slotted_info)
    cross_ok, cross_info = _check_screw_builder(detail_pieces_shapes._cross_screw, True)
    check("head_screw_cross_profile", cross_ok, cross_info)
    for head, share in HEIGHT.items():
        bpy.ops.mesh.primitive_plane_add(size=3.0)
        obj = bpy.context.active_object
        receipt = pieces("head_" + head, obj, kind="FASTENERS", head=head, size=0.2, spacing=0.5, margin=0.2)
        top = world_mesh(obj)
        z = max(v.co.z for v in top.verts)
        if head == "SCREW":   # Both slotted and cross heads are closed manifold meshes built without Mesh Boolean.
            booleans = [n.name for n in obj.modifiers[receipt["modifier"]].node_group.nodes
                        if n.bl_idname == "GeometryNodeMeshBoolean"]
            screw_open = sum(1 for e in top.edges if not e.is_manifold and any(abs(v.co.z) > 1e-6 for v in e.verts))
            check("head_screw_manifold_and_boolean_free", not booleans and screw_open == 0
                  and receipt["pieces"] == receipt["estimate"] > 0, (booleans, screw_open, receipt["pieces"]))
            slotted_n, cross_n, bad_screws = _verify_placed_screws(obj, 0.2)
            check("head_screw_placed_profiles",
                  not bad_screws and slotted_n > 0 and cross_n > 0 and slotted_n + cross_n == receipt["pieces"],
                  "slotted %d, cross %d, total %d, bad %s" % (slotted_n, cross_n, receipt["pieces"], bad_screws))
        top.free()
        check("head_%s_is_its_kind" % head, abs(z - share * 0.2) < 1e-4, "top %.5f, %s %.5f" % (z, head, share * 0.2))
        bpy.data.objects.remove(obj)
    # World metres on any object scale, and outward on a mirrored object.
    for label, scale in (("centimetres", (0.01, 0.01, 0.01)), ("mirrored", (-1.0, 1.0, 1.0))):
        fresh()
        obj = box(label.title(), scale)
        source = world_mesh(obj, evaluated=False)
        size = 0.004 if label == "centimetres" else 0.1
        receipt = pieces("fasteners_" + label, obj, kind="FASTENERS", head="BOLT", size=size,
                         spacing=size * 4, margin=size)
        piece = cells(obj)
        heights = signed_heights(obj, source, piece > 0)
        check("fasteners_%s_world_size_outward" % label, abs(heights.max() - 0.42 * size) < 1e-3 * size + 1e-7,
              "highest %.6g for a %.4g bolt (%.6g)" % (heights.max(), size, 0.42 * size))
        source.free()
    fresh()
    obj = box("Seeded")
    first = pieces("seed_a", obj, kind="FASTENERS", head="MIXED", seed=7)
    digest_a = evaluated_digest(obj)
    detail_system.set_inputs(obj, first["modifier"], {"Seed": 8})
    digest_b = evaluated_digest(obj)
    detail_system.set_inputs(obj, first["modifier"], {"Seed": 7})
    check("fasteners_seeded", evaluated_digest(obj) == digest_a != digest_b)


def evaluated_digest(obj):
    mesh = obj.evaluated_get(bpy.context.evaluated_depsgraph_get()).to_mesh()
    co = np.zeros(len(mesh.vertices) * 3)
    mesh.vertices.foreach_get("co", co)
    obj.evaluated_get(bpy.context.evaluated_depsgraph_get()).to_mesh_clear()
    return round(float(np.abs(co).sum()), 4), len(co)


def grilles():
    fresh()
    obj = box("Crate", (2.0, 1.0, 0.5), (0.3, 0.2, 0.7))
    source = world_mesh(obj, evaluated=False)
    receipt = pieces("grille_crate", obj, kind="GRILLE", cell_size=0.15, margin=0.1, depth=0.05)
    check("grille_as_estimated", receipt["pieces"] == receipt["estimate"] > 0, (receipt["pieces"], receipt["estimate"]))
    check("grille_box_stays_closed", open_edges(obj) == 0, open_edges(obj))
    heights = signed_heights(obj, source)
    check("grille_depth_exact", abs(heights.min() + 0.05) < 1e-4 and heights.max() < 1e-4,
          "from %.5g to %.5g" % (heights.min(), heights.max()))
    source.free()
    detail_system.set_inputs(obj, receipt["modifier"], {"Through": True})
    role, _ = attribute(obj, detail_spec.ROLE_ATTRIBUTE)
    openings = int((role == detail_spec.ROLES["opening"]).sum())
    check("grille_through_open", openings == 16 * receipt["pieces"],
          "%d opening faces for %d cells" % (openings, receipt["pieces"]))
    fresh()
    bpy.ops.mesh.primitive_plane_add(size=1.0)
    wall = bpy.context.active_object
    wall.scale = (40.0, 4.0, 1.0)   # A 40 m by 4 m wall: slots run along its 40 m.
    bpy.context.view_layer.update()
    receipt = pieces("grille_slots", wall, kind="GRILLE", grille_pattern="SLOT", cell_size=0.5, margin=0.25)
    along, across = spec.grid_counts(40.0, 4.0, dict(receipt["sizes"], kind="GRILLE"))
    check("grille_slots_along_longer_side", receipt["pieces"] == along * across and along < across * 10,
          (receipt["pieces"], along, across))
    fresh()
    obj = ell("Ell")
    receipt = pieces("grille_concave", obj, kind="GRILLE", cell_size=0.1)
    check("grille_ell_sides_only", receipt["pieces"] == receipt["estimate"] > 0 and receipt["kept_faces"] == 2,
          (receipt["pieces"], receipt["estimate"], receipt["kept_faces"]))   # Its six-cornered caps stay.
    check("grille_ell_stays_closed", open_edges(obj) == 0, open_edges(obj))


def cloth():
    fresh()
    obj = box("Cushion", (2.0, 1.0, 0.5), (0.3, 0.2, 0.7))
    source = world_mesh(obj, evaluated=False)
    receipt = pieces("cloth_cushion", obj, kind="CLOTH", cloth_pattern="SQUARES", cell_size=0.4, puff=0.08,
                     stitches=False, variation=0.0)
    check("cloth_as_estimated", receipt["pieces"] == receipt["estimate"] > 0, (receipt["pieces"], receipt["estimate"]))
    check("cloth_box_stays_closed", open_edges(obj) == 0, open_edges(obj))
    heights = signed_heights(obj, source)
    check("cloth_puff_within", heights.max() <= 0.08 + 1e-5 and heights.min() > -1e-4,
          "from %.5g to %.5g" % (heights.min(), heights.max()))
    piece = cells(obj)
    tops = [heights[piece == n].max() for n in np.unique(piece[piece > 0])]
    check("cloth_even_without_variation", max(tops) - min(tops) < 1e-4, (min(tops), max(tops)))
    source.free()
    for pattern in spec.CLOTH_PATTERNS:   # Every seam meets the face: the box stays closed with every pattern.
        detail_system.set_inputs(obj, receipt["modifier"], {"Pattern": pattern.title()})
        check("cloth_%s_closed" % pattern.lower(), open_edges(obj) == 0, open_edges(obj))
    detail_system.set_inputs(obj, receipt["modifier"], {"Variation": 0.5, "Seed": 1})
    a = evaluated_digest(obj)
    detail_system.set_inputs(obj, receipt["modifier"], {"Seed": 2})
    check("cloth_seeded", evaluated_digest(obj) != a)
    fresh()
    bpy.ops.mesh.primitive_cylinder_add(vertices=20, radius=0.8, depth=1.5)
    obj = bpy.context.active_object
    receipt = pieces("cloth_cylinder", obj, kind="CLOTH", cloth_pattern="CHANNELS", seed=4)
    check("cloth_cylinder_stitched", receipt["stitches"] > 0 and receipt["pieces"] > 0,
          (receipt["pieces"], receipt["stitches"]))


def choices():
    fresh()
    obj = box("Turned", (1.0, 1.0, 1.0), (math.pi / 2, 0.0, 0.0))   # Its local -Y face now faces world up.
    receipt = pieces("facing_world", obj, kind="FASTENERS", faces="FACING", direction=[0.0, 0.0, 1.0], angle=10.0,
                     size=0.1, spacing=0.4, margin=0.1)
    piece = cells(obj)
    bm = world_mesh(obj)
    lows = [v.co.z for v, p in zip(bm.verts, piece) if p > 0]
    bm.free()
    check("facing_world_up_only", receipt["chosen_faces"] == 1 and min(lows) > 0.98, (receipt["chosen_faces"],
                                                                                        min(lows)))
    fresh()
    obj = box("Picked")
    for index, polygon in enumerate(obj.data.polygons):
        polygon.select = index in (1, 4)
    receipt = pieces("selected", obj, kind="CLOTH", faces="SELECTED", cell_size=0.5)
    check("selected_two_faces", receipt["chosen_faces"] == 2 and receipt["kept_faces"] == 4,
          (receipt["chosen_faces"], receipt["kept_faces"]))


def refusals():
    fresh()
    bpy.ops.mesh.primitive_grid_add(x_subdivisions=100, y_subdivisions=100, size=2.0)   # 10,000 faces.
    obj = bpy.context.active_object
    cases = (({"kind": "GRILLE", "faces": "FACING", "direction": [0.0, 0.0, -1.0], "angle": 10.0}, "no_faces"),
             ({"kind": "FASTENERS", "layout": "CORNERS", "size": 0.002, "margin": 0.003}, "too_many_pieces"),
             ({"kind": "GRILLE", "cell_size": 0.002}, "too_many_pieces"),
             ({"kind": "CLOTH", "cell_size": 0.005}, "too_many_pieces"),
             ({"kind": "FASTENERS", "size": 0.2, "spacing": 0.1}, "spacing_too_close"),
             ({"kind": "CLOTH", "head": "BOLT"}, "invalid"),
             ({"kind": "FASTENERS", "size": 0.01, "margin": 5.0}, "no_room"))
    for number, (params, reason) in enumerate(cases):
        before = snapshot(obj)
        try:
            detail_pieces_ui.apply_pieces(bpy.context, obj, params)
            got = None
        except detail_spec.DetailError as error:
            got = error.details.get("reason")
        added = [g.name for g in bpy.data.node_groups if not g.name.startswith(".")]   # Templates are hidden.
        check("refused_%d_%s" % (number, reason), got == reason and snapshot(obj) == before and not added, (params, got, added))


def live_limits():
    fresh()
    bpy.ops.mesh.primitive_grid_add(x_subdivisions=30, y_subdivisions=30, size=2.0)   # 900 faces.
    obj = bpy.context.active_object
    for kind, params, values in (
            ("FASTENERS", {"layout": "CORNERS", "size": 0.005}, {"Layout": "In Rows", "Spacing": 1e-4, "Margin": 1e-4}),
            ("GRILLE", {"cell_size": 0.02, "margin": 0.005}, {"Cell Size": 1e-3}),
            ("CLOTH", {"cell_size": 0.03}, {"Cell Size": 1e-3})):
        receipt = pieces("live_" + kind.lower(), obj, kind=kind, **params)
        detail_system.set_inputs(obj, receipt["modifier"], values)
        facts = detail_pieces_system.piece_facts(obj, bpy.context.evaluated_depsgraph_get())
        check("live_%s_capped" % kind.lower(), facts["capped"] and facts["pieces"] == 0
              and facts["faces"] == len(obj.data.polygons), facts)
        obj.modifiers.remove(obj.modifiers[receipt["modifier"]])


def applied():
    """Apply Transform on a turned, unevenly scaled object keeps every kind's world shape (the frame kept)."""
    for kind, params in (("FASTENERS", {}), ("GRILLE", {"cell_size": 0.2}), ("CLOTH", {"cell_size": 0.4})):
        fresh()
        obj = box("Applied", (2.0, 1.0, 0.5), (0.3, 0.2, 0.7))
        pieces("apply_" + kind.lower(), obj, kind=kind, **params)
        bm = world_mesh(obj)
        before = np.array([v.co[:] for v in bm.verts])
        bm.free()
        bpy.ops.object.select_all(action="DESELECT")
        obj.select_set(True)
        bpy.context.view_layer.objects.active = obj
        bpy.ops.object.transform_apply(location=False, rotation=True, scale=True)
        bm = world_mesh(obj)
        after = np.array([v.co[:] for v in bm.verts])
        bm.free()
        tree = KDTree(len(before))   # Every vertex after has one before at its place (any order).
        for index, co in enumerate(before):
            tree.insert(co, index)
        tree.balance()
        worst = max(tree.find(co)[2] for co in after) if len(after) else 0.0
        check("apply_%s_keeps_world_shape" % kind.lower(), before.shape == after.shape and worst < 2e-4,
              (before.shape, after.shape, worst))


def kit():
    fresh()
    result = detail_kit.add_kit()
    groups = detail_kit.kit_groups()
    check("kit_has_the_pieces", {"fasteners", "grilles", "cloth"} <= set(groups) and
          len(result["added"]) == len(detail_kit.KIT), sorted(groups))
    for key in ("fasteners", "grilles", "cloth"):   # Each on a plane of its own, at the asset's unit axes.
        bpy.ops.mesh.primitive_plane_add(size=2.0)
        obj = bpy.context.active_object
        mod = obj.modifiers.new(key, "NODES")
        mod.node_group = groups[key]
        facts = detail_pieces_system.piece_facts(obj, bpy.context.evaluated_depsgraph_get())
        check("kit_%s_evaluates" % key, facts["pieces"] > 0 and not facts["capped"], facts)


def frustum(name, bottom, top, height, sides=4):
    """A closed tapered prism: its sides' cells cannot match its caps' along their shared edges."""
    bpy.ops.mesh.primitive_cone_add(vertices=sides, radius1=bottom, radius2=top, depth=height)
    obj = bpy.context.active_object
    obj.name = name
    return obj


def seams():
    """Closed meshes whose neighbouring faces get different cell counts stay closed and manifold; a concave quad and
    triangles stay as they were; a hole a millionth deep keeps its walls."""
    # Stitches are separate open ridges by design (the docs): the cloth itself is what must stay closed here.
    for kind, params in (("GRILLE", {"cell_size": 0.5, "margin": 0.1}), ("CLOTH", {"cell_size": 0.5,
                                                                                  "stitches": False}),
                         ("GRILLE", {"cell_size": 0.13, "grille_pattern": "SLOT"}),
                         ("CLOTH", {"cell_size": 0.21, "cloth_pattern": "DIAMONDS", "stitches": False})):
        for label, shape in (("frustum", lambda: frustum("Frustum", 2.83, 1.41, 1.5)),
                             ("tapered", lambda: frustum("Tapered", 1.3, 0.7, 2.0, sides=12))):
            fresh()
            obj = shape()
            receipt = pieces("seams_%s_%s" % (kind.lower(), label), obj, kind=kind, **params)
            bm = world_mesh(obj)
            loose = sum(1 for e in bm.edges if not e.link_faces)
            bm.free()
            closed = open_edges(obj)   # The 12-gon's caps stay as they were, welded to the sides' grids.
            check("seams_%s_%s_%s_closed" % (kind.lower(), params.get("grille_pattern", params.get(
                "cloth_pattern", "")).lower(), label), closed == 0 and loose == 0 and receipt["pieces"] > 0,
                  (closed, loose, receipt["pieces"]))
    fresh()
    mesh = bpy.data.meshes.new("Dart")
    mesh.from_pydata([(0, 0, 0), (2, 0, 0), (0.5, 0.5, 0), (0, 2, 0), (3, 0, 0), (3, 2, 0), (2, 2, 0)], [],
                     [(0, 1, 2, 3), (1, 4, 5, 6)])
    obj = bpy.data.objects.new("Dart", mesh)
    bpy.context.collection.objects.link(obj)
    bpy.context.view_layer.objects.active = obj
    receipt = pieces("dart", obj, kind="CLOTH", cell_size=0.3)
    check("a_concave_quad_stays_as_it_was", receipt["kept_faces"] == 1 and receipt["pieces"] == receipt["estimate"],
          (receipt["kept_faces"], receipt["pieces"], receipt["estimate"]))
    fresh()
    bpy.ops.mesh.primitive_plane_add(size=1.0)
    obj = bpy.context.active_object
    receipt = pieces("shallow", obj, kind="GRILLE", cell_size=0.1, depth=1e-6)
    check("a_shallow_hole_keeps_its_walls", receipt["roles"]["opening"] == 17 * receipt["pieces"],
          (receipt["roles"]["opening"], receipt["pieces"]))


def seated():
    """A face whose moved-in outline leaves it (two squares and a narrow bridge, one polygon): no head floats."""
    fresh()
    outline = [(0, 0), (2, 0), (2, 0.9), (4, 0.9), (4, 0), (6, 0), (6, 2), (4, 2), (4, 1.1), (2, 1.1), (2, 2), (0, 2)]
    mesh = bpy.data.meshes.new("Bridge")
    mesh.from_pydata([(x, y, 0.0) for x, y in outline], [], [tuple(range(len(outline)))])
    obj = bpy.data.objects.new("Bridge", mesh)
    bpy.context.collection.objects.link(obj)
    bpy.context.view_layer.objects.active = obj
    source = world_mesh(obj, evaluated=False)
    receipt = pieces("bridge", obj, kind="FASTENERS", margin=0.3, spacing=0.5, size=0.1)
    piece = cells(obj)
    heights = signed_heights(obj, source, piece > 0)
    inside = []
    bm = world_mesh(obj)
    for vert, number in zip(bm.verts, piece):
        if number > 0 and abs(vert.co.z) < 0.02:   # A head's seat: within the plate's polygon.
            x, y = vert.co.x, vert.co.y
            inside.append((0 <= x <= 2 or 4 <= x <= 6) and 0 <= y <= 2 or 2 <= x <= 4 and 0.9 <= y <= 1.1)
    bm.free()
    source.free()
    check("no_head_floats_off_its_face", receipt["pieces"] < receipt["estimate"] and all(inside) and
          heights.max() <= 0.45 * 0.1 + 1e-6, (receipt["pieces"], receipt["estimate"], all(inside)))


def implicit_value_set(group, node, socket):
    """Whether ``socket`` is unlinked, hides its value (an implicit field: Blender never reads its value) and still
    holds one other than a new node's: a constant the group meant but Blender drops."""
    if socket.is_linked or not socket.hide_value or not hasattr(socket, "default_value"):
        return False
    fresh_node = group.nodes.new(node.bl_idname)
    try:
        for name in ("data_type", "domain", "mode", "input_type"):   # The same variant of the node.
            if hasattr(node, name):
                setattr(fresh_node, name, getattr(node, name))
        stock = fresh_node.inputs.get(socket.identifier) or next(
            (s for s in fresh_node.inputs if s.identifier == socket.identifier), None)
        if stock is None:
            return False
        value, default = socket.default_value, stock.default_value
        try:
            return tuple(value) != tuple(default)
        except TypeError:
            return value != default
    finally:
        group.nodes.remove(fresh_node)


def contract():
    """Every input of every group is a single value; a call that makes nothing, or reads a piece number from above,
    keeps nothing and counts only its own work; Edit Mode comes back after a refusal."""
    from angelo_agent import detail_pieces_nodes
    fresh()
    singles, ignored = [], []
    for build in (detail_pieces_nodes.build_fasteners, detail_pieces_nodes.build_grilles,
                  detail_pieces_nodes.build_cloth):
        group = build()
        singles += [item.structure_type == "SINGLE" for item in group.interface.items_tree
                    if item.item_type == "SOCKET" and item.in_out == "INPUT" and item.socket_type != "NodeSocketGeometry"]
        ignored += [(group.name, node.bl_idname, socket.name) for node in group.nodes
                    for socket in node.inputs if implicit_value_set(group, node, socket)]
    check("inputs_are_single_values", singles and all(singles), singles.count(False))
    # A value set on an unlinked socket that Blender reads as an implicit field (Offset, Position, ID, Index...) is
    # ignored: it must be linked (the skirts' Offset was, standing them up off the tile, their winding then unknown).
    check("no_value_on_an_implicit_field", not ignored, ignored)
    fresh()
    bpy.ops.mesh.primitive_plane_add(size=1.0)
    obj = bpy.context.active_object
    # A person's attribute under the cell number's name, of another kind and domain: not read as ours.
    obj.data.attributes.new(spec.CELL_ATTRIBUTE, "FLOAT_VECTOR", "POINT").data.foreach_set("vector", [42.0] * 12)
    groups = len(bpy.data.node_groups)
    try:
        detail_pieces_ui.apply_pieces(bpy.context, obj, {"kind": "FASTENERS", "layout": "CORNERS", "margin": 0.6,
                                                         "size": 0.1})
        got = None
    except detail_spec.DetailError as error:
        got = error.details.get("reason")
    left = [g.name for g in bpy.data.node_groups if not g.name.startswith(".")]
    check("nothing_made_is_refused_and_kept_nowhere", got == "no_room" and not obj.modifiers and not left,
          (got, len(obj.modifiers), left, len(bpy.data.node_groups) - groups))
    first = pieces("stacked_grille", obj, kind="GRILLE", cell_size=0.2)
    second = pieces("stacked_fasteners", obj, kind="FASTENERS", size=0.02, spacing=0.1, margin=0.05)
    check("a_receipt_counts_its_own_work", second["pieces"] <= second["estimate"] and second["pieces"] > 0
          and second["made_faces"] == second["roles"]["fastener"] and first["pieces"] == first["estimate"],
          (first["pieces"], second["pieces"], second["estimate"], second["made_faces"]))
    # Held out: a person's attributes under the group's other names, on other domains (an edge named like the
    # receipt's scope, points named like the roles): the weld's restore never writes them over the group's own.
    fresh()
    bpy.ops.mesh.primitive_plane_add(size=1.0)
    obj = bpy.context.active_object
    obj.data.attributes.new(spec.MADE_ATTRIBUTE, "FLOAT", "EDGE").data.foreach_set("value", [5.0] * 4)
    obj.data.attributes.new(detail_spec.ROLE_ATTRIBUTE, "INT", "POINT").data.foreach_set("value", [7] * 4)
    named = pieces("named_like_ours", obj, kind="CLOTH", cell_size=0.25, stitches=False)
    check("own_names_never_restored_over", named["pieces"] == named["estimate"] > 0
          and named["roles"].get("cloth") == named["made_faces"] > 0,
          (named["pieces"], named["estimate"], named["roles"], named["made_faces"]))
    fresh()
    bpy.ops.mesh.primitive_cube_add(size=2.0)
    bpy.ops.object.mode_set(mode="EDIT")
    try:
        bpy.ops.angelo.detail_pieces(kind="CLOTH", head="BOLT")
    except RuntimeError:
        pass
    edit_kept = bpy.context.mode == "EDIT_MESH"
    try:
        bpy.ops.angelo.detail_pieces(kind="FASTENERS", margin=5.0)   # Refused after leaving Edit Mode: no room.
    except RuntimeError:
        pass
    check("a_refusal_leaves_edit_mode_as_it_was", edit_kept and bpy.context.mode == "EDIT_MESH" and
          not bpy.context.active_object.modifiers, bpy.context.mode)
    bpy.ops.object.mode_set(mode="OBJECT")


def reach():
    """On an open surface the agent's reach check passes what the kinds legitimately make."""
    fresh()
    bpy.ops.mesh.primitive_plane_add(size=1.0)
    obj = bpy.context.active_object
    pieces("rivets_at_the_edge", obj, kind="FASTENERS", head="RIVET", size=0.2, margin=0.001, spacing=0.3)
    fresh()
    bpy.ops.mesh.primitive_plane_add(size=1.0)
    obj = bpy.context.active_object
    receipt = pieces("one_big_cloth_cell", obj, kind="CLOTH", cell_size=100.0, puff=0.001)
    check("a_big_cells_stitches_stay_on_it", receipt["pieces"] == 1 and receipt["stitches"] > 0, receipt["stitches"])
    # A stitch whose ray first meets another sheet above its own (a tilted square, a small quad over its low edge)
    # is not made there: every stitch stays on its own patch, within the reach the agent checks.
    fresh()
    u, v, side = (math.sqrt(15.0) / 4.0, 0.0, -0.25), (0.0, 1.0, 0.0), 1.53
    square = [tuple(side * (a * u[k] + b * v[k]) for k in range(3)) for a, b in ((0, 0), (1, 0), (1, 1), (0, 1))]
    obj = plate("Overhang", [square, [(1.291, 0.0, 0.902), (1.541, 0.0, 0.902), (1.541, 0.3, 0.902),
                                      (1.291, 0.3, 0.902)]])
    receipt = pieces("stitches_own_patch", obj, kind="CLOTH", cell_size=1.0, puff=0.0001)
    check("stitches_stay_on_their_patch", receipt["stitches"] > 0, receipt["stitches"])


def plate(name, quads, loose=()):
    """A mesh of the given quads (corner lists) and loose vertices, linked and active."""
    verts, faces = [], []
    for quad in quads:
        faces.append(tuple(range(len(verts), len(verts) + 4)))
        verts.extend(quad)
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(verts + list(loose), [], faces)
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.collection.objects.link(obj)
    bpy.context.view_layer.objects.active = obj
    return obj


def evaluated_values(obj, name):
    mesh = obj.evaluated_get(bpy.context.evaluated_depsgraph_get()).to_mesh()
    found = mesh.attributes.get(name)
    out = None
    if found is not None:
        key = "vector" if found.data_type == "FLOAT_VECTOR" else "value"
        out = np.zeros(len(found.data) * (3 if key == "vector" else 1))
        found.data.foreach_get(key, out)
    shape = (len(mesh.vertices), sum(1 for e in mesh.edges), len(mesh.polygons))
    obj.evaluated_get(bpy.context.evaluated_depsgraph_get()).to_mesh_clear()
    return out, shape


def kept_exactly():
    """A grid keeps everything it does not replace exactly: loose vertices and edges, a person's point and face
    attributes (any name, the tiles' own included); it never joins surfaces that only lie close; non-uniform scale
    collapses nothing."""
    fresh()
    mesh = bpy.data.meshes.new("Two")
    mesh.from_pydata([(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0), (2, 0, 0), (2, 1, 0), (5, 5, 5), (6, 5, 5),
                      (7, 7, 7)], [(6, 7)], [(0, 1, 2, 3), (1, 4, 5, 2)])
    obj = bpy.data.objects.new("Two", mesh)
    bpy.context.collection.objects.link(obj)
    bpy.context.view_layer.objects.active = obj
    mesh.attributes.new("weight_id", "INT", "POINT").data.foreach_set("value", [1000 + i for i in range(9)])
    mesh.attributes.new("direction", "FLOAT_VECTOR", "FACE").data.foreach_set("vector", [0.25, 0.5, 0.75] * 2)
    rig = obj.vertex_groups.new(name="Rig")
    rig.add(list(range(9)), 0.3, "REPLACE")
    shared = next(e.index for e in mesh.edges if set(e.vertices) == {1, 2})   # Between the replaced and kept quads.
    for name, value in (("crease_edge", 0.7), ("bevel_weight_edge", 0.4)):
        mesh.attributes.new(name, "FLOAT", "EDGE").data[shared].value = value
    for polygon in mesh.polygons:
        polygon.select = polygon.index == 0
    receipt = pieces("kept_cloth", obj, kind="CLOTH", faces="SELECTED", cell_size=1.0, stitches=False)
    ids, (verts, edges, faces) = evaluated_values(obj, "weight_id")
    direction, _ = evaluated_values(obj, "direction")
    bm = world_mesh(obj)
    loose_verts = sum(1 for v in bm.verts if not v.link_edges)
    loose_edges = sum(1 for e in bm.edges if not e.link_faces)
    bm.free()
    kept_ids = sorted(int(v) for v in ids if v >= 1000)
    check("grid_keeps_loose_geometry", loose_verts == 1 and loose_edges == 1, (loose_verts, loose_edges))
    # Every mesh vertex keeps its own value once: the kept ones, the shared ones (1, 2) and the replaced quad's own
    # corners (0, 3, which the border fan reaches at their very places); the generated vertices carry none.
    check("grid_keeps_point_attributes_exactly", kept_ids == list(range(1000, 1009)) and
          all(v == 0 or 1000 <= v <= 1008 for v in ids), kept_ids)
    check("grid_keeps_face_attributes", direction is not None and any(
        tuple(direction[i:i + 3]) == (0.25, 0.5, 0.75) for i in range(0, len(direction), 3)), direction is not None)
    check("grid_counts_one_cell", receipt["pieces"] == 1 == receipt["estimate"], receipt["pieces"])
    # The weld joins the region to the mesh's own vertices and edges, and gives them their data back exactly.
    evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get()).to_mesh()
    at = {tuple(round(c, 6) for c in v.co): v.index for v in evaluated.vertices}
    one, two = at[(1.0, 0.0, 0.0)], at[(1.0, 1.0, 0.0)]
    weights = {i: g.weight for v in evaluated.vertices for i in (v.index,) for g in v.groups}
    edge = next((e.index for e in evaluated.edges if set(e.vertices) == {one, two}), None)
    crease = evaluated.attributes["crease_edge"].data[edge].value if edge is not None else None
    bevel = evaluated.attributes["bevel_weight_edge"].data[edge].value if edge is not None else None
    shared_faces = sum(1 for p in evaluated.polygons if one in p.vertices and two in p.vertices)
    obj.evaluated_get(bpy.context.evaluated_depsgraph_get()).to_mesh_clear()
    check("weld_keeps_vertex_groups_exactly", weights.get(one) == weights.get(two) == np.float32(0.3),
          (weights.get(one), weights.get(two)))
    check("weld_keeps_edge_data_exactly", crease == np.float32(0.7) and bevel == np.float32(0.4) and
          shared_faces == 2, (crease, bevel, shared_faces))
    # Two sheets 2e-7 m apart stay two; a sheet scaled 1e-6 in Z keeps every vertex the unscaled one has.
    fresh()
    obj = plate("Close", [[(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)],
                          [(0, 0, 2e-7), (1, 0, 2e-7), (1, 1, 2e-7), (0, 1, 2e-7)]])
    pieces("close_sheets", obj, kind="CLOTH", cell_size=0.25, stitches=False)
    check("close_sheets_stay_apart", islands(obj) == 2, islands(obj))
    shapes = []
    for scale in ((1.0, 1.0, 1.0), (1.0, 1.0, 1e-6)):
        fresh()
        obj = plate("Thin", [[(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)]])
        obj.scale = scale
        bpy.context.view_layer.update()
        pieces("thin_%g" % scale[2], obj, kind="CLOTH", cell_size=0.25, stitches=False)
        shapes.append(evaluated_values(obj, "position")[1])
    check("flat_scale_collapses_nothing", shapes[0] == shapes[1], shapes)


def workflow():
    """The detail is one mesh with what it kept: modifiers added after it (Subdivision Surface, Bevel, Weighted
    Normal, smooth by angle) see no seam: the result stays closed and every replaced border is bevelled. Every
    pattern is wound one way (each edge's two faces run it opposite ways) and faces out, borders and corners too."""
    for kind, key, patterns in (("GRILLE", "grille_pattern", spec.GRILLE_PATTERNS),
                                ("CLOTH", "cloth_pattern", spec.CLOTH_PATTERNS)):
        for pattern in patterns:
            for size in (1.0, 2.6):   # Square, and longer along X (the U end's skirts and fans).
                fresh()
                obj = plate("Wound", [[(0, 0, 0), (size, 0, 0), (size, 1, 0), (0, 1, 0)]])
                pieces("wound", obj, kind=kind, cell_size=0.25, **{key: pattern}, **(
                    {"stitches": False} if kind == "CLOTH" else {}))
                role = attribute(obj, detail_spec.ROLE_ATTRIBUTE)[0]
                bm = world_mesh(obj)
                crossed = sum(1 for e in bm.edges if len(e.link_faces) == 2 and not e.is_contiguous)
                down = sum(1 for f, r in zip(bm.faces, role) if r != detail_spec.ROLES["opening"] and f.normal.z < 0.0)
                bm.free()
                check("wound_%s_%s_%g" % (kind.lower(), pattern.lower(), size), crossed == 0 and down == 0,
                      (crossed, down))
    for kind, params in (("GRILLE", {"cell_size": 0.1}), ("CLOTH", {"cell_size": 0.25, "stitches": False})):
        fresh()
        obj = ell("Workflow")   # Six-cornered caps kept, the sides replaced: the borders are where they meet.
        pieces("workflow_" + kind.lower(), obj, kind=kind, **params)
        bevel = obj.modifiers.new("Bevel", "BEVEL")
        bevel.width, bevel.limit_method, bevel.segments = 0.02, "ANGLE", 2
        weighted = obj.modifiers.new("Weighted", "WEIGHTED_NORMAL")
        weighted.keep_sharp = True
        bm = world_mesh(obj)
        rim = [v for v in bm.verts if abs(v.co.z) < 1e-6 and abs(v.co.x) < 1e-6 and abs(v.co.y) < 1e-6]
        bm.free()
        check("workflow_%s_bevel_closed" % kind.lower(), open_edges(obj) == 0 and not rim, (open_edges(obj),
                                                                                          len(rim)))
        obj.modifiers.remove(weighted)
        obj.modifiers.remove(bevel)
        sub = obj.modifiers.new("Subdivision", "SUBSURF")
        sub.levels = 1
        check("workflow_%s_subdivision_closed" % kind.lower(), open_edges(obj) == 0, open_edges(obj))


def frames():
    """Faces chosen and placed by their own corners (a custom normal changes nothing); Vent Slots the same through
    an Apply Scale on a mirrored square; a non-finite size passes the mesh through; a hole far from the origin and a
    hundred-millionth deep keeps its walls."""
    fresh()
    obj = plate("Custom", [[(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)]])
    obj.data.normals_split_custom_set_from_vertices([(1.0, 0.0, 0.0)] * 4)
    source = world_mesh(obj, evaluated=False)
    receipt = pieces("custom_normals", obj, kind="GRILLE", faces="FACING", direction=[0.0, 0.0, 1.0], angle=10.0,
                     cell_size=0.2, depth=0.05)
    bm = world_mesh(obj)
    xs = [v.co.x for v in bm.verts]
    bm.free()
    heights = signed_heights(obj, source)
    source.free()
    check("custom_normals_change_nothing", receipt["chosen_faces"] == 1 and receipt["pieces"] > 0 and
          abs(heights.min() + 0.05) < 1e-4 and -1e-5 <= min(xs) and max(xs) <= 1 + 1e-5,
          (receipt["chosen_faces"], heights.min(), min(xs), max(xs)))
    # A square's two sides tie in length; on a wall (YZ, XZ) they also tie in X. Every orientation and mirror axis
    # (held out: an arbitrary tilt) gives the same slots before and after Apply Scale.
    bad = []
    for rotation in ((0.0, 0.0, 0.0), (0.0, math.pi / 2, 0.0), (math.pi / 2, 0.0, 0.0), (0.3, 0.7, 0.2)):
        for mirror in ((-1.0, 1.0, 1.0), (1.0, -1.0, 1.0)):
            worlds = []
            for applied_scale in (False, True):
                fresh()
                bpy.ops.mesh.primitive_plane_add(size=2.0, rotation=rotation)
                obj = bpy.context.active_object
                obj.scale = mirror
                bpy.context.view_layer.update()
                if applied_scale:
                    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
                pieces("mirrored_slots", obj, kind="GRILLE", grille_pattern="SLOT", cell_size=0.2, margin=0.1)
                bm = world_mesh(obj)
                worlds.append(np.array([v.co[:] for v in bm.verts]))
                bm.free()
            tree = KDTree(len(worlds[0]))   # Every vertex after has one before at its place (any order).
            for index, co in enumerate(worlds[0]):
                tree.insert(co, index)
            tree.balance()
            worst = max(tree.find(co)[2] for co in worlds[1]) if len(worlds[1]) else 1.0
            if not (worlds[0].shape == worlds[1].shape and worst < 1e-4):
                bad.append((rotation, mirror, worlds[0].shape, worlds[1].shape, worst))
    check("mirrored_slots_survive_apply_scale", not bad, bad)
    fresh()
    bpy.ops.mesh.primitive_plane_add(size=1.0)
    obj = bpy.context.active_object
    receipt = pieces("non_finite", obj, kind="GRILLE", cell_size=0.2)
    for value in (float("inf"), float("nan")):
        detail_system.set_inputs(obj, receipt["modifier"], {"Depth": value})
        facts = detail_pieces_system.piece_facts(obj, bpy.context.evaluated_depsgraph_get())
        check("non_finite_%s_passes_through" % value, facts["capped"] and facts["faces"] == 1, facts)
    fresh()
    bpy.ops.mesh.primitive_plane_add(size=1.0, location=(0.0, 0.0, 1.0))
    obj = bpy.context.active_object
    bpy.ops.object.transform_apply(location=True)   # The plane's own coordinates at z = 1.
    receipt = pieces("far_shallow", obj, kind="GRILLE", cell_size=0.2, depth=1e-8)
    bm = world_mesh(obj)
    role = attribute(obj, detail_spec.ROLE_ATTRIBUTE)[0]
    walls = [f.calc_area() for f, r in zip(bm.faces, role) if r == detail_spec.ROLES["opening"]]
    lowest = min((v.co.z for f, r in zip(bm.faces, role) if r == detail_spec.ROLES["opening"] for v in f.verts),
                 default=1.0)
    bm.free()
    check("far_shallow_hole_keeps_its_walls", walls and min(walls) > 0.0, (len(walls), min(walls) if walls else None))
    # Raised to the floor, and said so: the receipt's note and floor, and the holes exactly that deep (one size of
    # cell on this plane, so the deepest floor is every cell's).
    floor = receipt.get("depth_floor", 0.0)
    check("far_shallow_depth_raised_with_a_notice", len(receipt.get("notes", ())) == 2 and floor > 1e-8
          and abs((1.0 - lowest) - floor) <= 2.0 * float(np.spacing(np.float32(1.0))),   # float32 steps at z = 1.
          (receipt.get("notes"), floor, 1.0 - lowest))
    fresh()
    bpy.ops.mesh.primitive_plane_add(size=1.3)
    deep = pieces("deep_enough", bpy.context.active_object, kind="GRILLE", cell_size=0.2, depth=0.05)
    check("a_depth_over_the_floor_has_no_notice", deep.get("notes") == [spec.restore_note()]
          and "depth_floor" not in deep, deep.get("notes"))


def transactions():
    """An Add that fails after its first change takes everything back; New Seed reads its own modifier's facts."""
    from angelo_agent import detail_frame
    fresh()
    obj = box("Rollback")
    for polygon in obj.data.polygons:
        polygon.select = polygon.index == 0
    before = whole_state(obj)
    original = detail_frame.record

    def failing(target):
        raise RuntimeError("record failed")
    detail_frame.record = failing
    try:
        detail_pieces_ui.apply_pieces(bpy.context, obj, {"kind": "CLOTH", "faces": "SELECTED", "cell_size": 0.5})
        got = None
    except RuntimeError as error:
        got = str(error)
    finally:
        detail_frame.record = original
    after = whole_state(obj)
    check("a_failed_add_takes_everything_back", got == "record failed" and after == before, (got, before, after))
    # A failure while the receipt is persisted (the last step), on an object with a kept frame record already.
    pieces("kept_before", obj, kind="FASTENERS", size=0.05, spacing=0.3, margin=0.1)
    before = whole_state(obj)
    from angelo_agent import detail_ui as receipts
    keep = receipts._keep

    def failing_keep(*_args):
        raise RuntimeError("receipt failed")
    receipts._keep = failing_keep
    try:
        detail_pieces_ui.apply_pieces(bpy.context, obj, {"kind": "CLOTH", "faces": "SELECTED", "cell_size": 0.5})
        got = None
    except RuntimeError as error:
        got = str(error)
    finally:
        receipts._keep = keep
    after = whole_state(obj)
    check("a_failed_receipt_takes_everything_back", got == "receipt failed" and after == before, (got, before, after))
    # The Selected mask stripped above the new modifier (it makes nothing), on a fresh object and on one with a kept
    # frame record: the refusal leaves the record, its basis and every mask exactly as they were.
    for label, setup in (("fresh", None), ("recorded", "FASTENERS")):
        fresh()
        obj = box("Stripped")
        if setup:
            pieces("stripped_kept_" + label, obj, kind=setup, size=0.05, spacing=0.3, margin=0.1)
        strip = bpy.data.node_groups.new("Strip masks", "GeometryNodeTree")
        strip.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
        strip.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
        remove = strip.nodes.new("GeometryNodeRemoveAttribute")
        if hasattr(remove, "pattern_mode"):   # Older Blender: a property; 5.3: the Pattern Mode menu input.
            remove.pattern_mode = "WILDCARD"
        else:
            remove.inputs["Pattern Mode"].default_value = "Wildcard"
        remove.inputs["Name"].default_value = detail_spec.FACE_ATTRIBUTE + "_*"
        strip.links.new(strip.nodes.new("NodeGroupInput").outputs[0], remove.inputs["Geometry"])
        strip.links.new(remove.outputs["Geometry"], strip.nodes.new("NodeGroupOutput").inputs[0])
        obj.modifiers.new("Strip", "NODES").node_group = strip
        for polygon in obj.data.polygons:
            polygon.select = polygon.index == 0
        before = whole_state(obj)
        try:
            detail_pieces_ui.apply_pieces(bpy.context, obj, {"kind": "CLOTH", "faces": "SELECTED", "cell_size": 0.5})
            got = None
        except detail_spec.DetailError as error:
            got = error.details.get("reason")
        after = whole_state(obj)
        check("a_stripped_mask_keeps_nothing_" + label, got == "no_room" and after == before, (got, before, after))
    # A vertex with no finite position upstream: refused, nothing kept (no NaN ever reaches a receipt).
    fresh()
    obj = plate("NaN", [[(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)]], loose=[(5.0, 5.0, 5.0)])
    obj.data.vertices[-1].co = (float("nan"), 0.0, 0.0)
    before = whole_state(obj)
    try:
        detail_pieces_ui.apply_pieces(bpy.context, obj, {"kind": "CLOTH", "cell_size": 0.5})
        got = None
    except detail_spec.DetailError as error:
        got = error.details.get("reason")
    check("a_non_finite_vertex_is_refused", got == "not_finite" and whole_state(obj) == before, got)
    fresh()
    obj = box("Reseed")
    first = pieces("reseed_cloth", obj, kind="CLOTH", cell_size=0.5, variation=0.5, seed=1)
    pieces("reseed_fasteners_below", obj, kind="FASTENERS", size=0.05, spacing=0.3, margin=0.1)
    receipt = json.loads(json.dumps(first))
    detail_system.set_inputs(obj, first["modifier"], {"Seed": 2})
    receipt = detail_pieces_ui.refresh(bpy.context, obj, first["modifier"], receipt)
    check("new_seed_reads_its_own_modifier", receipt["pieces"] == first["pieces"] and receipt["made_faces"] ==
          first["made_faces"] and all(c["passed"] for c in receipt["checks"]) and obj.modifiers[-1].show_viewport,
          (receipt["pieces"], first["pieces"], receipt["made_faces"], first["made_faces"]))
    detail_system.set_inputs(obj, first["modifier"], {"Cell Size": 0.001})
    receipt = detail_pieces_ui.refresh(bpy.context, obj, first["modifier"], receipt)
    failed = sorted(c["name"] for c in receipt["checks"] if not c["passed"])
    check("new_seed_on_a_capped_modifier_says_so", receipt["capped"] and receipt["pieces"] == 0 and
          receipt["made_faces"] == 0 and "within_limit" in failed and "pieces_made" in failed, failed)


def refused(obj, params):
    """The refusal reason of one Add (None when it was kept) and whether everything stayed as it was."""
    before = whole_state(obj)
    try:
        detail_pieces_ui.apply_pieces(bpy.context, obj, params)
        return None, False
    except detail_spec.DetailError as error:
        return error.details.get("reason"), whole_state(obj) == before


def inputs_and_limits():
    """What reaches the modifier never steers it wrongly: text attributes and a mesh too dense for exact weld
    identities are refused; a person's attributes under the groups' working names or the roles' name change
    nothing; a parent group's out-of-range value or degenerate frame passes the mesh through; a face far from the
    origin is chosen as the preflight chose it; New Seed refuses a switched-off modifier and reads changed values;
    Selected masks of removed modifiers are kept (never pruned)."""
    from angelo_agent import detail_pieces_nodes, detail_pieces_system
    fresh()
    obj = plate("Text", [[(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)]])
    obj.data.attributes.new("label", "STRING", "FACE")
    got, same = refused(obj, {"kind": "CLOTH", "cell_size": 0.25})
    check("text_attributes_refused", got == "text_attributes" and same, (got, same))
    fresh()
    obj = plate("Dense", [[(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)]])
    limit = spec.MAX_GRID_ELEMENTS
    spec.MAX_GRID_ELEMENTS = 3   # The same rule at a size a test can build (the plate has 4 vertices and edges).
    try:
        got, same = refused(obj, {"kind": "GRILLE", "cell_size": 0.25})
        fasteners = pieces("dense_fasteners", obj, kind="FASTENERS", size=0.05, margin=0.1)
    finally:
        spec.MAX_GRID_ELEMENTS = limit
    check("too_many_elements_refused_for_grids_only", got == "too_many_elements" and same and fasteners["pieces"] > 0,
          (got, same, fasteners["pieces"]))
    # The grids' stated limit (attributes added after Add) is in every grille or cloth receipt, never a fastener's.
    check("restore_limit_stated_in_grid_receipts", "notes" not in fasteners, fasteners.get("notes"))
    # The groups' working names and the roles' name on a person's data: loose vertices flagged as weld vertices stay
    # apart, and point-domain roles never take the made faces' roles.
    fresh()
    obj = plate("Named", [[(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)], [(1, 0, 0), (2, 0, 0), (2, 1, 0), (1, 1, 0)]],
                loose=[(5.0, 5.0, 5.0), (6.0, 5.0, 5.0)])
    count = len(obj.data.vertices)
    obj.data.attributes.new("_angelo_weld", "BOOLEAN", "POINT").data.foreach_set("value", [True] * count)
    obj.data.attributes.new(detail_spec.ROLE_ATTRIBUTE, "INT", "POINT").data.foreach_set("value", [3] * count)
    for polygon in obj.data.polygons:
        polygon.select = polygon.index == 0
    receipt = pieces("named_cloth", obj, kind="CLOTH", faces="SELECTED", cell_size=0.5)
    bm = world_mesh(obj)
    loose = sum(1 for v in bm.verts if not v.link_edges)
    bm.free()
    check("restore_limit_stated_in_cloth_receipt", receipt.get("notes") == [spec.restore_note()], receipt.get("notes"))
    check("working_names_on_a_mesh_change_nothing", loose == 2 and receipt["roles"].get("cloth", 0) > 0
          and receipt["roles"].get("stitch", 0) > 0, (loose, receipt["roles"]))
    # A parent group feeding a value out of its socket's range, or a subnormal axis: the mesh passes through.
    for label, link in (("control", ("Opening", 0.6)), ("opening", ("Opening", 1.2)),
                        ("axis", ("Axis Z", (0.0, 0.0, 1e-40))), ("angle", ("Angle", -math.pi))):
        fresh()
        obj = plate("Parent", [[(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)]])
        inner = detail_pieces_nodes.build_grilles()
        parent = bpy.data.node_groups.new("Parent", "GeometryNodeTree")
        parent.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
        parent.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
        node = parent.nodes.new("GeometryNodeGroup")
        node.node_tree = inner
        parent.links.new(parent.nodes.new("NodeGroupInput").outputs[0], node.inputs["Geometry"])
        parent.links.new(node.outputs["Geometry"], parent.nodes.new("NodeGroupOutput").inputs[0])
        node.inputs["Cell Size"].default_value = 0.5
        name, value = link
        if isinstance(value, tuple):
            source = parent.nodes.new("ShaderNodeCombineXYZ")
            for axis, part in zip("XYZ", value):
                source.inputs[axis].default_value = part
            parent.links.new(source.outputs[0], node.inputs[name])
        else:
            source = parent.nodes.new("ShaderNodeValue")
            source.outputs[0].default_value = value
            parent.links.new(source.outputs[0], node.inputs[name])
        obj.modifiers.new("Parent", "NODES").node_group = parent
        facts = detail_pieces_system.piece_facts(obj, bpy.context.evaluated_depsgraph_get())
        if label == "control":   # The same parent with an in-range value makes cells: the checks below can fail.
            check("parent_control_makes_cells", not facts["capped"] and facts["pieces"] > 0, facts)
        else:
            check("parent_%s_passes_through" % label, facts["capped"] and facts["faces"] == 1, facts)
    # A sliver far from the origin, facing +Z by its corners: chosen in the node as in the preflight.
    fresh()
    p0, u, v = np.array([8192.0, 0.0, 0.0]), np.array([0.125, 1.0, 0.0]), np.array([0.125, 1.0 + 2.0 ** -10, 0.0])
    obj = plate("Far", [[tuple(p0), tuple(p0 + u), tuple(p0 + u + v), tuple(p0 + v)]])
    evaluated = []   # Whether the node ran: only when the preflight estimated cells.
    facts_of = detail_pieces_system.piece_facts

    def watched(*args, **kwargs):
        evaluated.append(True)
        return facts_of(*args, **kwargs)
    detail_pieces_system.piece_facts = watched
    try:
        before = whole_state(obj)
        try:
            far = detail_pieces_ui.apply_pieces(bpy.context, obj, {"kind": "CLOTH", "faces": "FACING", "cell_size": 0.5,
                                                                   "direction": [0.0, 0.0, 1.0], "angle": 10.0})
            got = None
        except detail_spec.DetailError as error:
            far, got = None, error.details.get("reason")
    finally:
        detail_pieces_system.piece_facts = facts_of
    agree = (far is not None and far["pieces"] == far["estimate"] > 0) or (
        got == "no_room" and not evaluated and whole_state(obj) == before)
    check("far_facing_agrees_with_preflight", agree, (got, bool(evaluated), far and (far["pieces"], far["estimate"])))
    # New Seed: a switched-off modifier is refused; changed values are read with the facts.
    fresh()
    obj = box("Seed")
    first = pieces("seed_cloth", obj, kind="CLOTH", cell_size=0.5, puff=0.05)
    pieces("seed_below", obj, kind="FASTENERS", size=0.05, spacing=0.3, margin=0.1)
    obj.modifiers[first["modifier"]].show_viewport = False
    try:
        detail_pieces_ui.refresh(bpy.context, obj, first["modifier"], json.loads(json.dumps(first)))
        got = None
    except detail_spec.DetailError as error:
        got = error.details.get("reason")
    obj.modifiers[first["modifier"]].show_viewport = True
    detail_system.set_inputs(obj, first["modifier"], {"Puff": 0.5})
    again = detail_pieces_ui.refresh(bpy.context, obj, first["modifier"], json.loads(json.dumps(first)))
    failed = [c["name"] for c in again["checks"] if not c["passed"]]
    check("new_seed_refuses_off_and_reads_changes", got == "modifier_off" and abs(again["sizes"]["puff"] - 0.5) < 1e-6
          and again["reach"] >= 0.5 and not failed, (got, again["sizes"], again["reach"], failed))
    # Hidden text layers and point or edge types the restore cannot carry are refused for a grid (fasteners keep
    # every attribute: they never weld).
    for label, (name, kind, domain) in (("dot_text", (".label", "STRING", "FACE")),
                                        ("angelo_named", ("_angelo_artist_tint", "FLOAT4", "POINT")),
                                        ("float4", ("tint4", "FLOAT4", "POINT"))):
        fresh()
        obj = plate("Unkept", [[(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)]])
        obj.data.attributes.new(name, kind, domain)
        got, same = refused(obj, {"kind": "CLOTH", "cell_size": 0.25})
        check("%s_refused_for_grids" % label, got in ("text_attributes", "unkept_attributes") and same, (got, same))
    fasteners = pieces("float4_fasteners", obj, kind="FASTENERS", size=0.05, margin=0.1)
    check("float4_kept_by_fasteners", fasteners["pieces"] > 0, fasteners["pieces"])
    # New Seed with a vertex that lost its position upstream: refused, nothing stored.
    fresh()
    obj = plate("SeedNaN", [[(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)]], loose=[(3.0, 3.0, 3.0)])
    made = pieces("seed_nan", obj, kind="CLOTH", cell_size=0.25)
    obj.data.vertices[-1].co = (float("nan"), 0.0, 0.0)
    obj.data.update()
    try:
        detail_pieces_ui.refresh(bpy.context, obj, made["modifier"], json.loads(json.dumps(made)))
        got = None
    except detail_spec.DetailError as error:
        got = error.details.get("reason")
    check("new_seed_refuses_non_finite", got == "not_finite", got)
    # A refused Add after settling: every kept frame's axes and the frame record come back as they were before it.
    from angelo_agent import detail_frame
    fresh()
    obj = box("Settle")
    kept = pieces("settle_kept", obj, kind="FASTENERS", size=0.05, spacing=0.3, margin=0.1)
    axes = {axis: tuple(detail_system.get_input(obj, kept["modifier"], axis))
            for axis in ("Axis X", "Axis Y", "Axis Z")}
    before = (whole_state(obj), axes)
    settle = detail_frame.settle

    def moving(target):   # Stands in for a deferred follow that rewrites a kept frame and the record.
        detail_system.set_inputs(target, kept["modifier"], {"Axis X": (2.0, 0.0, 0.0)})
        target[detail_frame.SEEN] = "{}"
    from angelo_agent import detail_ui as receipts
    keep = receipts._keep

    def failing_keep(*_args):   # A failure after settling: the receipt's storage, Add's last step.
        raise detail_system.refuse("receipt failed", "receipt_failed")
    detail_frame.settle, receipts._keep = moving, failing_keep
    try:
        got, _same = refused(obj, {"kind": "CLOTH", "cell_size": 0.5})
    finally:
        detail_frame.settle, receipts._keep = settle, keep
    after = (whole_state(obj), {axis: tuple(detail_system.get_input(obj, kept["modifier"], axis))
                                for axis in ("Axis X", "Axis Y", "Axis Z")})
    check("a_refused_add_puts_settling_back", got is not None and after == before, (got, before, after))
    # New Seed after the faces under the detail changed: its input_unchanged check fails (an unchanged one passes),
    # and a receipt that is not a pieces one is refused.
    fresh()
    obj = plate("Topo", [[(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)], [(3, 0, 0), (4, 0, 0), (4, 1, 0), (3, 1, 0)]])
    made = pieces("topo_cloth", obj, kind="CLOTH", cell_size=0.5, stitches=False)
    same = detail_pieces_ui.refresh(bpy.context, obj, made["modifier"], json.loads(json.dumps(made)))
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bm.faces.ensure_lookup_table()
    bmesh.ops.delete(bm, geom=[bm.faces[1]], context="FACES")
    bm.to_mesh(obj.data)
    bm.free()
    obj.data.update()
    moved = detail_pieces_ui.refresh(bpy.context, obj, made["modifier"], json.loads(json.dumps(made)))
    verdict = {r["name"]: r["passed"] for r in moved["checks"]}
    check("new_seed_says_the_input_changed", verdict.get("input_unchanged") is False and all(
        c["passed"] for c in same["checks"]), (verdict, [c["name"] for c in same["checks"] if not c["passed"]]))
    try:
        detail_pieces_ui.refresh(bpy.context, obj, made["modifier"], {"seed": 1})
        got = None
    except detail_spec.DetailError as error:
        got = error.details.get("reason")
    check("new_seed_refuses_a_foreign_receipt", got == "no_receipt", got)
    # New Seed re-measures the result only: Add's face choice and counts move under at_add, and no refreshed check
    # pairs today's pieces with Add's faces (a choice changed on the modifier, Selected to All, cannot certify).
    fresh()
    obj = plate("Choice", [[(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)], [(3, 0, 0), (4, 0, 0), (4, 1, 0), (3, 1, 0)]])
    for polygon in obj.data.polygons:
        polygon.select = polygon.index == 0
    made = pieces("choice_fasteners", obj, kind="FASTENERS", faces="SELECTED", layout="CORNERS", size=0.05,
                  margin=0.1)
    detail_system.set_inputs(obj, made["modifier"], {"Faces": "All"})
    moved = detail_pieces_ui.refresh(bpy.context, obj, made["modifier"], json.loads(json.dumps(made)))
    names = [c["name"] for c in moved["checks"]]
    pieces_text = next((c.get("detail", "") for c in moved["checks"] if c["name"] == "pieces_made"), "")
    check("new_seed_states_adds_choice_as_adds", moved.get("at_add", {}).get("chosen_faces") == 1
          and moved["at_add"].get("faces") == "SELECTED" and "chosen_faces" not in moved and "faces_kept" not in names
          and moved["pieces"] == 8 and pieces_text == "8 %s now" % moved["unit"] and names == [
              "mesh_unchanged", "one_modifier", "pieces_made", "within_limit", "within_reach", "input_unchanged"],
          (moved.get("at_add"), names, pieces_text))
    # Held out: the same counts, other connectivity (a hexagon's shared edge turned to the next opposite pair), on a
    # mesh within the grid ceiling and on one past it (fasteners take any size: the ceiling lowered to 3 here).
    limit = spec.MAX_GRID_ELEMENTS
    for ceiling in (limit, 3):
        spec.MAX_GRID_ELEMENTS = ceiling
        try:
            fresh()
            ring = [(math.cos(k * math.pi / 3), math.sin(k * math.pi / 3), 0.0) for k in range(6)]
            mesh = bpy.data.meshes.new("Hex")
            mesh.from_pydata(ring, [], [(0, 1, 2, 3), (3, 4, 5, 0)])
            obj = bpy.data.objects.new("Hex", mesh)
            bpy.context.collection.objects.link(obj)
            bpy.context.view_layer.objects.active = obj
            made = pieces("hex_fasteners_%s" % ("within" if ceiling == limit else "past_the_ceiling"), obj,
                          kind="FASTENERS", layout="CORNERS", size=0.02, margin=0.05)
            bm = bmesh.new()
            bm.from_mesh(obj.data)
            shared = next(e for e in bm.edges if len(e.link_faces) == 2)
            bmesh.ops.rotate_edges(bm, edges=[shared], use_ccw=True)
            bm.to_mesh(obj.data)
            bm.free()
            obj.data.update()
            turned = detail_pieces_ui.refresh(bpy.context, obj, made["modifier"], json.loads(json.dumps(made)))
        finally:
            spec.MAX_GRID_ELEMENTS = limit
        verdict = {r["name"]: r["passed"] for r in turned["checks"]}
        check("new_seed_sees_a_same_count_edit_%s" % ("within" if ceiling == limit else "past_the_ceiling"),
              verdict.get("input_unchanged") is False and None not in made["input_topology"], verdict)
    # A person's readable dot-named layer is kept exactly (Blender's own readable rule, not the leading dot).
    fresh()
    mesh = bpy.data.meshes.new("Dotted")   # Two quads sharing an edge: the border the weld joins.
    mesh.from_pydata([(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0), (2, 0, 0), (2, 1, 0)], [],
                     [(0, 1, 2, 3), (1, 4, 5, 2)])
    obj = bpy.data.objects.new("Dotted", mesh)
    bpy.context.collection.objects.link(obj)
    bpy.context.view_layer.objects.active = obj
    obj.data.attributes.new(".artist_tint", "FLOAT", "POINT").data.foreach_set("value", [1.0] * len(obj.data.vertices))
    for polygon in obj.data.polygons:
        polygon.select = polygon.index == 0
    pieces("dotted_cloth", obj, kind="CLOTH", faces="SELECTED", cell_size=0.5, stitches=False)
    tint, _shape = evaluated_values(obj, ".artist_tint")
    ones = int(np.sum(np.asarray(tint) == np.float32(1.0))) if tint is not None else -1
    check("a_readable_dot_layer_is_kept_exactly", ones == 6 and tint is not None and set(
        np.unique(np.asarray(tint)).tolist()) <= {0.0, 1.0}, (ones, tint is not None))
    # A mask named through a String node linked into a Named Attribute stays too.
    fresh()
    obj = box("Linked")
    for polygon in obj.data.polygons:
        polygon.select = polygon.index == 0
    first = pieces("linked_first", obj, kind="CLOTH", faces="SELECTED", cell_size=0.5)
    reader = bpy.data.node_groups.new("Reads through a String node", "GeometryNodeTree")
    text = reader.nodes.new("FunctionNodeInputString")
    text.string = first["attribute"]
    named = reader.nodes.new("GeometryNodeInputNamedAttribute")
    reader.links.new(text.outputs[0], named.inputs["Name"])
    obj.modifiers.remove(obj.modifiers[first["modifier"]])
    for polygon in obj.data.polygons:
        polygon.select = polygon.index == 1
    pieces("linked_second", obj, kind="CLOTH", faces="SELECTED", cell_size=0.5)
    check("a_mask_named_by_a_string_node_is_kept", first["attribute"] in obj.data.attributes, first["attribute"])
    # Panels' own Add after a removed Pieces modifier never removes the Pieces mask (it is never in Panels' owner
    # record), so a graph reading it keeps its geometry.
    fresh()
    obj = box("Mixed")
    for polygon in obj.data.polygons:
        polygon.select = polygon.index == 0
    first = pieces("mixed_cloth", obj, kind="CLOTH", faces="SELECTED", cell_size=0.5)
    obj.modifiers.remove(obj.modifiers[first["modifier"]])
    for polygon in obj.data.polygons:
        polygon.select = polygon.index == 1
    detail_ui.apply_panels(bpy.context, obj, {"faces": "SELECTED"})
    check("panels_add_keeps_a_pieces_mask", first["attribute"] in obj.data.attributes, first["attribute"])
    # A mask still read by a literal Named Attribute elsewhere stays.
    fresh()
    obj = box("Literal")
    for polygon in obj.data.polygons:
        polygon.select = polygon.index == 0
    first = pieces("literal_first", obj, kind="CLOTH", faces="SELECTED", cell_size=0.5)
    reader = bpy.data.node_groups.new("Reads the mask", "GeometryNodeTree")
    reader.nodes.new("GeometryNodeInputNamedAttribute").inputs["Name"].default_value = first["attribute"]
    obj.modifiers.remove(obj.modifiers[first["modifier"]])
    for polygon in obj.data.polygons:
        polygon.select = polygon.index == 1
    pieces("literal_second", obj, kind="CLOTH", faces="SELECTED", cell_size=0.5)
    check("a_mask_read_elsewhere_is_kept", first["attribute"] in obj.data.attributes, first["attribute"])
    # Selected masks of removed modifiers stay (a graph can build a mask's name; a leftover changes nothing).
    fresh()
    obj = box("Prune")
    for _round in range(3):
        for polygon in obj.data.polygons:
            polygon.select = polygon.index == 0
        made = pieces("prune", obj, kind="CLOTH", faces="SELECTED", cell_size=0.5)
        obj.modifiers.remove(obj.modifiers[made["modifier"]])
    pieces("prune_last", obj, kind="CLOTH", faces="SELECTED", cell_size=0.5)
    masks = [a.name for a in obj.data.attributes if a.name.startswith(detail_spec.FACE_ATTRIBUTE + "_")]
    check("selected_masks_are_never_pruned", len(masks) == 4, masks)   # Three removed modifiers' and the last one.


def timings():
    """Build and first evaluation, cold (a new session's template) and warm, and the evaluation at each limit."""
    rows = {}
    for kind in spec.KINDS:   # A session's first call builds the template; later calls copy it (detail_templates).
        fresh()
        samples = []
        for trial in range(4):
            bpy.ops.mesh.primitive_plane_add(size=2.0, location=(3.0 * trial, 0.0, 0.0))
            start = time.perf_counter()
            params = {"kind": kind} if kind == "GRILLE" else {"kind": kind, "seed": trial}   # A grille: no seed.
            detail_pieces_ui.apply_pieces(bpy.context, bpy.context.active_object, params)
            samples.append(round((time.perf_counter() - start) * 1e3, 1))
        rows["%s_cold_then_warm_ms" % kind.lower()] = samples
        rows["%s_nodes" % kind.lower()] = len(bpy.context.active_object.modifiers[-1].node_group.nodes)
    # Near each limit: 70 x 70 faces with a head at each corner, a 2 m plate of 0.0116 m grille cells, of 0.0202 m
    # cloth cells.
    dense = {"FASTENERS": ({"kind": "FASTENERS", "layout": "CORNERS", "size": 0.005, "margin": 0.006}, 70),
             "GRILLE": ({"kind": "GRILLE", "cell_size": 0.0116}, 1),
             "CLOTH": ({"kind": "CLOTH", "cell_size": 0.0202, "stitches": True}, 1)}
    for kind, (params, cuts) in dense.items():
        fresh()
        bpy.ops.mesh.primitive_grid_add(x_subdivisions=cuts, y_subdivisions=cuts, size=2.0)
        obj = bpy.context.active_object
        receipt = detail_pieces_ui.apply_pieces(bpy.context, obj, params)
        samples = []
        for trial in range(5):
            detail_system.set_inputs(obj, receipt["modifier"], {"Seed": trial + 1} if kind != "GRILLE" else
                                     {"Opening": 0.5 + 0.01 * trial})
            start = time.perf_counter()
            facts = detail_pieces_system.piece_facts(obj, bpy.context.evaluated_depsgraph_get())
            samples.append(round((time.perf_counter() - start) * 1e3, 1))
        rows["%s_dense" % kind.lower()] = {"pieces": facts["pieces"], "limit": spec.limit(kind),
                                           "faces": facts["faces"], "evaluate_ms": samples}
        check("dense_%s_near_limit" % kind.lower(), 0.5 * spec.limit(kind) <= facts["pieces"] <= spec.limit(kind)
              and not facts["capped"], rows["%s_dense" % kind.lower()])
    REPORT["facts"]["timings_ms"] = rows


def main():
    try:
        if not hasattr(bpy.types, "ANGELO_OT_detail_pieces"):
            detail_ui.register()   # The add-on is not enabled in a factory-startup background run.
        for phase in (fasteners, grilles, cloth, choices, refusals, live_limits, applied, kit, seams, seated, contract,
                      reach, kept_exactly, workflow, frames, transactions, inputs_and_limits, timings):
            REPORT["phase"] = phase.__name__
            print("ANGELO_DETAIL_PIECES phase", phase.__name__, flush=True)   # The log names a crash's phase.
            write_report()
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
    print("ANGELO_DETAIL_PIECES", "PASS" if REPORT["success"] else "FAIL", REPORT.get("failed_checks"))
    sys.exit(0 if REPORT["success"] else 1)


main()
