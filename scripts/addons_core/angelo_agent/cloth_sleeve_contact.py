# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Compress a sleeve that has crossed the nearest-surface boundary into an opposing body patch."""


def _normals(faces):
    import numpy as np

    return np.cross(faces[:, 1] - faces[:, 0], faces[:, 2] - faces[:, 0])


def folded_sleeve(verts, tris, rest, body, bt, rest_body, edges, mobile, clearance, arm_mask):
    """Return a world-space correction in metres or None, leaving all input geometry intact.

    rest_body and body must have identical triangle order and vertex indexing.
    arm_mask seeds the correction. mobile is a hard permission mask, including during diffusion.
    """
    import numpy as np
    from mathutils import Vector
    from mathutils.bvhtree import BVHTree

    x = np.asarray(verts, dtype=np.float64)
    body = np.asarray(body, dtype=np.float64)
    bt = np.asarray(bt, dtype=np.int32)
    mobile = np.asarray(mobile, dtype=bool)
    candidates = np.flatnonzero(mobile & np.asarray(arm_mask, dtype=bool))
    if (not len(candidates) or not len(tris) or not len(bt) or not len(edges)
            or len(rest) != len(x) or len(rest_body) != len(body)):
        return None

    faces = bt.tolist()
    source = BVHTree.FromPolygons(np.asarray(rest_body).tolist(), faces, all_triangles=True)
    posed = BVHTree.FromPolygons(body.tolist(), faces, all_triangles=True)
    normals = _normals(body[bt])
    normals /= np.maximum(np.linalg.norm(normals, axis=1, keepdims=True), 1e-12)
    origin = body[bt[:, 0]]
    a, b = np.asarray(edges, dtype=np.int32).T
    n = len(x)

    def expand(mask):
        result = mask.copy()
        result[a[mask[b]]] = True
        result[b[mask[a]]] = True
        return result & mobile

    # Follow the same skin triangle from the bind pose. At the armpit the
    # instantaneous nearest point may be on the chest instead of the arm.
    seed = np.zeros(n, dtype=bool)
    seed[candidates] = True
    neighborhood = np.flatnonzero(expand(seed))
    idx = np.fromiter((source.find_nearest(Vector(rest[i]))[2] for i in neighborhood),
                      dtype=np.int32, count=len(neighborhood))
    attached = np.zeros_like(x)
    attached[neighborhood] = normals[idx]
    depth = np.zeros(n)
    depth[neighborhood] = np.einsum("ij,ij->i", x[neighborhood] - origin[idx], normals[idx])
    candidates = candidates[depth[candidates] > max(0.005, clearance)]
    if not len(candidates):
        return None
    nearest = np.fromiter((posed.find_nearest(Vector(x[i]))[2] for i in candidates),
                          dtype=np.int32, count=len(candidates))
    cosine = np.einsum("ij,ij->i", attached[candidates], normals[nearest])
    core = np.zeros(n, dtype=bool)
    core[candidates[cosine < -0.35]] = True
    if not np.any(core):
        return None

    # Only take up available slack. Feather the displacement across the fabric.
    region = expand(core)
    delta = np.zeros_like(x)
    delta[region] = -attached[region] * np.clip(depth[region] - clearance, 0.0, 0.028)[:, None]
    degree = np.maximum(1, np.bincount(np.r_[a, b], minlength=n))[:, None]
    for _ in range(2):
        acc = np.zeros_like(x)
        np.add.at(acc, a, delta[b])
        np.add.at(acc, b, delta[a])
        delta = 0.55 * delta + 0.45 * acc / degree
        delta[~mobile] = 0.0

    # A transported face plane is only a local approximation. Reject actual
    # body crossings and orientation changes, checking adjacent faces again
    # after reverting a vertex. Unaffected pre-existing hits do not count.
    t = np.asarray(tris, dtype=np.int32)
    for _ in range(8):
        moved = np.any(delta != 0.0, axis=1)
        if not np.any(moved):
            return None
        local = t[np.any(moved[t], axis=1)]
        ids, inverse = np.unique(local, return_inverse=True)
        y = x[ids] + delta[ids]
        small = inverse.reshape(-1, 3)
        before, after = _normals(x[local]), _normals(y[small])
        scale = np.linalg.norm(before, axis=1) * np.linalg.norm(after, axis=1)
        bad = np.einsum("ij,ij->i", before, after) < 0.05 * scale
        bad |= np.linalg.norm(after, axis=1) < 1e-12
        patch = BVHTree.FromPolygons(y.tolist(), small.tolist(), all_triangles=True)
        for face, _ in patch.overlap(posed):
            bad[face] = True
        if not np.any(bad):
            return delta
        delta[local[bad]] = 0.0
    return None



