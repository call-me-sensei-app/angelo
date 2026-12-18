# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Evaluated prop mesh reader and skinned-mesh discovery for ``hand_grab_ops``.

Reads evaluated prop meshes directly from ``evaluated.data`` without invalidating other
consumers' temporary ``to_mesh()`` buffers, enforces vertex/triangle/finiteness caps,
flips triangle winding on negative-determinant transforms (mirrored props or rigs), and
builds self-body colliders from the posed Armature cage whenever topology modifiers alter
vertex counts, excluding only ``hand_skin.region`` triangles.
"""

import bpy
import numpy as np

from . import hand_grab_spec as spec, hand_prop_contact as P, mesh_buffers
from .refusal_codes import RefusalError
from .rig_read import _armature_modifier

MAX_PROP_VERTICES = 500_000
MAX_PROP_TRIANGLES = 500_000
_TOPO_MODIFIERS = frozenset({
    "SUBSURF", "MULTIRES", "MIRROR", "SOLIDIFY", "ARRAY", "BEVEL", "BOOLEAN",
    "DECIMATE", "REMESH", "SKIN", "SCREW", "WIREFRAME", "BUILD", "MASK",
    "NODES", "TRIANGULATE", "WELD", "EDGE_SPLIT",
})


def _prop_instances(prop_obj, depsgraph, budget, triangle_budget):
    """``hand_grab_displayed.prop_instances``, its refusal as the prop reader's."""
    from . import hand_grab_displayed as HDS
    try:
        return HDS.prop_instances(prop_obj, depsgraph, budget, triangle_budget)
    except HDS.Unverifiable as error:
        raise RefusalError("Prop %r: %s" % (prop_obj.name[:64], error), code="LIMIT_EXCEEDED") from None


def _has_topology_modifier(mesh_obj):
    return any(m.show_viewport and m.type in _TOPO_MODIFIERS for m in mesh_obj.modifiers)


def _invert_evaluated(obj, depsgraph, label):
    ev = obj.evaluated_get(depsgraph)
    mat = np.array(ev.matrix_world, dtype=np.float64)
    if not np.isfinite(mat).all():
        raise RefusalError("%s %r has non-finite world transform" % (label, obj.name[:64]), code="VALIDATION")
    try:
        inv = np.linalg.inv(mat)
    except np.linalg.LinAlgError:
        raise RefusalError("%s %r has singular (zero-scale) world transform" % (label, obj.name[:64]),
                           code="VALIDATION") from None
    return mat, inv


def _deformed_rig_cage(armature, rig_mesh, skel, depsgraph):
    """Fallback posed Armature-cage vertices and triangles when caller omitted ``rig``."""
    data = rig_mesh.data
    n_v = len(data.vertices)
    if n_v > MAX_PROP_VERTICES:
        raise RefusalError("Self-body cage exceeds %d vertices" % MAX_PROP_VERTICES, code="LIMIT_EXCEEDED")
    data.calc_loop_triangles()
    n_t = len(data.loop_triangles)
    if n_t > MAX_PROP_TRIANGLES:
        raise RefusalError("Self-body cage exceeds %d triangles" % MAX_PROP_TRIANGLES, code="LIMIT_EXCEEDED")
    co = np.empty(n_v * 3, dtype=np.float64)
    mesh_buffers.read_positions(data, co)
    _, inv_arm = _invert_evaluated(armature, depsgraph, "Armature")
    mesh_mat = np.array(rig_mesh.evaluated_get(depsgraph).matrix_world, dtype=np.float64)
    to_arm = inv_arm @ mesh_mat
    rest = co.reshape(n_v, 3) @ to_arm[:3, :3].T + to_arm[:3, 3]
    names = {g.index: skel.index.get(g.name) for g in rig_mesh.vertex_groups}
    deforming = {gi: bi for gi, bi in names.items() if bi is not None and skel.deform[bi]}
    deform_m = skel.posed @ np.linalg.inv(skel.rest)
    out = np.zeros((n_v, 3), dtype=np.float64)
    totals = np.zeros(n_v, dtype=np.float64)
    for v in data.vertices:
        vi = v.index
        p4 = np.append(rest[vi], 1.0)
        for g in v.groups:
            bi = deforming.get(g.group)
            if bi is not None and g.weight > 0.0:
                out[vi] += (deform_m[bi, :3, :] @ p4) * g.weight
                totals[vi] += g.weight
    posed = rest.copy()
    weighted = totals > 1e-6
    posed[weighted] = out[weighted] / totals[weighted, None]
    tris = np.empty(n_t * 3, dtype=np.int64)
    data.loop_triangles.foreach_get("vertices", tris)
    return posed, tris.reshape(n_t, 3), float(np.linalg.det(to_arm[:3, :3]))


