# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Read-only Jolt Rigid-Body World diagnostics, RBW object collection, and fractured-shard Jolt simulation."""

from mathutils import Matrix, Quaternion, Vector
import numpy as np

from .jolt_physics_bridge import (
    JoltBodyDescC,
    JoltPhysicsError,
    JoltWorldSession,
    MOTION_DYNAMIC,
    MOTION_STATIC,
    jolt_backend_public_info,
)
from .jolt_physics_shapes import build_bonded_fracture_graph


def is_compound_child(obj):
    par = getattr(obj, "parent", None)
    if par is None:
        return False
    prb = getattr(par, "rigid_body", None)
    return bool(prb is not None and getattr(prb, "collision_shape", "") == "COMPOUND")


def collect_rbw_objects(rbw):
    """Collect RigidBodyWorld objects in exact ``rigidbody_update_ob_array`` order (excluding compound children)."""
    col = getattr(rbw, "collection", None) if rbw is not None else None
    if col is None:
        return []
    out = []
    seen = set()
    for ob in col.all_objects:
        if getattr(ob, "rigid_body", None) is None or is_compound_child(ob):
            continue
        key = ob.as_pointer() if hasattr(ob, "as_pointer") else ob.name
        if key in seen:
            continue
        seen.add(key)
        out.append(ob)
    return out


def has_animated_kinematic(obj):
    ad = getattr(obj, "animation_data", None)
    if ad is None:
        return False
    if any("rigid_body.kinematic" in getattr(dr, "data_path", "") for dr in getattr(ad, "drivers", ())):
        return True
    act = getattr(ad, "action", None)
    if act is None:
        return False
    for fc in getattr(act, "fcurves", ()):
        if getattr(fc, "data_path", "") == "rigid_body.kinematic":
            return True
    for layer in getattr(act, "layers", ()):
        for strip in getattr(layer, "strips", ()):
            for cb in getattr(strip, "channelbags", ()):
                for fc in getattr(cb, "fcurves", ()):
                    if getattr(fc, "data_path", "") == "rigid_body.kinematic":
                        return True
    return False


def has_animated_ancestor(obj):
    cur = getattr(obj, "parent", None)
    while cur is not None:
        ad = getattr(cur, "animation_data", None)
        if ad is not None and (ad.action is not None or len(getattr(ad, "drivers", ())) > 0 or len(getattr(ad, "nla_tracks", ())) > 0):
            return True
        cur = getattr(cur, "parent", None)
    return False


def resolve_gravity(scene, target_rbw, gravity):
    if gravity is not None:
        return (float(gravity[0]), float(gravity[1]), float(gravity[2]))
    if scene is not None:
        if not getattr(scene, "use_gravity", True):
            return (0.0, 0.0, 0.0)
        g = scene.gravity
        ew = getattr(target_rbw, "effector_weights", None) if target_rbw is not None else None
        scale = (float(getattr(ew, "gravity", 1.0)) * float(getattr(ew, "all", 1.0))) if ew is not None else 1.0
        return (float(g.x) * scale, float(g.y) * scale, float(g.z) * scale)
    return (0.0, 0.0, -9.80665)


