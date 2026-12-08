# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Connected strips with different settings for the background and modal regression suites."""

import math

import bmesh


MIXED_CORNERS = (("segments", 2), ("profile", 2), ("segments", 3), ("profile", 3))


def connected_strips(setting, axes, profile=0.70710678, noisy=False):
    """Bevel two edges at a cube corner, or all three. Give one strip its own cross-section."""
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=2.0)
    width = 0.16

    def at_corner(edge):
        return any(all(abs(v.co[i] - 1.0) < 1e-6 for v in edge.verts for i in range(3) if i != axis)
                   for axis in range(axes))

    # Interior cross-sections between the two ends give a profile independent of the corner fill.
    bmesh.ops.subdivide_edges(bm, edges=[e for e in bm.edges if at_corner(e)], cuts=2)
    bm.normal_update()
    bmesh.ops.bevel(bm, geom=[e for e in bm.edges if at_corner(e)], offset=width, offset_type='OFFSET',
                    segments=3, profile=0.5, affect='EDGES', clamp_overlap=True)

    if setting == "segments":
        # Add a row on the X strip. Subdivide opposite rungs so the bevel stays a grid of quads.
        rungs = set()
        for face in bm.faces:
            points = [v.co for v in face.verts]
            if (len(points) == 4 and min(min(p.y, p.z) for p in points) >= 1 - width - 1e-6 and
                    max(p.x for p in points) - min(p.x for p in points) > width):
                rungs.update(e for e in face.edges if abs(e.verts[0].co.x - e.verts[1].co.x) < width)
        assert rungs, "the fixture needs a strip along X"
        bmesh.ops.subdivide_edges(bm, edges=list(rungs), cuts=1, use_grid_fill=True)
    else:
        # Map the interior points of the X strip through a different superellipse. Keep the rails.
        origin = 1.0 - width
        exponent = -2.0 / math.log2(profile)
        changed = 0
        for vert in bm.verts:
            x, y, z = vert.co
            if abs(x) < 0.75 and origin + 1e-6 < y < 1.0 - 1e-6 and origin + 1e-6 < z < 1.0 - 1e-6:
                u, v = (y - origin) / width, (z - origin) / width
                scale = (u ** exponent + v ** exponent) ** (-1.0 / exponent)
                vert.co.y, vert.co.z = origin + width * u * scale, origin + width * v * scale
                changed += 1
        assert changed, "the fixture needs interior profile samples"
        if noisy:
            changed = 0
            for vert in bm.verts:
                x, y, z = vert.co
                if abs(y) < 0.75 and origin + 1e-6 < x < 1.0 - 1e-6 and origin + 1e-6 < z < 1.0 - 1e-6:
                    exponent = -2.0 / math.log2(0.4 if y < 0.0 else 0.72)
                    u, v = (x - origin) / width, (z - origin) / width
                    scale = (u ** exponent + v ** exponent) ** (-1.0 / exponent)
                    vert.co.x, vert.co.z = origin + width * u * scale, origin + width * v * scale
                    changed += 1
            assert changed, "the fixture needs a noisy third strip"
    bm.normal_update()
    return bm


def mixed_measurement(facts, setting):
    key = "measured_" + setting
    low, high = facts.get(key + "_min", 0), facts.get(key + "_max", 0)
    return facts.get("strips", 0) >= 2 and high - low > (0 if setting == "segments" else 0.03)


def spread(facts, setting):
    """How far apart the bevels' own values of ``setting`` are (0 when they all agree)."""
    key = "measured_" + setting
    return facts.get(key + "_max", 0) - facts.get(key + "_min", 0)


def kept_apart(before, after, setting):
    """A width-only edit never makes connected bevels share one segment count or profile: what differed before
    still differs at least as much after (a refused group is unchanged, so it trivially holds)."""
    tolerance = 0 if setting == "segments" else 0.03
    return spread(after, setting) >= spread(before, setting) - tolerance


def edit_geometry(mesh):
    bm = bmesh.from_edit_mesh(mesh)
    bm.verts.index_update()
    return (tuple(tuple(v.co) for v in bm.verts),
            tuple(tuple(v.index for v in e.verts) for e in bm.edges),
            tuple(tuple(v.index for v in f.verts) for f in bm.faces))