def _read_mesh_arrays(prop_obj, depsgraph, total_verts, total_tris):
    """Read evaluated mesh vertices and loop triangles without invalidating temporary ``to_mesh``."""
    evaluated = prop_obj.evaluated_get(depsgraph)
    ev_mesh = evaluated.data
    use_temp = not isinstance(ev_mesh, bpy.types.Mesh)
    temp = evaluated.to_mesh() if use_temp else ev_mesh
    try:
        n_v = len(temp.vertices)
        if not n_v:
            return np.zeros((0, 3), dtype=np.float64), np.zeros((0, 3), dtype=np.int64), total_verts, total_tris
        if total_verts + n_v > MAX_PROP_VERTICES:
            raise RefusalError("Prop meshes exceed %d evaluated vertices" % MAX_PROP_VERTICES, code="LIMIT_EXCEEDED")
        est_tris = max(0, len(temp.loops) - 2 * len(temp.polygons))
        if total_tris + est_tris > MAX_PROP_TRIANGLES:
            raise RefusalError("Prop meshes exceed %d evaluated triangles" % MAX_PROP_TRIANGLES, code="LIMIT_EXCEEDED")
        temp.calc_loop_triangles()
        n_t = len(temp.loop_triangles)
        if total_tris + n_t > MAX_PROP_TRIANGLES:
            raise RefusalError("Prop meshes exceed %d evaluated triangles" % MAX_PROP_TRIANGLES, code="LIMIT_EXCEEDED")
        if not n_t:
            return np.zeros((0, 3), dtype=np.float64), np.zeros((0, 3), dtype=np.int64), total_verts + n_v, total_tris
        co = np.empty(n_v * 3, dtype=np.float64)
        mesh_buffers.read_positions(temp, co)
        tris = np.empty(n_t * 3, dtype=np.int64)
        temp.loop_triangles.foreach_get("vertices", tris)
        return co.reshape(n_v, 3), tris.reshape(n_t, 3), total_verts + n_v, total_tris + n_t
    finally:
        if use_temp:
            evaluated.to_mesh_clear()