def inspect_jolt_world(scene, objects=None):
    """Strictly read-only preflight diagnostics for Angelo Jolt 5.6.0 backend and active scene rigid bodies."""
    info = jolt_backend_public_info()
    rbw = getattr(scene, "rigidbody_world", None) if scene is not None else None
    objs = list(objects) if objects is not None else collect_rbw_objects(rbw)
    active = passive = kinematic = disabled_rb = concave_dynamic = neg_scale = anim_kin = 0
    warnings = []
    for ob in objs:
        if ob.type != "MESH":
            warnings.append(f"non_mesh_object:{ob.name}")
        if ob.matrix_world.determinant() < 0.0:
            neg_scale += 1
        rbo = getattr(ob, "rigid_body", None)
        if rbo is None:
            active += 1
            continue
        if rbo.type == "PASSIVE":
            passive += 1
        elif not getattr(rbo, "enabled", True):
            disabled_rb += 1
            kinematic += 1
        elif getattr(rbo, "kinematic", False) or has_animated_kinematic(ob):
            kinematic += 1
            if has_animated_kinematic(ob):
                anim_kin += 1
        else:
            active += 1
            if getattr(rbo, "collision_shape", "") == "MESH":
                concave_dynamic += 1

    n_cons = n_breakable = skipped_cons = 0
    if rbw is not None and getattr(rbw, "constraints", None) is not None:
        id_map = {(o.as_pointer() if hasattr(o, "as_pointer") else o.name): i for i, o in enumerate(objs)}
        for co in rbw.constraints.all_objects:
            rbc = getattr(co, "rigid_body_constraint", None)
            if rbc is None or not getattr(rbc, "enabled", True):
                continue
            o1, o2 = getattr(rbc, "object1", None), getattr(rbc, "object2", None)
            k1 = (o1.as_pointer() if hasattr(o1, "as_pointer") else o1.name) if o1 is not None else None
            k2 = (o2.as_pointer() if hasattr(o2, "as_pointer") else o2.name) if o2 is not None else None
            if k1 in id_map and k2 in id_map and k1 != k2:
                n_cons += 1
                if getattr(rbc, "use_breaking", False):
                    n_breakable += 1
            else:
                skipped_cons += 1

    pc = getattr(rbw, "point_cache", None) if rbw is not None else None
    sf = int(getattr(pc, "frame_start", getattr(scene, "frame_start", 1))) if scene is not None else 1
    ef = int(getattr(pc, "frame_end", getattr(scene, "frame_end", 250))) if scene is not None else 250
    n_frames = max(1, ef - sf + 1)
    if scene is not None and not getattr(scene, "use_gravity", True):
        warnings.append("scene_gravity_disabled")
    if sf < 1:
        warnings.append("frame_start_below_1_use_keyframes_or_shift_start")
    if neg_scale > 0:
        warnings.append(f"negative_scale_objects:{neg_scale}")
    if skipped_cons > 0:
        warnings.append(f"unresolved_constraints:{skipped_cons}")
    if not info.get("available"):
        rec = "Native Jolt 5.6.0 library is unavailable; check installation."
    elif rbw is not None and objs:
        rec = (
            "Call operation='BAKE_WORLD' (bake_mode='POINT_CACHE') to bake the Rigid Body World."
            if sf >= 1 else "Call operation='BAKE_WORLD' with bake_mode='KEYFRAMES' (frame_start < 1)."
        )
    elif objs:
        rec = "Call operation='SIMULATE' with solver_mode='JOLT' on rigid_objects."
    else:
        rec = "Add Rigid Body physics to mesh objects or pass rigid_objects to operation='SIMULATE'."

    return {
        "backend": info,
        "has_rigid_body_world": rbw is not None,
        "frame_start": sf,
        "frame_end": ef,
        "frames": n_frames,
        "total_bodies": len(objs),
        "active_bodies": active,
        "passive_bodies": passive,
        "kinematic_bodies": kinematic,
        "disabled_bodies": disabled_rb,
        "animated_kinematic_bodies": anim_kin,
        "concave_dynamic_auto_decompose": concave_dynamic,
        "negative_scale_bodies": neg_scale,
        "constraints": n_cons,
        "breakable_constraints": n_breakable,
        "skipped_constraints": skipped_cons,
        "cache_external": bool(getattr(pc, "use_external", False)) if pc is not None else False,
        "estimated_cache_bytes": int(len(objs) * n_frames * 28 + n_frames * 24),
        "warnings": warnings,
        "recommended_action": rec,
    }


