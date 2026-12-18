# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Clean-room GPL-2.0-or-later Angelo Studio Humanoid Donor Rig & Mesh builder.

Loads Angelo's bundled CC0 seamless quad-topology studio humanoid body (falling back to a
clean procedural humanoid if unavailable), places 52 base deform bones + 12 concentric COR
helper bones directly on exact joint loops with standardized Angelo humanoid bone rolls,
computes edge-graph Laplacian-diffused leak-free skin weights (0% cross-finger bleed), and
wires 8 volume-preserving corrective shape keys with native non-scripted ``AVERAGE`` drivers.
"""

import os

import bpy
import numpy as np
from mathutils import Matrix, Vector

from . import human_base_meshes, rig_transfer_studio_weights as sw_mod, mesh_buffers
from .rig_transfer_studio_weights import (  # noqa: F401
    FINGER_FSETS,
    TOE_FSETS,
    _FINGER_FALLBACK as _FINGER_SPECS,
    add_tube as _add_tube,
)

STUDIO_DONOR_MESH_NAME = "Angelo_Studio_Donor_Body"
STUDIO_DONOR_RIG_NAME = "Angelo_Studio_Donor_Rig"
STUDIO_BASE_BONES = 52
STUDIO_HELPER_BONES = 12
STUDIO_TOTAL_BONES = STUDIO_BASE_BONES + STUDIO_HELPER_BONES
STUDIO_CORRECTIVE_KEYS = 8

_STUDIO_BLEND = "body_male_stylized.blend"


def _load_bundled_studio_mesh(name, target_height):
    """Load Angelo's bundled CC0 seamless quad humanoid body, normalized to Z>=0 and ``target_height``."""
    folder = bpy.utils.system_resource("SCRIPTS", path=human_base_meshes.RELATIVE)
    blend_path = os.path.join(folder, _STUDIO_BLEND) if folder else ""
    if not blend_path or not os.path.isfile(blend_path):
        return None, None, None
    from . import material_display_sync
    before_mats = material_display_sync.known()
    with bpy.data.libraries.load(blend_path, link=False) as (df, dt):
        dt.objects = [n for n in df.objects if ".eye." not in n and "body" in n.lower()]
    material_display_sync.sync_added(before_mats)
    src_obj = next((o for o in dt.objects if o is not None and o.type == "MESH"), None)
    if src_obj is None:
        return None, None, None
    mesh = src_obj.data
    try:
        mesh.name = name
        mesh.materials.clear()
        mesh.animation_data_clear()
        n = len(mesh.vertices)
        buf = np.empty(n * 3, dtype=np.float32)
        mesh_buffers.read_positions(mesh, buf)
        verts = buf.reshape((n, 3)).astype(np.float64)
        z_min, z_max = float(verts[:, 2].min()), float(verts[:, 2].max())
        s = float(target_height) / max(z_max - z_min, 1e-4)
        verts[:, 0] = (verts[:, 0] - float(np.median(verts[:, 0]))) * s
        verts[:, 1] *= s
        verts[:, 2] = (verts[:, 2] - z_min) * s
        mesh_buffers.write_positions(mesh, verts.astype(np.float32).ravel())
        mesh.polygons.foreach_set("use_smooth", [True] * len(mesh.polygons))
        fset_attr = mesh.attributes.get(".sculpt_face_set")
        poly_fsets = None
        if fset_attr is not None and len(fset_attr.data) == len(mesh.polygons):
            poly_fsets = np.empty(len(mesh.polygons), dtype=np.int32)
            fset_attr.data.foreach_get("value", poly_fsets)
        for attr_name in (".sculpt_mask", ".sculpt_face_set", "sharp_face", "crease_edge"):
            a = mesh.attributes.get(attr_name)
            if a is not None:
                try:
                    mesh.attributes.remove(a)
                except (RuntimeError, ValueError):
                    pass
        mesh.update()
        return mesh, verts, poly_fsets
    finally:
        for o in dt.objects:
            if o is not None:
                d = o.data
                bpy.data.objects.remove(o, do_unlink=True)
                if d is not None and d is not mesh and d.users == 0:
                    try:
                        bpy.data.meshes.remove(d)
                    except (RuntimeError, ReferenceError):
                        pass