def refine_sleeve_contacts(garment, body, arm, view_layer, frame, saved, rows, registry, samples,
                           inners, mobile, clearance, stage_context):
    """Settle remaining face crossings on upper-body motions.

    The rest pose and all the inner meshes are read-only here. Only the
    current garment's own pose-driven keys receive deltas. The caller runs
    a new full sweep to report even sub-clearance contacts.
    """
    import numpy as np

    from .cloth_body_eval import mesh_world_arrays_fast
    from .cloth_face_contacts import resolve_crossings
    from .cloth_pose_eval import eval_garment_world, eval_world_surface, close_world_surface, measure_surface_penetration
    from .cloth_refit_correctives import create_pose_corrective_keys
    from .cloth_refit_pose_spec import POSE_DEFINITIONS
    from .cloth_refit_poses import apply_pose_definition_full, restore_pose, world_push_to_rest_local
    from .cloth_refit_state import effective_garment_local_coords

    work = []
    for row in rows:
        label = row["pose"]
        if label not in POSE_DEFINITIONS or not row["bone_name"]:
            continue
        # A twist or shrug can pull the armhole into the shirt even if no
        # sampled vertex needed a key during the original repair.
        category, primary, rotations = POSE_DEFINITIONS[label]
        if category not in {"UPPER", "TORSO"}:
            continue
        if row["clipped_verts"] or row["max_penetration_mm"]:
            continue
        flex = any(role == primary and action == "FLEX_FWD" for role, action, _ in rotations)
        work.append((label, flex and primary.startswith("upper_arm_")))
    if not work:
        return []
    rest, edges, _ = mesh_world_arrays_fast(garment, local_override=effective_garment_local_coords(garment))
    view_layer.update()
    rest_body, rest_faces = eval_garment_world(body, view_layer.depsgraph)
    arm_names = {frame.bone_roles.get(part + side) for part in ("upper_arm_", "forearm_") for side in ("l", "r")}
    arm_groups = {group.index for group in garment.vertex_groups if group.name in arm_names}
    arm_mask = np.array([sum(w.weight for w in vertex.groups if w.group in arm_groups) > 0.5
                         for vertex in garment.data.vertices])
    if not np.any(arm_mask):
        return []
    changed = []
    try:
        for label, flexion in work:
            bone, q_local, rotations = apply_pose_definition_full(arm, frame.bone_roles, label, saved[0], orient=frame.orient)
            view_layer.update()
            dg = view_layer.depsgraph
            verts, tris = eval_garment_world(garment, dg)
            if len(verts) != len(rest):
                continue
            surface = eval_world_surface(body, dg)
            try:
                skin, faces = surface["verts_np"], surface["tris_np"]
                layers = [eval_garment_world(o, dg) for o in inners]
                fold = None
                if flexion and not inners and len(skin) == len(rest_body) and len(faces) <= 60000:
                    # Blender can retessellate the diagonals of quads in pose.
                    # Use the posed triangles for both meshes with stable vertex IDs.
                    if surface["topo_ok"] and len(rest_faces) == len(faces):
                        fold = folded_sleeve(verts, tris, rest, skin, faces, rest_body, edges, mobile, clearance, arm_mask)
                trial = verts if fold is None else verts + fold
                push = resolve_crossings(trial, tris, skin, faces, layers, edges, mobile, clearance)
                if push is None and fold is None:
                    continue
                if push is not None:
                    trial = trial + push
                count, depth, *_ = measure_surface_penetration(surface, trial, tris, clearance)
                if count or depth:
                    continue
                local = world_push_to_rest_local(garment, arm, trial - verts)
                changed.extend(create_pose_corrective_keys(
                    garment, arm, label, bone, q_local, local, role_quats=rotations, body_frame=frame,
                    g_world_rest=rest, driver_registry=registry, driver_samples=samples, context=stage_context,
                ))
            finally:
                close_world_surface(surface)
    finally:
        restore_pose(arm, None, (saved[0], None))
        view_layer.update()
    return changed