def uv_selection(obj):
    bm = bmesh.from_edit_mesh(obj.data)
    return (bm.uv_select_sync_valid,
            tuple((face.uv_select, tuple((loop.uv_select_vert, loop.uv_select_edge) for loop in face.loops))
                  for face in bm.faces))


def set_uv_selection(obj):
    import bpy

    bpy.context.scene.tool_settings.use_uv_select_sync = True
    bm = bmesh.from_edit_mesh(obj.data)
    uv = bm.loops.layers.uv.verify()
    # Separate the faces in UV space and select one island while leaving the mesh selection alone.
    for i, face in enumerate(bm.faces):
        face.uv_select = i == 0
        for j, loop in enumerate(face.loops):
            loop[uv].uv = (2 * i + (j in (1, 2)), float(j >= 2))
            loop.uv_select_vert = loop.uv_select_edge = i == 0
    bm.uv_select_sync_valid = True
    return uv_selection(obj)


def triangulated_selection_and_partial_commit(t):
    import bpy

    for refused in (False, True):
        t.fresh()
        bm = t.bevel_all(t.prism(6, 1, 1, 1.4), 0.08, 3)
        other = t.bevel_all(t.prism(4, 1, 1, 1.2), 0.07, 3)
        bmesh.ops.translate(other, verts=list(other.verts), vec=(5, 0, 0))
        mesh = bpy.data.meshes.new("Other bevels")
        other.to_mesh(mesh)
        other.free()
        bm.from_mesh(mesh)
        bpy.data.meshes.remove(mesh)
        bm.normal_update()
        quad = next(face for face in bm.faces if len(face.verts) == 4 and face.calc_center_median().x < 1.5
                    and 0.15 < face.normal.z < 0.95)
        diagonal, = bmesh.ops.triangulate(bm, faces=[quad])["edges"]
        bmesh.ops.triangulate(bm, faces=[face for face in bm.faces if len(face.verts) > 3])
        bm.verts.index_update()
        diagonal_key = frozenset(v.index for v in diagonal.verts)
        obj = t.as_object("Triangulated groups", bm)
        bpy.ops.object.mode_set(mode='EDIT')
        bpy.ops.mesh.select_mode(type='EDGE')
        bpy.ops.mesh.select_all(action='DESELECT')
        bm = bmesh.from_edit_mesh(obj.data)
        bm.verts.index_update()
        right = tuple(face for face in bm.faces if face.calc_center_median().x > 3.0)
        bm.faces.active = right[0]
        if refused:   # Left out by Edit Mode's rule (hidden geometry is never changed): a partial success.
            for face in right:
                face.hide_set(True)
            bmesh.update_edit_mesh(obj.data)

        def right_state():
            """What a person sees of the untouched object: its faces' corners in order, and the active face. (A
            committed edit may stage the mesh on a copy, so Python's face objects themselves are new.)"""
            mesh = bmesh.from_edit_mesh(obj.data)

            def corners(face):   # By position: rebuilding the other object renumbers every vertex after it.
                return tuple(tuple(round(c, 6) for c in v.co) for v in face.verts)

            faces = tuple(corners(face) for face in mesh.faces if face.calc_center_median().x > 3.0)
            active = mesh.faces.active
            return faces, corners(active) if active is not None else None

        right_before = right_state()
        if not refused:
            diagonal = next(e for e in bm.edges if frozenset(v.index for v in e.verts) == diagonal_key)
            diagonal.select_set(True)
            selection = bpy.ops.mesh.select_bevels('EXEC_DEFAULT')
            t.check("selected_diagonal_selects_the_left_bevels_only",
                    selection == {'FINISHED'} and all(face.select for face in diagonal.link_faces) and
                    not any(face.select for face in right))
            bpy.ops.mesh.select_all(action='DESELECT')
            diagonal.select_set(True)
        status = bpy.ops.mesh.bevel_edit('EXEC_DEFAULT', action='REBUILD', width_scale=1.15, profile=0.5)
        facts = obj["_angelo_bevel_edit"].to_dict()
        right_after = right_state()
        t.check(f"successful_edit_preserves_right_triangle_order_and_active_face_{'left_out' if refused else 'scoped'}",
                status == {'FINISHED'} and right_after == right_before and
                facts["strips"] > 0, facts=facts, status=sorted(status),
                faces_same=right_after[0] == right_before[0], active_before=right_before[1],
                active_after=right_after[1])