def _studio_specs_from_face_sets(verts, fs_verts):
    """Build exact 64-bone skeleton (52 base + 12 concentric COR) + roll Z-targets from joint loops."""
    h = max(float(verts[:, 2].max()), 0.4)

    def bc(s1, s2, side=None):
        sh = fs_verts.get(s1, set()) & fs_verts.get(s2, set())
        if side == "L":
            pts = verts[[i for i in sh if verts[i, 0] > 0.003 * h]]
        elif side == "R":
            pts = verts[[i for i in sh if verts[i, 0] < -0.003 * h]]
        else:
            pts = verts[list(sh)] if sh else np.zeros((0, 3))
        if not len(pts):
            return None
        c = pts.mean(axis=0)
        if side is None:
            c[0] = 0.0
        return c

    mirror_l = lambda p: np.array([-p[0], p[1], p[2]], dtype=np.float64)
    waist = bc(258, 259)
    chest_top = bc(259, 6)
    neck_top = 0.5 * (bc(6, 44) + bc(6, 46))
    neck_top[0] = 0.0
    head_top = verts[int(np.argmax(verts[:, 2]))].copy()
    head_top[0] = 0.0
    hip_loop_l = bc(258, 256, "L")
    pelvis_h = np.array([0.0, float(hip_loop_l[1]), float(hip_loop_l[2]) + 0.028 * h])
    pelvis_t = pelvis_h + 0.42 * (waist - pelvis_h)
    spine2_t = waist + 0.50 * (chest_top - waist)

    specs = [
        ("pelvis", pelvis_h, pelvis_t, None, False, True, (0.0, -1.0, 0.0)),
        ("spine_01", pelvis_t, waist.copy(), "pelvis", True, True, (0.0, -1.0, 0.0)),
        ("spine_02", waist.copy(), spine2_t, "spine_01", True, True, (0.0, -1.0, 0.0)),
        ("chest", spine2_t, chest_top, "spine_02", True, True, (0.0, -1.0, 0.0)),
        ("neck", chest_top, neck_top, "chest", True, True, (0.0, -1.0, 0.0)),
        ("head", neck_top, head_top, "neck", True, True, (0.0, -1.0, 0.0)),
    ]

    shoulder_l = 0.52 * bc(259, 260, "L") + 0.48 * bc(260, 263, "L")
    elbow_l, wrist_l = bc(263, 262, "L"), bc(262, 273, "L")
    knuckles_l = {fn: bc(273, fids[0], "L") for fn, fids in FINGER_FSETS.items()}
    palm_tail_l = wrist_l + 0.78 * (np.mean([knuckles_l[k] for k in ("index", "middle", "ring", "pinky")], axis=0) - wrist_l)
    hip_l = np.array([float(hip_loop_l[0]) + 0.005 * h, float(hip_loop_l[1]) + 0.002 * h, float(hip_loop_l[2]) + 0.024 * h])
    knee_l = bc(256, 257, "L")
    ankle_l = 0.55 * bc(257, 288, "L") + 0.45 * bc(288, 316, "L")
    ball_l = bc(316, 317, "L")
    toe_pts_l = verts[[i for fid in TOE_FSETS for i in fs_verts.get(fid, ()) if verts[i, 0] > 0.003 * h]]
    toe_tip_l = np.array([float(ball_l[0]), float(toe_pts_l[:, 1].min()) + 0.006 * h, float(toe_pts_l[:, 2].mean())])

    finger_joints_l = {}
    for fn, (f1, f2, f3) in FINGER_FSETS.items():
        tip_pts = verts[[i for i in fs_verts.get(f3, ()) if verts[i, 0] > 0.003 * h]]
        j3 = tip_pts[int(np.argmin(tip_pts[:, 1] + 0.4 * tip_pts[:, 2]))] if fn == "thumb" else tip_pts[int(np.argmin(tip_pts[:, 2]))]
        finger_joints_l[fn] = (knuckles_l[fn], bc(f1, f2, "L"), bc(f2, f3, "L"), j3)

    corr_centers = {}
    for tag, side in (("L", 1.0), ("R", -1.0)):
        xf = (lambda p: p.copy()) if side > 0 else mirror_l
        clav_h = np.array([side * 0.018 * h, float(chest_top[1]) - 0.006 * h, float(chest_top[2]) - 0.022 * h])
        sh, el, wr, pt = xf(shoulder_l), xf(elbow_l), xf(wrist_l), xf(palm_tail_l)
        hp, kn, an, bl, tt = xf(hip_l), xf(knee_l), xf(ankle_l), xf(ball_l), xf(toe_tip_l)
        u_ua, u_fa, u_th, u_sh = (el - sh), (wr - el), (kn - hp), (an - kn)
        palm_z, thumb_z = (-side, 0.0, 0.0), (-side * 0.72, 0.69, 0.0)

        specs.extend([
            (f"clavicle.{tag}", clav_h, sh, "chest", False, True, (0.0, -1.0, 0.0)),
            (f"upper_arm.{tag}", sh, el, f"clavicle.{tag}", True, True, (0.0, -1.0, 0.0)),
            (f"forearm.{tag}", el, wr, f"upper_arm.{tag}", True, True, (0.0, -1.0, 0.0)),
            (f"hand.{tag}", wr, pt, f"forearm.{tag}", True, True, palm_z),
            (f"thigh.{tag}", hp, kn, "pelvis", False, True, (0.0, 1.0, 0.0)),
            (f"shin.{tag}", kn, an, f"thigh.{tag}", True, True, (0.0, 1.0, 0.0)),
            (f"foot.{tag}", an, bl, f"shin.{tag}", True, True, (0.0, 0.0, 1.0)),
            (f"toe.{tag}", bl, tt, f"foot.{tag}", True, True, (0.0, 0.0, 1.0)),
            # 6 concentric COR helpers per side aligned strictly parallel to their driven limb bones.
            (f"COR_shoulder.{tag}", sh + np.array([0.0, 0.0, 0.003 * h]), sh + np.array([0.0, 0.0, 0.003 * h]) + 0.28 * u_ua, f"clavicle.{tag}", False, True, (0.0, -1.0, 0.0)),
            (f"COR_elbow.{tag}", el + np.array([0.0, 0.002 * h, 0.0]), el + np.array([0.0, 0.002 * h, 0.0]) + 0.26 * u_fa, f"upper_arm.{tag}", False, True, (0.0, -1.0, 0.0)),
            (f"COR_forearm_twist.{tag}", el + 0.45 * u_fa, el + 0.75 * u_fa, f"forearm.{tag}", False, True, (0.0, -1.0, 0.0)),
            (f"COR_wrist_twist.{tag}", el + 0.72 * u_fa, wr, f"forearm.{tag}", False, True, (0.0, -1.0, 0.0)),
            (f"COR_hip.{tag}", hp + np.array([0.0, 0.003 * h, 0.0]), hp + np.array([0.0, 0.003 * h, 0.0]) + 0.22 * u_th, "pelvis", False, True, (0.0, 1.0, 0.0)),
            (f"COR_knee.{tag}", kn + np.array([0.0, -0.002 * h, 0.0]), kn + np.array([0.0, -0.002 * h, 0.0]) + 0.20 * u_sh, f"thigh.{tag}", False, True, (0.0, 1.0, 0.0)),
        ])
        for fn in ("thumb", "index", "middle", "ring", "pinky"):
            js, par = [xf(p) for p in finger_joints_l[fn]], f"hand.{tag}"
            rz = thumb_z if fn == "thumb" else palm_z
            for si in range(3):
                bn = f"{fn}_0{si + 1}.{tag}"
                specs.append((bn, js[si], js[si + 1], par, si > 0, True, rz))
                par = bn
        corr_centers[tag] = {"knee": kn, "elbow": el, "shoulder": sh, "hip": hp}
    return specs, corr_centers


