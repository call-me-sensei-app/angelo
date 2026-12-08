# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Background regressions for uniform profiles and vertex-parent-safe Soften."""

from math import sqrt

import bmesh
import bpy

from bevel_edit_mixed_scene import profile_curve_distance


def shared_curves(t):
    # Subdivide every sharp edge before beveling, so admission can use genuine interior samples.
    # The steep pentagonal frustum has unequal cross-section frames and a different corner valence
    # from a box-shaped strip junction.
    cases = (("hexagonal_prism", 6, 1.0, 1.4, 0.35),
             ("pentagonal_frustum", 5, 0.69, 1.8, 0.50),
             ("octagonal_frustum", 8, 0.83, 1.6, 0.75))
    for name, sides, top, height, profile in cases:
        for interiors in (False, True):
            t.fresh()
            bm = t.prism(sides, 1.0, top, height)
            if interiors:
                bmesh.ops.subdivide_edges(bm, edges=list(bm.edges), cuts=2, use_grid_fill=True)
            obj = t.as_object("Uniform " + name, t.bevel_all(bm, 0.085, 3, profile=profile))
            measured = t.run(obj, action="MEASURE")
            status = bpy.ops.mesh.bevel_edit(action='REBUILD', width_scale=1.25)
            facts = obj["_angelo_bevel_edit"].to_dict()
            fitted = (facts.get("rebuilt_profile_min", -1), facts.get("rebuilt_profile_max", -1))
            # Corners can bias a profile estimate. Admission and measurements are separate assertions.
            limit = 0.012 if interiors else 0.06
            error = max((profile_curve_distance(profile, fitted_profile) if fitted_profile >= 0 else 1.0)
                        for fitted_profile in fitted)
            admitted = (status == {'FINISHED'} and error <= limit and
                        facts.get("rebuilt_segments_min") == facts.get("rebuilt_segments_max") == 3 and
                        facts.get("strips", 0) > 0 and facts.get("groups_refused", 0) == 0)
            # Without interior sections a mitered or tapered corner's skewed end section cannot read the curve
            # (bevel_edit.rst): As Now then refuses before any write rather than guess a profile, for the profile
            # (shared settings) or because the bevel does not come back as it is (the reproduction gate).
            refused = (not interiors and status == {'CANCELLED'} and
                       facts.get("refused_rebuild_settings", 0) + facts.get("refused_not_reproduced", 0) > 0)
            t.check(f"uniform_curve_{name}_{'interior' if interiors else 'corners'}", admitted or refused,
                    expected_profile=profile, expected_segments=3, max_curve_error=limit,
                    measured=measured, rebuilt=fitted, error=error, status=sorted(status), facts=facts,
                    measured_intercept_error=[sqrt(value) - sqrt(profile) for value in
                                              (measured["measured_profile_min"], measured["measured_profile_max"])
                                              if value >= 0])


def _parented_sharp(t, sides, bound_count):
    t.fresh()
    if sides == 4:
        bm = bmesh.new()
        bmesh.ops.create_cube(bm, size=2.0)
    else:
        bm = t.prism(sides, 1, 0.7, 1.6)
    obj = t.as_object("Sharp parent mesh", bm)
    shared = bpy.data.objects.new("Another user of the mesh", obj.data)
    bpy.context.scene.collection.objects.link(shared)
    child = bpy.data.objects.new("Bound child", None)
    bpy.context.scene.collection.objects.link(child)
    child.parent = shared
    child.parent_type = 'VERTEX' if bound_count == 1 else 'VERTEX_3'
    protected = sorted(obj.data.vertices, key=lambda vertex: tuple(vertex.co))[:bound_count]
    child.parent_vertices = tuple(([v.index for v in protected] + [0, 0])[:3])
    return obj, child, [tuple(v.co) for v in protected]