def profile_curve_distance(a, b):
    """Largest radial gap between two bevel profile curves across a unit-width bevel (Blender's superellipse
    x^r + y^r = 1, r = -2 / log2(profile); 1 is the square)."""
    import math

    def radius(profile, angle):
        c, s = max(math.cos(angle), 0.0), max(math.sin(angle), 0.0)
        if profile >= 0.999:
            return 1.0 / max(c, s)
        r = -2.0 / math.log2(min(max(profile, 1e-3), 0.999))
        return (c ** r + s ** r) ** (-1.0 / r)
    return max(abs(radius(a, i * math.pi / 64) - radius(b, i * math.pi / 64)) for i in range(33))


def width_only_uniform_bevels(t):
    """One Bevel-tool setting everywhere, but only some edges subdivided first: those strips read their profile inside
    themselves, the rest (corner to corner) only at their corner-moved ends. A width-only Rebuild keeps the one shared
    setting instead of refusing the group. The box is the development case; the frustum and hexagonal prism are held
    out."""
    import bmesh
    import bpy

    shapes = (("box", (4, 1.0, 1.0, 1.0)), ("frustum", (4, 1.0, 0.6, 1.0)), ("hex_prism", (6, 1.0, 1.0, 1.2)))
    profile = 0.5
    for name, (sides, bottom, top, height) in shapes:
        t.fresh()
        bm = t.prism(sides, bottom, top, height)
        bm.normal_update()
        vertical = [e for e in bm.edges if abs(e.verts[0].co.z - e.verts[1].co.z) > 1e-6]
        bmesh.ops.subdivide_edges(bm, edges=vertical, cuts=2)
        obj = t.as_object("Uniform " + name, t.bevel_all(bm, 0.08, 3, profile=profile))
        measured = t.run(obj, action="MEASURE")
        status = bpy.ops.mesh.bevel_edit("EXEC_DEFAULT", action="REBUILD", width_scale=1.5)
        facts = obj["_angelo_bevel_edit"].to_dict()
        kept = [facts.get("rebuilt_profile_min", -1), facts.get("rebuilt_profile_max", -1)]
        passed = (status == {'FINISHED'} and facts.get("strips", 0) == measured.get("strips") > 0 and
                  facts.get("groups_refused") == 0 and facts.get("refused_rebuild_settings") == 0 and
                  all(abs(value - profile) < 0.02 for value in kept) and facts.get("rebuilt_segments_max") == 3)
        t.check(f"width_only_keeps_uniform_{name}_{profile}", passed,
                expected_profile=profile, expected_segments=3, status=sorted(status), measured=measured, facts=facts)


def incompatible_clean_strips(t):
    import bpy

    for profile, noisy in ((0.6, False), (0.65, False), (0.6, True)):
        t.fresh()
        obj = t.as_object("Separate authored profiles", connected_strips("profile", 3, profile=profile, noisy=noisy))
        before = t.positions(obj), t.counts(obj)
        status = bpy.ops.mesh.bevel_edit("EXEC_DEFAULT", action="REBUILD", width_scale=1.25)
        facts = obj["_angelo_bevel_edit"].to_dict()
        unchanged = (t.positions(obj), t.counts(obj)) == before
        t.check(f"width_only_refuses_incompatible_clean_interiors_{profile}_{noisy}", status == {'CANCELLED'} and
                facts.get("refused_rebuild_settings", 0) > 0 and unchanged, expected_profiles=(0.5, profile),
                noisier_third_strip=noisy, status=sorted(status), facts=facts, geometry_same=unchanged)