def _wire_cor_constraints(arm_obj):
    """Drive the 12 anatomical COR helper bones using native non-scripted ``COPY_ROTATION`` constraints."""
    for tag in ("L", "R"):
        pairs = (
            (f"COR_shoulder.{tag}", f"upper_arm.{tag}", 0.50, (True, True, True)),
            (f"COR_elbow.{tag}", f"forearm.{tag}", 0.50, (True, True, True)),
            (f"COR_forearm_twist.{tag}", f"hand.{tag}", 0.45, (False, True, False)),
            (f"COR_wrist_twist.{tag}", f"hand.{tag}", 0.75, (False, True, False)),
            (f"COR_hip.{tag}", f"thigh.{tag}", 0.50, (True, True, True)),
            (f"COR_knee.{tag}", f"shin.{tag}", 0.50, (True, True, True)),
        )
        for cor_name, src_bone, infl, axes in pairs:
            pb = arm_obj.pose.bones.get(cor_name)
            if pb is None or src_bone not in arm_obj.pose.bones:
                continue
            con = pb.constraints.new("COPY_ROTATION")
            con.name = "Angelo_COR_Follow"
            con.target, con.subtarget = arm_obj, src_bone
            con.owner_space = con.target_space = "LOCAL"
            con.use_x, con.use_y, con.use_z = axes
            if axes == (False, True, False) and hasattr(con, "euler_order"):
                con.euler_order = "ZXY"
            con.influence = float(infl)


