# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unilateral L/R pose-driven corrective Shape Keys with non-stacking progression hat F-Curves.

Fixes two major corrective defects:
1. Bilateral pose splitting: bilateral poses (e.g. ``arms_raised``, ``crouch_bend``, ``deep_squat``)
   split into smooth midline-masked ``_l`` and ``_r`` corrective keys driven by their respective
   left/right bones so lifting one arm never fires the opposite side.
2. Non-stacking progression curves: same-axis pose progressions (``stride_step -> crouch_bend ->
   seated_chair -> deep_squat`` and ``arms_raised -> arm_overhead``) use piecewise-linear hat
   F-Curves (partition of unity) driven by 100% native ``AVERAGE`` drivers (zero ``SCRIPTED``).

Lazy-imports ``bpy`` and ``numpy`` so ``compute_progression_hat_points`` is host-testable.
"""

import math

from .cloth_refit_pose_spec import BILATERAL_POSE_ROLES, POSE_PROGRESSION_FAMILIES
from .cloth_refit_spec import corrective_key_name
from .cloth_refit_state import read_key_block_coords, write_key_block_coords


def _hat_at_angle(peak, samples):
    """Return a linear peak bounded by the closest distinct angles on this side of rest.

    Two poses can yield the same Euler channel even when their orientations
    differ. Sub-degree differences must not collapse the peak into a spike.
    The last sample holds its correction beyond the tested range.
    """
    lower, upper = 0.0, None
    for angle in samples:
        if peak * angle <= 0.0 or abs(angle - peak) < math.radians(1.0):
            continue
        if abs(lower) < abs(angle) < abs(peak):
            lower = angle
        elif abs(angle) > abs(peak) and (upper is None or abs(angle) < abs(upper)):
            upper = angle
    points = [(lower, 0.0), (peak, 1.0)]
    if upper is not None:
        points.append((upper, 0.0))
    return sorted(points)


def compute_progression_hat_points(angles_by_key):
    """Compute non-overlapping linear driver curves for distinct poses along one bone axis."""
    valid = [(str(k), float(rad)) for k, rad in angles_by_key if abs(float(rad)) > 1e-4]
    angles = [rad for _, rad in valid]
    return {k: _hat_at_angle(rad, angles) for k, rad in valid}


def sample_driver_angles(pose_rows):
    """Record local XYZ rotations for every tested bone, including poses with no clipping.

    A secondary bone can trigger another pose's primary driver. For example,
    raising an arm also rotates the clavicle that drives a shrug correction.
    Clean samples must remain neutral even when a neighboring pose gains a key.
    """
    samples = {}
    for row in pose_rows:
        for bone, quat in row["role_quats"].values():
            for axis, angle in enumerate(quat.to_euler("XYZ")):
                samples.setdefault((bone, axis), set()).add(float(angle))
    return samples


def contact_fractions(depths, pushes):
    """Limit the final correction to actual penetration plus a small settling margin.

    A full clearance push in a tight fold can transfer a hit to the opposite
    surface. Use the measured world-space depth and allow 0.3 mm beyond it
    for the next evaluation. Scaling the fraction in rest space also works
    on nonuniformly scaled clothes. Leave clean neighbors alone.
    """
    import numpy as np

    lengths = np.linalg.norm(pushes, axis=1)
    fraction = np.minimum(1.0, (depths + 0.0003) / np.maximum(lengths, 1e-9))
    return np.where(depths > 0.0, fraction, 0.0)


def pending_samples(rows, poses, frames):
    """Pick unresolved samples, retaining the full list when only rest was dirty."""
    pending = [row["pose"] for row in rows if row["clipped_verts"] or row["max_penetration_mm"]]
    return ([p for p in pending if p in poses] or poses,
            [int(p[6:]) for p in pending if p.startswith("frame_")] or frames)


class CorrectiveHistory:
    """Retain one best set of shape coordinates per unresolved pose.

    Different poses can converge on different passes. A projection that
    clears the shoulder can push cloth into the armpit on the next pass.
    Only changed vertices of the affected keys need to be saved. Drivers,
    Basis and unrelated shape keys stay untouched.
    """

    def __init__(self):
        self._best = {}
        self._stalled = 0

    def observe(self, keys, registry, rows):
        """Return whether another projection is useful, stopping after four stalled passes."""
        import numpy as np

        basis = None
        improved = False
        pending = False
        for row in rows:
            pid = row["pose"]
            names = tuple(name for name, entry in registry.items() if entry[0] == pid)
            if not names:
                continue
            loss = row["contact_loss"]
            if loss == 0.0:
                if self._best.pop(pid, None) is not None:
                    improved = True
                continue
            pending = True
            previous = self._best.get(pid)
            if previous and names == tuple(previous[1]) and loss >= previous[0]:
                continue
            improved = True
            if basis is None:
                basis = np.empty((len(keys.key_blocks[0].data), 3), dtype=np.float32)
                keys.key_blocks[0].data.foreach_get("co", basis.ravel())
            saved = {}
            for name in names:
                coords = np.empty_like(basis)
                keys.key_blocks[name].data.foreach_get("co", coords.ravel())
                idx = np.flatnonzero(np.any(coords != basis, axis=1)).astype(np.int32)
                saved[name] = (idx, coords[idx])
            self._best[pid] = (loss, saved)
        self._stalled = 0 if improved else self._stalled + 1
        return pending and self._stalled < 4

    def restore(self, keys):
        """Restore only the best coordinates before verifying the entire pose battery."""
        if not self._best:
            return
        basis = read_key_block_coords(keys.key_blocks[0], len(keys.key_blocks[0].data))
        for _, saved in self._best.values():
            for name, (idx, selected) in saved.items():
                coords = basis.copy()
                coords[idx] = selected
                write_key_block_coords(keys.key_blocks[name], coords)
        self._best.clear()
        keys.update_tag()


def eval_hat_curve(pts, x):
    """Evaluate a piecewise-linear ``CONSTANT``-extrapolated F-Curve defined by ``pts`` at ``x``."""
    if not pts:
        return 0.0
    if x <= pts[0][0]:
        return float(pts[0][1])
    if x >= pts[-1][0]:
        return float(pts[-1][1])
    for i in range(len(pts) - 1):
        x0, y0 = pts[i]
        x1, y1 = pts[i + 1]
        if x0 <= x <= x1:
            t = (x - x0) / max(x1 - x0, 1e-12)
            return float(y0 + t * (y1 - y0))
    return float(pts[-1][1])


def _dominant_euler_axis(q_local):
    euler = q_local.to_euler("XYZ")
    axis_i = max(range(3), key=lambda k: abs(float(euler[k])))
    return axis_i, float(euler[axis_i])


def _write_native_driver(sk, kname, armature_obj, bone_name, axis_i, pts):
    """Install a 100% native ``AVERAGE`` driver with explicit piecewise-linear ``pts`` (zero SCRIPTED)."""
    import bpy

    dpath = 'key_blocks["%s"].value' % bpy.utils.escape_identifier(kname)
    anim = sk.animation_data
    if anim is not None:
        for fc in list(anim.drivers):
            if fc.data_path == dpath:
                anim.drivers.remove(fc)
    fc = sk.driver_add(dpath)
    for mod in list(fc.modifiers):
        fc.modifiers.remove(mod)
    fc.extrapolation = "CONSTANT"
    fc.keyframe_points.add(len(pts))
    for i, (px, py) in enumerate(pts):
        kp = fc.keyframe_points[i]
        kp.co = (float(px), float(py))
        kp.interpolation = "LINEAR"
    fc.update()

    drv = fc.driver
    drv.type = "AVERAGE"
    drv.use_self = False
    var = drv.variables.new()
    var.name = "ang"
    var.type = "TRANSFORMS"
    tgt = var.targets[0]
    tgt.id = armature_obj
    tgt.bone_target = bone_name
    tgt.transform_type = ("ROT_X", "ROT_Y", "ROT_Z")[axis_i]
    tgt.transform_space = "LOCAL_SPACE"
    tgt.rotation_mode = "XYZ"


def _upsert_key_block(garment_obj, kname, delta_local, context=None):
    """Create or accumulate ``delta_local`` onto corrective shape key ``kname`` (relative to Basis)."""
    import numpy as np

    if not np.all(np.isfinite(delta_local)):
        raise ValueError("Non-finite corrective shape-key delta")
    n = len(garment_obj.data.vertices)
    if garment_obj.data.shape_keys is None:
        garment_obj.shape_key_add(name="Basis", from_mix=False)
    sk = garment_obj.data.shape_keys
    if context is not None and hasattr(context, "track_id"):
        context.track_id(sk)

    kb = sk.key_blocks.get(kname)
    is_new = kb is None
    if is_new:
        kb = garment_obj.shape_key_add(name=kname, from_mix=False)
    kb.slider_min = 0.0
    kb.slider_max = 1.0
    kb.value = 0.0
    ref_blk = sk.key_blocks[0] if is_new else kb
    write_key_block_coords(kb, read_key_block_coords(ref_blk, n) + delta_local)
    return sk, kb


def _canonical_side_masks(g_world, body_frame):
    """Smooth left/right vertex masks ``(w_l, w_r)`` across the avatar midline in canonical space."""
    import numpy as np

    orient = getattr(body_frame, "orient", None)
    vc = orient.to_canonical(g_world) if (orient is not None and not orient.is_canonical) else np.asarray(g_world, dtype=np.float64)
    dx = vc[:, 0] - float(body_frame.center_x)
    band = max(0.025 * float(body_frame.height), 0.025)
    w_l = np.clip((dx + band) / (2.0 * band), 0.0, 1.0)
    return w_l, (1.0 - w_l)


def create_pose_corrective_keys(
    garment_obj,
    armature_obj,
    pose_id,
    bone_name,
    q_local,
    delta_local,
    *,
    role_quats=None,
    body_frame=None,
    g_world_rest=None,
    driver_registry=None,
    driver_samples=None,
    context=None,
):
    """Create or refine unilateral L/R or single pose-driven corrective keys and reshape progression hats.

    ``driver_samples`` is fixed at the initial sweep. Its angles determine all
    breakpoints before the first key is written. The per-repair registry
    lets subsequent passes refine coordinates without recreating drivers.
    """
    import numpy as np

    if armature_obj is None or not bone_name or q_local is None:
        return []
    if float(np.max(np.linalg.norm(delta_local, axis=1))) <= 1e-6:
        return []

    created = []
    bilat = BILATERAL_POSE_ROLES.get(pose_id)
    can_split = (
        bilat is not None
        and role_quats is not None
        and body_frame is not None
        and g_world_rest is not None
        and bilat[0] in role_quats
        and bilat[1] in role_quats
        and role_quats[bilat[0]][0] != role_quats[bilat[1]][0]
    )

    specs = []
    if can_split:
        w_l, w_r = _canonical_side_masks(g_world_rest, body_frame)
        b_l, q_l = role_quats[bilat[0]]
        b_r, q_r = role_quats[bilat[1]]
        d_l = delta_local * w_l[:, None]
        d_r = delta_local * w_r[:, None]
        if float(np.max(np.linalg.norm(d_l, axis=1))) > 1e-6:
            specs.append((corrective_key_name(pose_id + "_l"), "l", b_l, q_l, d_l))
        if float(np.max(np.linalg.norm(d_r, axis=1))) > 1e-6:
            specs.append((corrective_key_name(pose_id + "_r"), "r", b_r, q_r, d_r))
    else:
        specs.append((corrective_key_name(pose_id), "", bone_name, q_local, delta_local))

    sk_ref = None
    for kname, side_tag, bname, qloc, dloc in specs:
        axis_i, signed_rad = _dominant_euler_axis(qloc)
        if abs(signed_rad) <= 1e-3:
            continue
        sk_ref, _kb = _upsert_key_block(garment_obj, kname, dloc, context=context)
        if driver_registry is None or kname not in driver_registry:
            samples = driver_samples.get((bname, axis_i), ()) if driver_samples else ()
            pts = _hat_at_angle(signed_rad, samples)
            _write_native_driver(sk_ref, kname, armature_obj, bname, axis_i, pts)
            if driver_registry is not None:
                driver_registry[kname] = (pose_id, side_tag, bname, axis_i, signed_rad)
        created.append(kname)

    if sk_ref is not None:
        if driver_registry and driver_samples is None:
            _reshape_progression_drivers(sk_ref, armature_obj, driver_registry)
        sk_ref.update_tag()
    return created


def _reshape_progression_drivers(sk, armature_obj, driver_registry):
    """Rewrite same-family, same-bone/axis/sign corrective drivers into non-overlapping hat F-Curves."""
    for family in POSE_PROGRESSION_FAMILIES:
        fam_set = set(family)
        groups = {}
        for kname, (pid, side_tag, bname, axis_i, signed_rad) in driver_registry.items():
            if pid in fam_set and kname in sk.key_blocks:
                sgn = 1 if signed_rad >= 0.0 else -1
                groups.setdefault((side_tag, bname, axis_i, sgn), []).append((kname, signed_rad))
        for (_side, bname, axis_i, _sgn), members in groups.items():
            if len(members) < 2:
                continue
            hats = compute_progression_hat_points(members)
            for kname, pts in hats.items():
                _write_native_driver(sk, kname, armature_obj, bname, axis_i, pts)


def _create_corrective_shape_key(garment_obj, armature_obj, pose_id, bone_name, q_local, delta_local, context=None):
    """Backwards-compatible single-key wrapper returning the created corrective key name, or None."""
    keys = create_pose_corrective_keys(
        garment_obj, armature_obj, pose_id, bone_name, q_local, delta_local, context=context,
    )
    return keys[0] if keys else None