def zero_width_and_vertex_parents(t):
    import bpy

    for mode, shape, count in (('OBJECT', "hex_prism", 1), ('EDIT', "frustum7", 3)):
        t.fresh()
        obj = t.as_object("Bound bevel", t.bevel_all(t.SHAPES[shape](), 0.06, 3))
        face = next(face for face in obj.data.polygons if 0.05 < abs(face.normal.z) < 0.95)
        indices = tuple(face.vertices[:count])
        shared = bpy.data.objects.new("Shared vertex parent", obj.data)
        child = bpy.data.objects.new("Vertex child", None)
        for user in (shared, child):
            bpy.context.scene.collection.objects.link(user)
        child.parent = shared
        child.parent_type = 'VERTEX' if count == 1 else 'VERTEX_3'
        child.parent_vertices = indices + (0,) * (3 - count)
        bpy.context.view_layer.update()
        if mode == 'EDIT':
            bpy.ops.object.mode_set(mode='EDIT')
            bpy.ops.mesh.select_all(action='DESELECT')
        def geometry():
            return edit_geometry(obj.data) if mode == 'EDIT' else (t.positions(obj), t.counts(obj))
        before = geometry()
        original_binding = tuple(child.parent_vertices)
        status = bpy.ops.mesh.bevel_edit("EXEC_DEFAULT", action='REBUILD' if count == 3 else 'REMOVE',
                                         profile=0.5, segments=2)
        facts = obj["_angelo_bevel_edit"].to_dict()
        same = before == geometry()
        t.check(f"weld_preserves_{count}_vertex_parent_{mode}", status == {'CANCELLED'} and
                facts.get("refused_vertex_parent", 0) > 0 and same and tuple(child.parent_vertices) == original_binding,
                expected_parents=original_binding, parents=tuple(child.parent_vertices), geometry_same=same,
                status=sorted(status), facts=facts)
        bpy.data.objects.remove(child, do_unlink=True)
        status = bpy.ops.mesh.bevel_edit("EXEC_DEFAULT", action='REBUILD', width_scale=0)
        same = before == geometry()
        rebuilt = {key: value for key, value in obj["_angelo_bevel_edit"].to_dict().items()
                   if key.startswith("rebuilt_")}
        t.check(f"zero_rebuild_width_refused_before_weld_{mode}", status == {'CANCELLED'} and same and not rebuilt,
                expected_status="CANCELLED", status=sorted(status), geometry_same=same, rebuilt_settings=rebuilt)
        status = bpy.ops.mesh.bevel_edit("EXEC_DEFAULT", action='REBUILD', width=0.04, width_scale=0,
                                         profile=0.5, segments=2)
        facts = obj["_angelo_bevel_edit"].to_dict()
        t.check(f"positive_explicit_width_produces_faces_{mode}", status == {'FINISHED'} and
                facts.get("faces_made", 0) > 0 and facts.get("rebuilt_segments_min") == 2 and before != geometry(),
                expected_width=0.04, expected_segments=2, status=sorted(status), facts=facts, geometry_changed=before != geometry())