def read_prop_surface(depsgraph, armature, prop_objects, rig_mesh=None, hand_skin=None,
                      rig=None, shell_thickness=None, self_surface=None):
    """Read evaluated prop meshes into one per-component armature-space ``PropSurface``.

    Deduplicates props by original ID session number, uses evaluated world transforms, flips triangle
    winding on negative-determinant transforms, and builds exact Armature-cage colliders
    for self-body contact when topology modifiers change vertex counts. ``self_surface``: the body as Blender displays
    it, ``(points, triangles, hand-region mask per point)`` in armature space with the triangles already wound as
    drawn there (``hand_grab_displayed``), used as given. Triangles are wound once: those read in the mesh's own
    space here, never the rig's (``Rig._skin`` winds them in armature space).
    Returns ``(PropSurface, is_self_body)``.
    """
    from .id_session import original_uid

    unique_props, seen = [], set()
    for obj in prop_objects:
        uid = original_uid(obj)
        if uid not in seen:
            seen.add(uid)
            unique_props.append(obj)
    if len(unique_props) > spec.MAX_PROPS:
        raise RefusalError("At most %d target prop meshes per call (got %d)" % (spec.MAX_PROPS, len(unique_props)),
                           code="VALIDATION")
    _, inv_arm = _invert_evaluated(armature, depsgraph, "Armature")
    meshes, has_self_body, total_verts, total_tris = [], False, 0, 0
    for prop_obj in unique_props:
        if prop_obj.type != "MESH":
            raise RefusalError("Prop %r is %s; props must be MESH objects" % (prop_obj.name[:64], prop_obj.type),
                               code="VALIDATION")
        evaluated = prop_obj.evaluated_get(depsgraph)
        prop_mat = np.array(evaluated.matrix_world, dtype=np.float64)
        if not np.isfinite(prop_mat).all():
            raise RefusalError("Prop %r has non-finite world transform" % prop_obj.name[:64], code="VALIDATION")
        to_arm = inv_arm @ prop_mat
        if not np.isfinite(to_arm).all():
            raise RefusalError("Prop %r transform relative to armature is non-finite" % prop_obj.name[:64],
                               code="VALIDATION")
        det = float(np.linalg.det(to_arm[:3, :3]))
        if abs(det) < 1e-18:
            raise RefusalError("Prop %r has singular (zero-scale) transform" % prop_obj.name[:64], code="VALIDATION")

        is_this_self = bool(rig_mesh is not None and prop_obj == rig_mesh and hand_skin is not None)
        if is_this_self:
            has_self_body = True
            ev_data = evaluated.data
            same_count = isinstance(ev_data, bpy.types.Mesh) and len(ev_data.vertices) == len(rig_mesh.data.vertices)
            if self_surface is not None:
                # The body as Blender displays it (hand_grab_verify reads it): never a model of it.
                pts, tris, hand_mask = self_surface
                pts = np.asarray(pts, dtype=np.float64)
                tris = np.asarray(tris, dtype=np.int64)
                if total_verts + len(pts) > MAX_PROP_VERTICES or total_tris + len(tris) > MAX_PROP_TRIANGLES:
                    raise RefusalError("Self-body surface exceeds geometry budget", code="LIMIT_EXCEEDED")
                total_verts += len(pts)
                total_tris += len(tris)
            else:
                if same_count and not _has_topology_modifier(rig_mesh):
                    co, tris, total_verts, total_tris = _read_mesh_arrays(prop_obj, depsgraph, total_verts,
                                                                          total_tris)
                    pts = co @ to_arm[:3, :3].T + to_arm[:3, 3]
                    wind = True   # read in the mesh's own space
                elif rig is not None:
                    pts = rig.skin.deform(rig.skeleton, rig.skeleton.posed)
                    tris = rig.skin.triangles.copy()   # wound in armature space already (rig_read)
                    wind = False
                    if total_verts + len(pts) > MAX_PROP_VERTICES or total_tris + len(tris) > MAX_PROP_TRIANGLES:
                        raise RefusalError("Self-body cage exceeds geometry budget", code="LIMIT_EXCEEDED")
                    total_verts += len(pts)
                    total_tris += len(tris)
                else:
                    pts, tris, det = _deformed_rig_cage(armature, rig_mesh, hand_skin.hand.skeleton, depsgraph)
                    wind = True
                    total_verts += len(pts)
                    total_tris += len(tris)
                if wind and det < 0.0 and len(tris):
                    tris = tris[:, [0, 2, 1]]
                hand_mask = np.zeros(len(pts), dtype=bool)
                hand_mask[hand_skin.mesh_index[hand_skin.region]] = True
            tris = tris[~np.any(hand_mask[tris], axis=1)]
        else:
            from . import hand_grab_displayed as HDS
            hidden = not HDS.shows_self(evaluated, depsgraph)
            if not hidden:
                co, tris, total_verts, total_tris = _read_mesh_arrays(prop_obj, depsgraph, total_verts, total_tris)
            else:   # Show Emitter / Show Instancer off: Blender draws only what it instances
                co, tris = np.zeros((0, 3)), np.zeros((0, 3), dtype=np.int64)
            pts = co @ to_arm[:3, :3].T + to_arm[:3, 3]
            if det < 0.0 and len(tris):
                tris = tris[:, [0, 2, 1]]
            # What the prop shows besides its mesh: instanced meshes collide too; anything else cannot.
            instanced, other, nested = _prop_instances(prop_obj, depsgraph, MAX_PROP_VERTICES - total_verts,
                                                       MAX_PROP_TRIANGLES - total_tris)
            if other:
                raise RefusalError("Prop %r shows geometry that is not a mesh or instances it cannot check (%s); "  # i18n: model-facing tool result
                                   "hand grab collides with meshes only" % (prop_obj.name[:64],
                                                                            ", ".join(sorted(set(other))[:4])),
                                   code="UNSUPPORTED", details={"grab_status": "unverifiable",
                                                                "blocker": "nested" if nested else "prop",
                                                                "name": nested or prop_obj.name})
            if hidden and not any(len(t) for _p, t, _m in instanced):
                raise RefusalError("Prop %r shows no surface: Blender hides its own mesh (Show Emitter or Show "  # i18n: model-facing tool result
                                   "Instancer is off) and it instances no mesh" % prop_obj.name[:64],
                                   code="UNSUPPORTED", details={"grab_status": "unverifiable", "blocker": "hidden",
                                                                "name": prop_obj.name})
            for world_pts, inst_tris, inst_matrix in instanced:
                total_verts += len(world_pts)
                total_tris += len(inst_tris)
                if total_verts > MAX_PROP_VERTICES or total_tris > MAX_PROP_TRIANGLES:
                    raise RefusalError("Prop meshes exceed %d evaluated vertices" % MAX_PROP_VERTICES,
                                       code="LIMIT_EXCEEDED")
                if len(inst_tris):
                    if np.linalg.det(inv_arm[:3, :3] @ inst_matrix[:3, :3]) < 0.0:   # wound once, instance to armature
                        inst_tris = inst_tris[:, [0, 2, 1]]
                    meshes.append((world_pts @ inv_arm[:3, :3].T + inv_arm[:3, 3], inst_tris, False))
            if not len(tris) and instanced:
                continue   # the prop is its instances

        if not len(tris):
            raise RefusalError("Prop %r contains no surface triangles to collide against" % prop_obj.name[:64],
                               code="VALIDATION")
        if not np.isfinite(pts).all():
            raise RefusalError("Prop %r contains non-finite vertex coordinates" % prop_obj.name[:64], code="VALIDATION")
        meshes.append((pts, tris, is_this_self))

    if not meshes:
        raise RefusalError("Target prop meshes contain no surface triangles to collide against", code="VALIDATION")
    try:
        surf = P.PropSurface(meshes, shell_thickness=shell_thickness, strict=True)
    except ValueError as err:
        raise RefusalError(str(err), code="VALIDATION") from None
    if surf.empty:
        raise RefusalError("Target prop meshes contain no non-degenerate surface triangles", code="VALIDATION")
    return surf, has_self_body