def simulate_jolt_shards_geometry(
    shards,
    imp_pt_w,
    impulse_ns,
    f_rad,
    glue_mpa,
    mat_cfg,
    sim_frames,
    ground_z,
    *,
    fps=24.0,
    mw=None,
    substeps=4,
):
    """Simulate fractured shards with native Jolt 5.6.0 convex-hull collisions + bonded stress graph."""
    n = len(shards)
    if n == 0 or int(sim_frames) <= 0:
        return 0, 0, n, None
    density = float(mat_cfg["density"])
    restit = float(mat_cfg["restitution"])
    fric = float(mat_cfg["friction"])
    mw_use = mw if mw is not None else Matrix.Identity(4)

    centers_w = [sh["center_w"] for sh in shards]
    radii_w = [sh["radius_w"] for sh in shards]
    bboxes_w = [sh["bbox_w"] for sh in shards] if all("bbox_w" in sh for sh in shards) else None
    shared_pairs = []
    if all("site_idx" in sh and "nbr_faces" in sh for sh in shards):
        site_to_idx = {int(sh["site_idx"]): idx for idx, sh in enumerate(shards)}
        seen_p = set()
        for i, sh in enumerate(shards):
            for nj, (area_w, mid_w) in sh["nbr_faces"].items():
                j = site_to_idx.get(int(nj))
                if j is None or j == i:
                    continue
                pair = (i, j) if i < j else (j, i)
                if pair in seen_p:
                    continue
                seen_p.add(pair)
                shared_pairs.append((pair[0], pair[1], max(1e-4, float(area_w)), mid_w))
    max_b = max(256, n + 16)

    def _run_shards(p_cap, c_cap):
        with JoltWorldSession(
            gravity=(0.0, 0.0, -9.80665), max_bodies=max_b,
            max_body_pairs=p_cap, max_contact_constraints=c_cap, num_velocity_steps=10,
        ) as sess:
            body_ids = []
            for sh in shards:
                c_w = sh["center_w"]
                pts = np.asarray([(mw_use @ v - c_w) for v in sh["verts"]], dtype=np.float32)
                sid = sess.shape_convex_hull(pts, convex_radius=0.002)
                bd = JoltBodyDescC()
                bd.shape_id = sid
                bd.motion_type = MOTION_DYNAMIC
                bd.use_ccd = 1
                bd.allow_sleeping = 1
                bd.collision_mask = 1
                bd.pos[0], bd.pos[1], bd.pos[2] = float(c_w.x), float(c_w.y), float(c_w.z)
                bd.rot_wxyz[0] = 1.0
                bd.mass = max(0.05, max(1e-4, float(sh["volume_w"])) * density)
                bd.friction = fric
                bd.restitution = restit
                bd.linear_damping = 0.02
                bd.angular_damping = 0.05
                bd.gravity_factor = 1.0
                body_ids.append(sess.add_body(bd))

            gsid = sess.shape_box(500.0, 500.0, 0.5, convex_radius=0.005)
            gd = JoltBodyDescC()
            gd.shape_id = gsid
            gd.motion_type = MOTION_STATIC
            gd.collision_mask = 0xFFFFFFFF
            gd.pos[0], gd.pos[1], gd.pos[2] = 0.0, 0.0, float(ground_z) - 0.5
            gd.rot_wxyz[0] = 1.0
            gd.friction = fric
            gd.restitution = restit
            sess.add_body(gd)

            bond_descs = build_bonded_fracture_graph(
                centers_w, radii_w, body_ids, glue_mpa=float(glue_mpa),
                bboxes_w=bboxes_w, shared_face_pairs=shared_pairs or None,
            )
            bond_pairs = []
            for bd in bond_descs:
                if sess.add_constraint(bd) >= 0:
                    bond_pairs.append((int(bd.body1_idx), int(bd.body2_idx)))

            if abs(float(impulse_ns)) > 1e-8:
                sess.apply_radial_impulse(
                    (float(imp_pt_w.x), float(imp_pt_w.y), float(imp_pt_w.z)),
                    float(f_rad), float(impulse_ns), upward_lift=0.12,
                )

            out_pos, out_rot, out_brk, stats = sess.step_frames(
                int(sim_frames) + 1, frame_dt=1.0 / max(1.0, float(fps)), substeps_per_frame=max(2, int(substeps)),
            )
            return out_pos, out_rot, out_brk, stats, bond_pairs

    try:
        out_pos, out_rot, out_brk, stats, bond_pairs = _run_shards(max(2048, max_b * 8), max(2048, max_b * 4))
    except JoltPhysicsError as err:
        if err.error_code in (1, 2, 3, 4, 5, 6, 7) and not err.cancelled:
            out_pos, out_rot, out_brk, stats, bond_pairs = _run_shards(
                min(262144, max(8192, err.max_body_pairs * 4)),
                min(131072, max(8192, err.max_contact_constraints * 4)),
            )
        else:
            raise

    for i, sh in enumerate(shards):
        fin_p = out_pos[-1, i]
        sh["offset_w"] = Vector((float(fin_p[0]), float(fin_p[1]), float(fin_p[2]))) - sh["center_w"]
        q = Quaternion((float(out_rot[-1, i, 0]), float(out_rot[-1, i, 1]), float(out_rot[-1, i, 2]), float(out_rot[-1, i, 3])))
        q.normalize()
        axis, ang = q.to_axis_angle()
        sh["rot_w"] = axis * ang
        sh["quat_w"] = q
        sh["traj_pos_w"] = out_pos[:, i, :]
        sh["traj_rot_wxyz"] = out_rot[:, i, :]

    parent = list(range(n))
    def _find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x
    for idx_b, (bi, bj) in enumerate(bond_pairs):
        if idx_b < len(out_brk) and int(out_brk[idx_b]) < 0:
            ri, rj = _find(bi), _find(bj)
            if ri != rj:
                parent[rj] = ri
    clusters = len({_find(i) for i in range(n)})
    return int(stats["broken_bonds_total"]), int(stats["intact_bonds_final"]), clusters, stats