def _install_native_corrective_driver(mesh_obj, key_name, arm_obj, bone_name, axis_type, target_rad):
    """Install a native C++ non-scripted ``AVERAGE`` + clamped Bezier F-Curve corrective driver."""
    sk = mesh_obj.data.shape_keys
    fc = sk.driver_add('key_blocks["%s"].value' % key_name.replace('"', '\\"'))
    for mod in list(fc.modifiers):
        fc.modifiers.remove(mod)
    drv = fc.driver
    drv.type, drv.use_self = "AVERAGE", False
    var = drv.variables.new()
    var.name, var.type = "ang", "TRANSFORMS"
    tgt = var.targets[0]
    tgt.id, tgt.bone_target = arm_obj, bone_name
    # Separate swing about X/Z from twist along the bone. Euler angles can jump by pi during a wrist roll.
    tgt.transform_type, tgt.rotation_mode, tgt.transform_space = axis_type, "SWING_TWIST_Y", "LOCAL_SPACE"
    while len(fc.keyframe_points):
        fc.keyframe_points.remove(fc.keyframe_points[-1])
    pts = [(0.0, 0.0), (target_rad, 1.0)] if target_rad > 0.0 else [(target_rad, 1.0), (0.0, 0.0)]
    for xv, yv in pts:
        kp = fc.keyframe_points.insert(float(xv), float(yv))
        kp.interpolation = "BEZIER"
        kp.handle_left_type = kp.handle_right_type = "AUTO_CLAMPED"
    lim = fc.modifiers.new("LIMITS")
    lim.use_min_y, lim.min_y, lim.use_max_y, lim.max_y = True, 0.0, True, 1.0


def _add_analytical_corrective_keys(mesh_obj, arm_obj, verts, corr_centers, target_height, weights):
    """Author 8 smooth anatomical volume-preserving corrective shape keys wired with native drivers."""
    s = float(target_height) / 1.70
    mesh_obj.shape_key_add(name="Basis", from_mix=False)
    specs = []
    for tag, side in (("L", 1.0), ("R", -1.0)):
        cc = corr_centers[tag]
        specs.extend([
            (f"Corr_Knee_Bend.{tag}", f"shin.{tag}", ("thigh", "shin", "COR_knee"), "ROT_X", 1.65,
             cc["knee"] + np.array([0.0, -0.032 * s, 0.0]), 0.062 * s, (0.0, -0.013 * s, 0.004 * s)),
            (f"Corr_Elbow_Bend.{tag}", f"forearm.{tag}", ("upper_arm", "forearm", "COR_elbow", "COR_forearm_twist"), "ROT_X", 1.65,
             cc["elbow"] + np.array([0.0, 0.024 * s, 0.0]), 0.056 * s, (0.0, 0.009 * s, 0.0)),
            (f"Corr_Shoulder_Raise.{tag}", f"upper_arm.{tag}", ("upper_arm", "clavicle", "COR_shoulder"), "ROT_Z", side * 1.25,
             cc["shoulder"] + np.array([side * 0.012 * s, 0.0, 0.030 * s]), 0.072 * s, (side * 0.005 * s, 0.0, 0.011 * s)),
            (f"Corr_Hip_Flex.{tag}", f"thigh.{tag}", ("thigh", "COR_hip"), "ROT_X", -1.45,
             cc["hip"] + np.array([0.0, 0.055 * s, -0.015 * s]), 0.085 * s, (0.0, 0.014 * s, -0.005 * s)),
        ])
    created = []
    for key_name, bone_name, chain, axis_type, target_rad, center, sigma, push in specs:
        c, p = np.asarray(center, dtype=np.float64), np.asarray(push, dtype=np.float64)
        falloff = np.exp(-np.sum((verts - c[None, :]) ** 2, axis=1) / max(2.0 * sigma * sigma, 1e-12))
        # Close limbs can share a spatial neighbourhood. Fade the correction by how much of this
        # vertex belongs to the moving chain, excluding e.g. the shared pelvis and the other thigh.
        side = bone_name.split(".")[-1]
        influence = sum(weights[f"{part}.{side}"] for part in chain)
        t = np.clip((influence - 0.02) / 0.48, 0.0, 1.0)
        falloff *= t * t * (3.0 - 2.0 * t)
        falloff[falloff < 1e-5] = 0.0
        coords = verts + falloff[:, None] * p[None, :]
        kb = mesh_obj.shape_key_add(name=key_name, from_mix=False)
        kb.value = 0.0
        kb.data.foreach_set("co", coords.astype(np.float32).ravel())
        _install_native_corrective_driver(mesh_obj, key_name, arm_obj, bone_name, axis_type, target_rad)
        created.append(key_name)
    mesh_obj.data.update()
    return created