def validate_skinned_mesh(armature, mesh_obj):
    """Validate that ``mesh_obj`` is a MESH bound to ``armature`` via an Armature modifier."""
    if mesh_obj is None or mesh_obj.type != "MESH" or _armature_modifier(mesh_obj, armature) is None:
        raise RefusalError(
            "mesh must be a MESH object with an Armature modifier using armature %r" % armature.name[:64],
            code="VALIDATION",
        )
    return mesh_obj


def find_skinned_mesh(view_layer, armature):
    """Auto-detect the mesh bound to ``armature`` inside ``view_layer`` (excluding excluded collections)."""
    found = [obj for obj in view_layer.objects if obj.type == "MESH" and _armature_modifier(obj, armature)]
    if len(found) == 1:
        return found[0]
    bones = {b.name for b in armature.data.bones if b.use_deform}
    weighted = [obj for obj in found if sum(g.name in bones for g in obj.vertex_groups) >= 10]
    if len(weighted) == 1:
        return weighted[0]
    if not found:
        raise RefusalError("No mesh in this view layer has an Armature modifier using armature %r; "
                           "pass mesh (and include it in read_set)" % armature.name[:64], code="VALIDATION")
    names = ", ".join(obj.name[:48] for obj in (weighted or found)[:6])
    raise RefusalError("Several meshes use armature %r; pass mesh explicitly (%s)"
                       % (armature.name[:64], names), code="VALIDATION")