def card_revision(t):
    import bpy
    from unittest.mock import patch
    from angelo_agent import bevel_edit_live as card

    edits = ("position", "wire", "uv", "face_material", "weight", "hook", "vertex_parent", "receipt")
    for i, edit in enumerate(edits):
        t.fresh()
        make = (t.SHAPES["hex_prism"], t.FRESH["pentagon_frustum"])[i % 2]
        bm = t.bevel_all(make(), 0.08, 3)
        bm.edges.new([bm.verts.new(co) for co in ((2, 0, 0), (2, 1, 0))])
        bm.verts.new((2, 0, 1))
        obj = t.as_object("Preview target", bm)
        mesh = obj.data
        mesh.uv_layers.new()
        for j in range(2):
            mesh.materials.append(bpy.data.materials.new(f"Material {j}"))
        group = obj.vertex_groups.new(name="Authored weight")
        group.add([0], 0.3, 'REPLACE')
        shared = bpy.data.objects.new("Another user", mesh)
        child = bpy.data.objects.new("Vertex child", None)
        for other in (shared, child):
            bpy.context.scene.collection.objects.link(other)
        hook = shared.modifiers.new("Shared binding", 'HOOK')
        hook.vertex_indices_set([0])
        if edit == "vertex_parent":
            # Bind to a wire-only point, outside the bevel groups that the preview changes.
            child.parent = shared
            child.parent_type = 'VERTEX'
            # By its faces, not its index: BMesh reuses freed slots, so a point added last need not be last.
            on_faces = {v for polygon in mesh.polygons for v in polygon.vertices}
            child.parent_vertices = (next(v.index for v in mesh.vertices if v.index not in on_faces), 0, 0)
        obj[card.FACTS] = {"existing": 17}

        def observed():
            return (tuple(mesh.vertices[0].co), tuple(tuple(e.vertices) for e in mesh.edges),
                    tuple(mesh.uv_layers.active.uv[0].vector), mesh.polygons[0].material_index,
                    tuple((g.group, g.weight) for g in mesh.vertices[0].groups),
                    tuple(hook.vertex_indices), tuple(child.parent_vertices), obj[card.FACTS].to_dict())

        before = observed()
        ids = tuple(item.session_uid for item in bpy.data.meshes)
        live = card.Live(obj)
        live.set(segments=1, profile=0.5)
        previewed, untouched = live.changed, observed() == before
        private = previewed and untouched and obj.data == shared.data == mesh and (
            tuple(item.session_uid for item in bpy.data.meshes) == ids)
        if edit == "position":
            mesh.vertices[0].co.x += 0.025
        elif edit == "wire":
            bm = bmesh.new()
            bm.from_mesh(mesh)
            edge = next(e for e in bm.edges if e.is_wire)
            end, start = next(v for v in bm.verts if not v.link_edges), edge.verts[0]
            bm.edges.remove(edge)
            bm.edges.new((start, end))
            bm.to_mesh(mesh)
            bm.free()
        elif edit == "uv":
            mesh.uv_layers.active.uv[0].vector = (0.42, 0.19)
        elif edit == "face_material":
            mesh.polygons[0].material_index = 1 - mesh.polygons[0].material_index
        elif edit == "weight":
            group.add([0], 0.73, 'REPLACE')
        elif edit == "hook":
            hook.vertex_indices_set([1])
        elif edit == "vertex_parent":
            child.parent_vertices = (1, 0, 0)
        else:
            obj[card.FACTS] = {"foreign": 92}
        mesh.update()
        expected = observed()
        with patch.object(card, "rpt_", wraps=card.rpt_) as translated:
            changed = live.commit()
        after = observed()
        reason = translated.call_args.args[0] if translated.called else None
        t.check(f"card_refuses_apply_after_external_{edit}_edit",
                private and expected != before and not changed and live.closed and live.preview is None and after == expected and
                reason == card.MESH_CHANGED, expected_reason=card.MESH_CHANGED, observed_reason=reason,
                private_preview=private, previewed=previewed, untouched=untouched, preview_error=live.error,
                external_edit=expected != before, preserved=after == expected, committed=changed)


def card_deleted_object(t):
    import bpy
    from angelo_agent.bevel_edit_live import Live

    t.fresh()
    obj = t.as_object("Opening object", t.bevel_all(t.SHAPES["hex_prism"](), 0.08, 3))
    shared = bpy.data.objects.new("Original mesh user", obj.data)
    bpy.context.scene.collection.objects.link(shared)
    hook = shared.modifiers.new("Hook", 'HOOK')
    hook.vertex_indices_set(list(range(len(shared.data.vertices))))
    before = (t.positions(shared), t.counts(shared), tuple(hook.vertex_indices))
    live = Live(obj)
    live.set(segments=1, profile=0.5)
    previewed = live.changed
    bpy.data.objects.remove(obj, do_unlink=True)
    live.cancel()
    after = (t.positions(shared), t.counts(shared), tuple(hook.vertex_indices))
    t.check("deleted_opening_object_keeps_the_surviving_shared_mesh",
            previewed and live.closed and after == before, expected="original shared geometry and binding",
            closed=live.closed, preview_existed=previewed, counts=after[1], geometry_and_bindings_same=after == before)