def build_studio_donor(
    collection, *, mesh_name=STUDIO_DONOR_MESH_NAME, rig_name=STUDIO_DONOR_RIG_NAME,
    target_height=1.70, location=(0.0, 0.0, 0.0), stage_context=None,
):
    """Build clean-room Angelo Studio Humanoid Donor Mesh + Rig (52 base + 12 COR helpers + 8 correctives)."""
    th = max(0.425, min(8.5, float(target_height)))
    scale = th / 1.70
    loc = Vector((float(location[0]), float(location[1]), float(location[2])))
    mesh_data = mesh_obj = arm_data = arm_obj = None
    try:
        mesh_data, verts, poly_fsets = _load_bundled_studio_mesh(mesh_name, th)
        use_bundled = mesh_data is not None and poly_fsets is not None
        if not use_bundled:
            mesh_data, verts = sw_mod.build_fallback_donor(mesh_name, scale)
        mesh_obj = bpy.data.objects.new(mesh_name, mesh_data)
        arm_data = bpy.data.armatures.new(rig_name)
        arm_obj = bpy.data.objects.new(rig_name, arm_data)
        world_mat = Matrix.Translation(loc)
        arm_obj.location = loc
        arm_obj.matrix_world = world_mat.copy()
        if stage_context is not None:
            for db in (mesh_data, arm_data, mesh_obj, arm_obj):
                stage_context.track_id(db)
        collection.objects.link(mesh_obj)
        collection.objects.link(arm_obj)

        if use_bundled:
            fs_verts, vert_fs = sw_mod.extract_face_set_maps(mesh_data, poly_fsets)
            specs, corr_centers = _studio_specs_from_face_sets(verts, fs_verts)
        else:
            vert_fs = None
            specs, corr_centers = sw_mod.fallback_specs(scale)

        from . import action_edit_context, rig_edit
        ctx = action_edit_context._edit_override(stage_context, arm_obj) if stage_context is not None else rig_edit.edit_bones(arm_obj)
        with ctx:
            ebones, created_eb = arm_obj.data.edit_bones, {}
            for bname, head, tail, par_name, use_conn, use_def, roll_z in specs:
                eb = ebones.new(bname)
                eb.head = Vector(tuple(map(float, head)))
                eb.tail = Vector(tuple(map(float, tail)))
                eb.use_deform = bool(use_def)
                eb.align_roll(Vector(tuple(map(float, roll_z))))
                if par_name and par_name in created_eb:
                    eb.parent = created_eb[par_name]
                    eb.use_connect = bool(use_conn)
                created_eb[bname] = eb

        _wire_cor_constraints(arm_obj)
        if use_bundled:
            weights = sw_mod.assign_studio_mesh_weights(mesh_obj, arm_obj, verts, vert_fs)
        else:
            weights = sw_mod.assign_fallback_weights(mesh_obj, arm_obj, verts, scale)
        keys = _add_analytical_corrective_keys(mesh_obj, arm_obj, verts, corr_centers, th, weights)
        if stage_context is not None and getattr(mesh_obj.data, "shape_keys", None) is not None:
            stage_context.track_id(mesh_obj.data.shape_keys)

        mod = mesh_obj.modifiers.new("Armature", "ARMATURE")
        mod.object = arm_obj
        mod.use_deform_preserve_volume = True
        mesh_obj.parent = arm_obj
        mesh_obj.location = (0.0, 0.0, 0.0)
        mesh_obj.matrix_parent_inverse = Matrix.Identity(4)
        mesh_obj.matrix_world = world_mat.copy()
        return mesh_obj, arm_obj, {
            "mesh_name": mesh_obj.name, "rig_name": arm_obj.name,
            "bone_count": len(specs),
            "base_bone_count": sum(1 for b in specs if not b[0].startswith("COR_")),
            "helper_bone_count": sum(1 for b in specs if b[0].startswith("COR_")),
            "corrective_keys": keys, "height_m": round(th, 4),
        }
    except Exception:
        if stage_context is None:
            for obj in (mesh_obj, arm_obj):
                if obj is not None:
                    try:
                        bpy.data.objects.remove(obj, do_unlink=True)
                    except Exception:
                        pass
            for coll, db in ((bpy.data.meshes, mesh_data), (bpy.data.armatures, arm_data)):
                if db is not None:
                    try:
                        coll.remove(db)
                    except Exception:
                        pass
        raise
