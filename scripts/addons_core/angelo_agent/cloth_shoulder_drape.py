# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Relax tension across a raised sleeve before projecting contact corrections."""

from .cloth_face_contacts import resolve_crossings
from .cloth_pose_eval import _query_surface_batch
from .cloth_refit_spec import corrective_key_name


def relax_tension(posed, rest, edges, mobility, target, normals, gaps, clearance, scale):
    """Position-based tensile and bending constraints on a local cloth patch.

    A rotating arm stretches the inside seam while gathering the cap. Only
    edges in tension pull on their endpoints. Weighting by excess strain
    keeps very short stretched edges from losing to longer neighbors.
    Work in the posed frame, where both tension and contacts are measured.
    """
    import numpy as np

    a, b = edges.T
    length = np.linalg.norm(rest[b] - rest[a], axis=1)
    # The short edges on a rolled return lip do not describe cloth strain.
    valid = length > 0.01 * scale
    length, a, b = length[valid], a[valid], b[valid]
    if not len(a) or not np.any(np.linalg.norm(posed[b] - posed[a], axis=1) > 1.5 * length):
        return None
    n = len(posed)

    def reduce_edges(weights):
        return np.bincount(a, weights, minlength=n) + np.bincount(b, weights, minlength=n)

    degree = reduce_edges(np.ones(len(a)))
    bend = (0.15 * mobility * (degree >= 3))[:, None]
    inv_degree = 1.0 / np.maximum(1.0, degree[:, None])
    move = mobility[:, None]
    minimum = np.minimum(gaps, clearance)
    x = posed.copy()
    for _ in range(64):
        vector = x[b] - x[a]
        size = np.maximum(np.linalg.norm(vector, axis=1), 1e-10)
        excess = np.maximum(0.0, size / length - 1.02)
        force = vector * (excess * (1.0 - 1.02 * length / size))[:, None]
        delta = np.column_stack([
            np.bincount(a, f, minlength=n) - np.bincount(b, f, minlength=n) for f in force.T
        ])
        x += 0.43 * move * delta / np.maximum(0.025, reduce_edges(excess))[:, None]
        x += 0.063 * move * (target - x)
        around = np.column_stack([
            np.bincount(a, col[b], minlength=n) + np.bincount(b, col[a], minlength=n) for col in x.T
        ])
        x += bend * (around * inv_degree - x)
        # Slide along the local contact plane. The full body and inner
        # layers are re-evaluated on the deformed mesh after this proposal.
        offset = gaps + np.einsum("ij,ij->i", x - posed, normals)
        x += normals * np.maximum(0.0, minimum - offset)[:, None]
    return x - posed


def shoulder_drape(garment, arm, frame, pose, rotations, surface, rest, posed, edges, mobile, clearance):
    """Propose a unilateral correction for each lifted arm with a strained sleeve."""
    import numpy as np

    paths = getattr(frame, "arm_paths", None)
    if not paths or not rotations or not len(edges):
        return None
    orient = frame.orient
    canonical = orient.to_canonical(rest) if orient is not None and not orient.is_canonical else rest
    existing = getattr(garment.data, "shape_keys", None)
    proposal = None
    for side, sign in (("l", 1), ("r", -1)):
        role = "upper_arm_" + side
        if role not in rotations or side not in paths:
            continue
        if existing and corrective_key_name(pose + "_" + side) in existing.key_blocks:
            continue
        pivot, elbow = paths[side][:2]
        length = np.linalg.norm(elbow - pivot)
        width = abs(pivot[0] - frame.center_x)
        if min(width, length) <= 1e-6:
            continue
        bone = arm.pose.bones[rotations[role][0]]
        joint = np.array(arm.matrix_world @ bone.head)
        axis = np.array(arm.matrix_world @ bone.tail) - joint
        # Under tension the arm is elevated. Avoid pulling fabric through
        # the chest during forward flexion or when the shoulder shrugs.
        if axis[2] < 0.0 or axis[2] - (elbow[2] - pivot[2]) < 0.25 * length:
            continue
        distance = np.linalg.norm(canonical - pivot, axis=1)
        lateral = sign * (canonical[:, 0] - frame.center_x) / width
        influence = np.clip((1.25 - distance / length) * 4.0, 0.0, 1.0)
        influence *= np.clip(2.0 * lateral - 1.0, 0.0, 1.0)
        influence *= mobile
        active = influence > 0
        if not np.any(active & (lateral > 1.25)):
            continue
        patch = edges[active[edges[:, 0]] | active[edges[:, 1]]]
        if not len(patch):
            continue
        rows, mapped = np.unique(patch, return_inverse=True)
        freedom = influence[rows]
        freedom = freedom * freedom * (3.0 - 2.0 * freedom)
        x = posed[rows]
        _, normal, gap, _ = _query_surface_batch(x, surface["bvh"], surface["nbvh"])
        # Draw excess slack toward the moving shoulder joint. A single
        # nearest normal can switch abruptly from chest to arm at the fold.
        inward = joint - x
        radius = np.maximum(np.linalg.norm(inward, axis=1), 1e-8)
        slack = np.clip(gap - 0.045 * length - 1.8 * clearance, 0.0, 0.30 * length)
        target = x + inward * np.minimum(0.5, 1.5 * slack / radius)[:, None]
        shift = relax_tension(x, rest[rows], mapped.reshape(-1, 2), freedom, target, normal, gap, clearance, length)
        if shift is not None:
            if proposal is None:
                proposal = np.zeros_like(posed)
            proposal[rows] += shift
    return proposal


def mobile_cloth(garment, cloth_mask, borders):
    """Protect garment openings, rigid trim and fully pinned vertices."""
    mobile = cloth_mask.copy()
    mobile[borders] = False
    pin = garment.vertex_groups.get("angelo_pin")
    if pin is not None:
        for vertex in garment.data.vertices:
            if any(group.group == pin.index and group.weight >= 1.0 for group in vertex.groups):
                mobile[vertex.index] = False
    return mobile


def initial_drape(garment, arm, frame, label, rotations, surface, rest, vertices, tris,
                  edges, mobile, clearance, inner, has_contacts):
    """Propose a rest or pose correction without changing the scan results."""
    if label == "rest" and not inner and not has_contacts:
        # A crossing between samples on the resting shoulder remains
        # visible when a unilateral lift leaves that side at rest.
        return resolve_crossings(vertices, tris, surface["verts_np"], surface["tris_np"],
                                 (), edges, mobile, clearance)
    if rotations:
        return shoulder_drape(garment, arm, frame, label, rotations, surface, rest,
                              vertices, edges, mobile, clearance)
    return None
