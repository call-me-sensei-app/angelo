# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Convert posed corrective sculpts to rest-space displacements for the pose-space RBF tool.

The stage supplies its own view layer and budget-checked refresh. No live scene is evaluated on its behalf.
"""


def compute_rest_space_corrective(rest_verts, posed_target_verts, skin_mats):
    """Solve exact rest-space corrective deltas ``M_lbs^-1 * x_posed - x_rest`` per vertex."""
    import numpy as np
    r, p, mats = np.asarray(rest_verts, dtype=np.float64), np.asarray(posed_target_verts, dtype=np.float64), np.asarray(skin_mats, dtype=np.float64)
    n = len(r)
    if n == 0 or len(p) != n or len(mats) != n:
        raise ValueError("rest_verts, posed_target_verts, and skin_mats must share length N")
    deltas = np.zeros((n, 3), dtype=np.float64)
    for i in range(n):
        A, t = mats[i][:3, :3], mats[i][:3, 3]
        deltas[i] = (np.linalg.solve(A, p[i] - t) - r[i]) if abs(float(np.linalg.det(A))) > 1e-7 else (p[i] - (A @ r[i] + t))
    return deltas


def _vertex_skin_matrices(mesh_obj, arm_obj):
    """Compute exact 4x4 per-vertex LBS matrices in mesh local space for the current pose of ``arm_obj``."""
    import numpy as np

    from .hair_pose_lock_validate import compute_armature_bone_matrices

    bone_mats = {k: np.asarray(v, dtype=np.float64) for k, v in compute_armature_bone_matrices(arm_obj).items()}
    mesh = mesh_obj.data
    n = len(mesh.vertices)
    m_obj = np.array(mesh_obj.matrix_world, dtype=np.float64)
    m_obj_inv = np.linalg.inv(m_obj)
    # compute_armature_bone_matrices already includes the armature's world transform.

    idx_to_bone = {vg.index: vg.name for vg in mesh_obj.vertex_groups if vg.name in bone_mats}
    mats = np.empty((n, 4, 4), dtype=np.float64)
    ident = np.eye(4, dtype=np.float64)
    for i, v in enumerate(mesh.vertices):
        acc = np.zeros((4, 4), dtype=np.float64)
        wsum = 0.0
        for g in v.groups:
            bname = idx_to_bone.get(g.group)
            if bname is not None and g.weight > 1e-6:
                acc += float(g.weight) * bone_mats[bname]
                wsum += float(g.weight)
        if wsum > 1e-6:
            mats[i] = m_obj_inv @ (acc / wsum) @ m_obj
        else:
            mats[i] = ident
    return mats


def _coords(vertices):
    import numpy as np
    values = np.empty((len(vertices), 3), dtype=np.float32)
    vertices.foreach_get("co", values.ravel())
    return values.astype(np.float64)


def _relative_mix(obj, rest, only=None):
    """Current relative keys before skinning, or just the contribution of the key being replaced."""
    import numpy as np
    result = np.zeros_like(rest)
    keys = obj.data.shape_keys
    if keys is None:
        return result
    for key in keys.key_blocks:
        if key == keys.reference_key or key.mute or not key.value or (only is not None and key.name != only):
            continue
        contribution = (_coords(key.data) - _coords(key.relative_key.data)) * key.value
        group = obj.vertex_groups.get(key.vertex_group) if key.vertex_group else None
        if group is not None:
            weights = [next((g.weight for g in v.groups if g.group == group.index), 0.) for v in obj.data.vertices]
            contribution *= np.asarray(weights)[:, None]
        result += contribution
    return result


def _sculpt_deltas(obj, scene, depsgraph, displacement, update):
    """Use Blender's per-vertex deformation matrices, including Preserve Volume and segmented B-Bones."""
    import numpy as np
    result = np.zeros_like(displacement)
    # Sculpt-space matrices include the active key's slider (even when zero). Read them on the basis
    # so a selected expression cannot scale or zero out the inverse. Keep the user's active selection.
    active = obj.active_shape_key_index
    switch = active != 0 and not obj.show_only_shape_key
    try:
        if switch:
            obj.active_shape_key_index = 0
            update()
        obj.crazyspace_eval_clear()
        obj.crazyspace_eval(depsgraph, scene)
        for i in np.flatnonzero(np.any(displacement != 0., axis=1)):
            result[i] = obj.crazyspace_displacement_to_original(vertex_index=int(i), displacement=tuple(displacement[i]))
    finally:
        obj.crazyspace_eval_clear()
        if switch:
            obj.active_shape_key_index = active
            update()
    return result


def capture_deltas(mesh_obj, arm_obj, posed_target_mesh, shape_key_name, layer, update):
    """Return the basis and corrective displacements in the mesh's own space."""
    import numpy as np

    mesh = mesh_obj.data
    n = len(mesh.vertices)
    refresh = update if update is not None else layer.update
    refresh()
    graph = layer.depsgraph
    stack = [mod for mod in mesh_obj.modifiers if mod.show_viewport]
    bound = any(mod.type == 'ARMATURE' and mod.object == arm_obj for mod in stack)
    keys = mesh.shape_keys
    rest_verts = _coords(keys.reference_key.data if keys else mesh.vertices)

    if posed_target_mesh is not None:
        if len(posed_target_mesh.data.vertices) != n:
            raise ValueError("posed_target_mesh vertex count must match target mesh (%d)" % n)
        try:
            transform = np.linalg.solve(np.array(mesh_obj.matrix_world), np.array(posed_target_mesh.matrix_world))
        except np.linalg.LinAlgError as err:
            raise ValueError("Cannot capture a corrective on a mesh with zero scale") from err
        posed_verts = _coords(posed_target_mesh.data.vertices) @ transform[:3, :3].T + transform[:3, 3]
    if bound and posed_target_mesh is not None:
        current = _coords(mesh_obj.evaluated_get(graph).data.vertices)
        if len(current) != n:
            raise ValueError("Capture on the base topology. Disable topology-changing modifiers first")
        deltas = _sculpt_deltas(mesh_obj, layer.id_data, graph, posed_verts - current, refresh)
        # The difference already excludes other expressions. Add back the contribution being replaced.
        deltas += _relative_mix(mesh_obj, rest_verts, only=shape_key_name)
    elif bound and len(stack) == 1 and (keys is None or keys.use_relative):
        # Without an external sculpt, the current mix already is the unskinned form of the posed mesh.
        deltas = _relative_mix(mesh_obj, rest_verts)
    else:
        # Legacy explicit armature without a live modifier, or a source-free bake of additional modifiers.
        if posed_target_mesh is None:
            posed_verts = _coords(mesh_obj.evaluated_get(graph).data.vertices)
        deltas = compute_rest_space_corrective(rest_verts, posed_verts, _vertex_skin_matrices(mesh_obj, arm_obj))
    if not np.isfinite(deltas).all():
        raise ValueError("The posed sculpt produced non-finite vertex displacements")
    return rest_verts, deltas