def soften_vertex_parents(t):
    from angelo_agent.bevel_edit_live import Live

    for sides, bound_count in ((4, 1), (5, 3)):
        obj, child, expected = _parented_sharp(t, sides, bound_count)

        live = Live(obj)
        live.soften()
        staged = {tuple(v.co) for v in live.preview.vertices} if live.changed else set()
        changed = live.commit()
        facts = obj["_angelo_bevel_edit"].to_dict() if changed else {}
        observed = [tuple(obj.data.vertices[i].co) for i in child.parent_vertices[:bound_count]]
        t.check(f"soften_around_shared_vertex_parent_{sides}",
                bool(staged) and all(point in staged for point in expected) and changed and observed == expected and
                facts.get("softened_edges", 0) > 0 and facts.get("refused_vertex_parent", 0) > 0,
                expected_points=expected, staged_points=[point for point in expected if point in staged],
                live_points=observed, committed=changed, facts=facts)

        # Scope a fresh mesh to one sharp edge at a bound corner. The preview and
        # the live Edit Mode operator must both refuse that edge without replacing the vertex.
        obj, _child, expected = _parented_sharp(t, sides, bound_count)
        bpy.context.scene.tool_settings.mesh_select_mode = (False, True, False)
        bpy.ops.object.mode_set(mode='EDIT')
        bpy.ops.mesh.select_all(action='DESELECT')
        edit = bmesh.from_edit_mesh(obj.data)
        edge = next(e for e in edit.edges if e.is_manifold and abs(e.calc_face_angle_signed()) > 0.53 and
                    any(tuple(vert.co) == expected[0] for vert in e.verts))
        edge.select_set(True)
        bmesh.update_edit_mesh(obj.data, destructive=False)
        preview = Live(obj)
        preview.soften()
        preview_refusal = not preview.changed and preview.refused_parents == 1
        preview.cancel()
        faces = len(bmesh.from_edit_mesh(obj.data).faces)
        status = bpy.ops.mesh.bevel_edit(action='SOFTEN')
        after_faces = len(bmesh.from_edit_mesh(obj.data).faces)
        refused = obj["_angelo_bevel_edit"].to_dict()
        t.check(f"soften_refuses_a_scoped_parent_edge_{sides}",
                preview_refusal and status == {'CANCELLED'} and after_faces == faces and
                refused.get("refused_vertex_parent") == 1,
                expected="one bound edge refused in both paths", status=sorted(status),
                preview_refusal=preview_refusal, faces_before=faces, faces_after=after_faces, facts=refused)


def corner_only_never_guesses(t):
    """Held out from the rule's development: corner-only groups (no interior sections) either rebuild the profile
    Blender drew, within a small intercept error, or refuse before any write. A box's square corners still read."""
    cases = (("triangular_prism", 3, 1.0, 0.8, 0.75), ("hexagonal_prism_tall", 6, 1.0, 2.3, 0.65),
             ("square_frustum", 4, 0.55, 1.1, 0.35), ("box", 4, 1.0, 1.0, 0.75), ("octagonal_prism", 8, 1.0, 1.2, 0.9))
    for name, sides, top, height, profile in cases:
        t.fresh()
        obj = t.as_object("Corner-only " + name, t.bevel_all(t.prism(sides, 1.0, top, height), 0.07, 3,
                                                               profile=profile))
        before = t.positions(obj)
        bpy.context.view_layer.objects.active = obj
        with bpy.context.temp_override(active_object=obj, object=obj, selected_objects=[obj]):
            status = bpy.ops.mesh.bevel_edit(action='REBUILD', width_scale=1.2)
        facts = obj["_angelo_bevel_edit"].to_dict()
        fitted = [facts.get("rebuilt_profile_min", -1), facts.get("rebuilt_profile_max", -1)]
        error = max((abs(sqrt(value) - sqrt(profile)) if value >= 0 else 1.0) for value in fitted)
        accurate = status == {'FINISHED'} and error <= 0.02
        refused = status == {'CANCELLED'} and t.positions(obj) == before
        t.check(f"corner_only_{name}_rebuilds_accurately_or_refuses", accurate or (refused and name != "box"),
                status=sorted(status), fitted=fitted, intercept_error=error, expected_profile=profile)
