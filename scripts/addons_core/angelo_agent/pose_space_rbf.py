# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pose-space RBF corrective shapes with rest-space LBS sculpt conversion and L<->R mirroring."""

import json
import math

from .pose_space_sculpt import capture_deltas, compute_rest_space_corrective as compute_rest_space_corrective
from .char_precision_spec import RBF_KERNELS, RBF_META_PROP
from .render_extensions import frame_change_contract
from .ui_text import n_

RBF_POSES_PROP = "angelo_rbf_poses"
RBF_BAKE_REFUSAL = n_("Pose-space RBF correctives on {objects} update on frame change, which playback would "
                      "change: bake or mute those correctives before baking autofocus")
_RBF_UPDATING = False
_RBF_TABLE_CACHE = {}  # (id(mesh_data), raw_json) -> parsed list


def normalize_quat(q):
    import numpy as np
    arr = np.asarray(q, dtype=np.float64).reshape(4)
    n = float(np.linalg.norm(arr))
    if n < 1e-12:
        return np.array([1.0, 0.0, 0.0, 0.0], dtype=np.float64)
    arr = arr / n
    return -arr if arr[0] < 0.0 else arr


def mirror_quat_x(q):
    """Mirror a bone local rotation quaternion across the YZ plane (X -> -X)."""
    qn = normalize_quat(q)
    return normalize_quat([qn[0], qn[1], -qn[2], -qn[3]])


def quat_geodesic_angle(q1, q2):
    """Exact antipodal-safe geodesic rotation angle in radians [0, pi]."""
    import numpy as np
    a, b = normalize_quat(q1), normalize_quat(q2)
    return 2.0 * math.acos(min(1.0, max(-1.0, abs(float(np.dot(a, b))))))


def _rbf_phi(r, radius_rad, kernel):
    u = float(r) / max(1e-3, float(radius_rad))
    if kernel == "MULTIQUADRIC":
        return math.sqrt(1.0 + u * u)
    if kernel == "INVERSE_MULTIQUADRIC":
        return 1.0 / math.sqrt(1.0 + u * u)
    return math.exp(-(u * u))


def solve_rbf_weights(pose_quats, query_quat, *, kernel="GAUSSIAN", radius_rad=0.7854, ridge=1e-4):
    """Evaluate smooth RBF activation weights for each authored pose in ``pose_quats`` at ``query_quat``."""
    import numpy as np
    if kernel not in RBF_KERNELS:
        raise ValueError("Unknown RBF kernel %r" % (kernel,))
    n_poses = len(pose_quats)
    if n_poses == 0:
        return np.zeros(0, dtype=np.float64)
    rest_q = np.array([1.0, 0.0, 0.0, 0.0], dtype=np.float64)
    centers = [rest_q] + [normalize_quat(q) for q in pose_quats]
    m = len(centers)
    K = np.array([[_rbf_phi(quat_geodesic_angle(ci, cj), radius_rad, kernel) for cj in centers] for ci in centers], dtype=np.float64)
    K += np.eye(m, dtype=np.float64) * float(ridge)
    Y = np.zeros((m, n_poses), dtype=np.float64)
    for k in range(n_poses):
        Y[k + 1, k] = 1.0
    coeffs = np.linalg.solve(K, Y)
    q = normalize_quat(query_quat)
    if quat_geodesic_angle(q, rest_q) < 1e-4:
        return np.zeros(n_poses, dtype=np.float64)
    phi_q = np.array([_rbf_phi(quat_geodesic_angle(q, c), radius_rad, kernel) for c in centers], dtype=np.float64)
    return np.clip(phi_q @ coeffs, 0.0, 1.0)


def mirror_corrective_deltas_x(rest_verts, deltas, *, tol_m=0.02):
    """Mirror per-vertex rest-space corrective deltas across the YZ plane (X -> -X) via KDTree."""
    import numpy as np
    r, d = np.asarray(rest_verts, dtype=np.float64), np.asarray(deltas, dtype=np.float64)
    n, out = len(r), np.zeros_like(d)
    active = np.flatnonzero(np.einsum("ij,ij->i", d, d) >= 1e-12) if n else ()
    if len(active) == 0:
        return out, 0
    matched = 0
    try:
        from mathutils.kdtree import KDTree
    except ImportError:
        KDTree = None
    if KDTree is not None:
        kd, tol = KDTree(n), float(tol_m)
        for idx in range(n):
            kd.insert((float(r[idx, 0]), float(r[idx, 1]), float(r[idx, 2])), idx)
        kd.balance()
        for i in active:
            _co, j, dist = kd.find((-float(r[i, 0]), float(r[i, 1]), float(r[i, 2])))
            if j is not None and dist <= tol:
                out[j], matched = (-d[i, 0], d[i, 1], d[i, 2]), matched + 1
        return out, matched
    tol2 = float(tol_m) ** 2
    for i in active:
        dist2 = np.sum((r - np.array([[-r[i, 0], r[i, 1], r[i, 2]]], dtype=np.float64)) ** 2, axis=1)
        j = int(np.argmin(dist2))
        if float(dist2[j]) <= tol2:
            out[j], matched = (-d[i, 0], d[i, 1], d[i, 2]), matched + 1
    return out, matched


def _mirror_bone_name(name):
    for a, b in ((".L", ".R"), ("_L", "_R"), ("-L", "-R"), (".l", ".r"), ("_l", "_r"), ("-l", "-r")):
        for src, dst in ((a, b), (b, a)):
            if name.endswith(src):
                return name[:-len(src)] + dst
    for a, b in (("Left", "Right"), ("left", "right"), ("L_", "R_"), ("l_", "r_"), ("L.", "R."), ("l.", "r.")):
        for src, dst in ((a, b), (b, a)):
            if name.startswith(src):
                return dst + name[len(src):]
        for src, dst in ((a, b), (b, a)):
            if name.endswith(src):
                return name[:-len(src)] + dst
    for a, b in (("Left", "Right"), ("left", "right"), ("_L_", "_R_"), (".L.", ".R.")):
        for src, dst in ((a, b), (b, a)):
            if src in name:
                return name.replace(src, dst, 1)
    return name


def _bone_local_quat(arm_obj, bone_name):
    pbone = arm_obj.pose.bones.get(bone_name)
    if pbone is None:
        raise ValueError("Bone %r not found on armature %r" % (bone_name, arm_obj.name))
    q = pbone.matrix_basis.to_quaternion()
    return [float(q.w), float(q.x), float(q.y), float(q.z)]


def _read_rbf_table(mesh_obj):
    data = getattr(mesh_obj, "data", None)
    raw = (data.get(RBF_META_PROP) or data.get(RBF_POSES_PROP) if data is not None else None) or mesh_obj.get(RBF_POSES_PROP)
    if not raw:
        return []
    raw_str = str(raw)
    cache_key = (id(data) if data is not None else id(mesh_obj), raw_str)
    if (cached := _RBF_TABLE_CACHE.get(cache_key)) is not None:
        return list(cached)
    try:
        parsed = json.loads(raw_str)
        out = parsed if isinstance(parsed, list) else []
    except Exception:
        out = []
    if len(_RBF_TABLE_CACHE) > 256:
        _RBF_TABLE_CACHE.clear()
    _RBF_TABLE_CACHE[cache_key] = tuple(out)
    return list(out)


def _write_rbf_table(mesh_obj, entries):
    raw = json.dumps(entries)
    mesh_obj.data[RBF_META_PROP] = mesh_obj.data[RBF_POSES_PROP] = raw
    _RBF_TABLE_CACHE[(id(mesh_obj.data), raw)] = tuple(entries)


def _shape_key_is_animated_or_driven(sk, sk_name):
    if (ad := getattr(sk, "animation_data", None)) is None:
        return False
    dp = f'key_blocks["{sk_name.replace(chr(34), chr(92) + chr(34))}"].value'
    if any(getattr(d, "data_path", "") == dp for d in (getattr(ad, "drivers", ()) or ())):
        return True
    if (act := getattr(ad, "action", None)) is not None:
        from .action_object import _fcurves
        return any(getattr(fc, "data_path", "") == dp for fc in _fcurves(act))
    return False


def _next_unique_corrective_name(mesh_obj, bone_name):
    base = f"Corr_{bone_name}"
    existing = set()
    sk = getattr(getattr(mesh_obj, "data", None), "shape_keys", None)
    if sk is not None:
        existing.update(sk.key_blocks.keys())
    existing.update(str(e.get("shape_key", "")) for e in _read_rbf_table(mesh_obj))
    if base not in existing:
        return base
    idx = 2
    while f"{base}_{idx}" in existing:
        idx += 1
    return f"{base}_{idx}"


def _is_multiaxis_quat(q, threshold_deg=5.0):
    from mathutils import Quaternion

    qn = normalize_quat(q)
    eul = Quaternion((float(qn[0]), float(qn[1]), float(qn[2]), float(qn[3]))).to_euler("XYZ")
    return sum(1 for a in (eul.x, eul.y, eul.z) if abs(math.degrees(float(a))) > float(threshold_deg)) >= 2


def _remove_shape_key_driver(mesh_obj, sk_name):
    sk = mesh_obj.data.shape_keys
    if sk is None or sk_name not in sk.key_blocks:
        return
    path = 'key_blocks["%s"].value' % sk_name.replace('"', '\\"')
    try:
        sk.driver_remove(path)
    except Exception:
        pass


def _install_rbf_driver(mesh_obj, sk_name, arm_obj, bone_name, target_quat, radius_rad):
    """Install a non-scripted native C++ Blender driver (``AVERAGE`` + smooth F-Curve) for ``sk_name``."""
    from mathutils import Quaternion

    sk = mesh_obj.data.shape_keys
    if sk is None or sk_name not in sk.key_blocks:
        return False
    path = 'key_blocks["%s"].value' % sk_name.replace('"', '\\"')
    sk.driver_remove(path)
    fc = sk.driver_add(path)
    for mod in list(fc.modifiers):
        fc.modifiers.remove(mod)
    drv = fc.driver
    drv.type = "AVERAGE"
    drv.use_self = False

    # Select the dominant local Euler axis of target_quat for native non-scripted C++ driver evaluation.
    qn = normalize_quat(target_quat)
    eul = Quaternion((float(qn[0]), float(qn[1]), float(qn[2]), float(qn[3]))).to_euler("XYZ")
    axes = (("ROT_X", float(eul.x)), ("ROT_Y", float(eul.y)), ("ROT_Z", float(eul.z)))
    dom_type, dom_val = max(axes, key=lambda item: abs(item[1]))
    if abs(dom_val) < 0.05:
        dom_val = max(0.25, float(radius_rad))

    var = drv.variables.new()
    var.name, var.type = "ang", "TRANSFORMS"
    tgt = var.targets[0]
    tgt.id, tgt.bone_target = arm_obj, bone_name
    tgt.transform_type, tgt.rotation_mode, tgt.transform_space = dom_type, "XYZ", "LOCAL_SPACE"

    # Build smooth Hermite F-Curve mapping rest (0 rad -> 0.0) to authored pose (dom_val -> 1.0), clamped [0, 1].
    while len(fc.keyframe_points):
        fc.keyframe_points.remove(fc.keyframe_points[-1])
    pts = [(0.0, 0.0), (dom_val, 1.0)] if dom_val > 0.0 else [(dom_val, 1.0), (0.0, 0.0)]
    for x_val, y_val in pts:
        kp = fc.keyframe_points.insert(x_val, y_val)
        kp.interpolation = "BEZIER"
        kp.handle_left_type = kp.handle_right_type = "AUTO_CLAMPED"
    lim = fc.modifiers.new("LIMITS")
    lim.use_min_y, lim.min_y, lim.use_max_y, lim.max_y = True, 0.0, True, 1.0
    return True


def _write_shape_key_deltas(mesh_obj, key_name, rest_verts, deltas):
    import numpy as np
    if mesh_obj.data.shape_keys is None:
        mesh_obj.shape_key_add(name="Basis", from_mix=False)
    kb = mesh_obj.data.shape_keys.key_blocks.get(key_name) or mesh_obj.shape_key_add(name=key_name, from_mix=False)
    kb.value = 0.0
    kb.data.foreach_set("co", np.asarray(rest_verts + deltas, dtype=np.float32).ravel())
    return kb


def capture_pose_rbf_corrective(
    mesh_obj, arm_obj, bone_name, *, shape_key_name="", kernel="GAUSSIAN",
    radius_deg=45.0, posed_target_mesh=None, mirror_x=False, mirror_bone_name=None,
    mirror_key_name=None, apply_drivers=True, defer_handler=False, armature_name_override=None,
    view_layer=None, update=None, replace_existing=False,
):
    """Capture posed corrective into a rest-space Shape Key, record RBF pose entry, and optionally mirror L<->R."""
    import bpy
    import numpy as np

    if mesh_obj is None or mesh_obj.type != "MESH":
        raise ValueError("Pose-Space RBF requires a MESH target")
    if arm_obj is None or arm_obj.type != "ARMATURE":
        raise ValueError("Pose-Space RBF requires a bound ARMATURE object")
    if bone_name not in arm_obj.pose.bones:
        raise ValueError("Bone %r not found on armature %r" % (bone_name, arm_obj.name))

    mesh = mesh_obj.data
    n = len(mesh.vertices)
    if n == 0:
        raise ValueError("Target mesh has no vertices")

    shape_key_name = str(shape_key_name or "").strip()
    if not shape_key_name:
        shape_key_name = _next_unique_corrective_name(mesh_obj, bone_name)
    elif not replace_existing and shape_key_name == "Corr_Pose_RBF":
        # Avoid silently overwriting an existing default-named corrective on repeated captures.
        existing = {e.get("shape_key") for e in _read_rbf_table(mesh_obj)}
        if shape_key_name in existing:
            shape_key_name = _next_unique_corrective_name(mesh_obj, bone_name)

    layer = view_layer if view_layer is not None else bpy.context.view_layer
    rest_verts, deltas = capture_deltas(mesh_obj, arm_obj, posed_target_mesh, shape_key_name, layer, update)
    _write_shape_key_deltas(mesh_obj, shape_key_name, rest_verts, deltas)

    arm_label = armature_name_override or arm_obj.name
    q_pose = _bone_local_quat(arm_obj, bone_name)
    rad = math.radians(max(5.0, min(180.0, float(radius_deg))))
    table = [e for e in _read_rbf_table(mesh_obj) if e.get("shape_key") != shape_key_name]
    table.append({
        "shape_key": shape_key_name, "bone": bone_name, "armature": arm_label,
        "quat": [round(c, 6) for c in q_pose], "kernel": kernel, "radius_rad": round(rad, 6),
    })

    mirrored_key, mirrored_verts = None, 0
    if mirror_x:
        mbone = mirror_bone_name or _mirror_bone_name(bone_name)
        mkey = mirror_key_name or _mirror_bone_name(shape_key_name)
        mkey = (shape_key_name + "_Mirror") if mkey == shape_key_name else mkey
        if mbone in arm_obj.pose.bones:
            m_deltas, mirrored_verts = mirror_corrective_deltas_x(rest_verts, deltas)
            _write_shape_key_deltas(mesh_obj, mkey, rest_verts, m_deltas)
            mq = [float(c) for c in mirror_quat_x(q_pose)]
            table = [e for e in table if e.get("shape_key") != mkey]
            table.append({
                "shape_key": mkey, "bone": mbone, "armature": arm_label,
                "quat": [round(c, 6) for c in mq], "kernel": kernel, "radius_rad": round(rad, 6),
            })
            mirrored_key = mkey

    # Native C++ AVERAGE drivers for single-axis single-pose bones; non-scripted quaternion RBF runtime
    # handler for multi-axis or multi-pose bone groups (ZERO SCRIPTED drivers).
    driver_ok, runtime_active = False, False
    for b_key, grp in _group_by_bone(table).items():
        needs_rt = len(grp) >= 2 or any(_is_multiaxis_quat(e["quat"]) for e in grp)
        for e in grp:
            e["runtime_rbf"] = bool(needs_rt)
            if apply_drivers and needs_rt:
                _remove_shape_key_driver(mesh_obj, e["shape_key"])
                runtime_active = True
            elif apply_drivers:
                ok = _install_rbf_driver(mesh_obj, e["shape_key"], arm_obj, b_key, e["quat"], e["radius_rad"])
                driver_ok = ok if e["shape_key"] == shape_key_name else driver_ok

    _write_rbf_table(mesh_obj, table)
    if apply_drivers and runtime_active:
        if not defer_handler:
            ensure_rbf_runtime_handler()
        apply_mesh_rbf_runtime(mesh_obj, arm_override=arm_obj)
        driver_ok = True
    mesh.update()
    max_delta_mm = round(float(np.max(np.linalg.norm(deltas, axis=1))) * 1000.0, 3) if n else 0.0
    return {
        "object": mesh_obj.name, "armature": arm_label, "bone_name": bone_name,
        "shape_key_name": shape_key_name, "kernel": kernel, "radius_deg": round(float(radius_deg), 2),
        "pose_quat": [round(c, 5) for c in q_pose], "max_delta_mm": max_delta_mm,
        "driver_installed": driver_ok, "runtime_rbf_active": runtime_active,
        "mirrored_key": mirrored_key, "mirrored_verts": mirrored_verts, "rbf_pose_count": len(table),
    }


def evaluate_mesh_rbf_weights(mesh_obj, arm_obj, bone_name):
    """Compute exact multi-pose coupled RBF weights for all recorded correctives on ``bone_name``."""
    entries = [e for e in _read_rbf_table(mesh_obj) if e.get("bone") == bone_name]
    if not entries:
        return {}
    weights = solve_rbf_weights(
        [e["quat"] for e in entries], _bone_local_quat(arm_obj, bone_name),
        kernel=str(entries[0].get("kernel", "GAUSSIAN")), radius_rad=float(entries[0].get("radius_rad", 0.7854)),
    )
    return {e["shape_key"]: round(float(w), 5) for e, w in zip(entries, weights)}


def _group_needs_runtime(grp):
    return len(grp) >= 2 or any(e.get("runtime_rbf") or _is_multiaxis_quat(e.get("quat", (1, 0, 0, 0))) for e in grp)


def _has_rbf_data(obj):
    data = getattr(obj, "data", None)
    return getattr(obj, "type", None) == "MESH" and data is not None and (
        RBF_META_PROP in data or RBF_POSES_PROP in data or RBF_POSES_PROP in obj
    )


def _group_by_bone(table):
    by_bone = {}
    for e in table:
        by_bone.setdefault(e.get("bone", ""), []).append(e)
    return by_bone


def apply_mesh_rbf_runtime(mesh_obj, scene=None, *, arm_override=None):
    """Evaluate and write quaternion RBF shape-key weights for multi-axis/multi-pose bone groups."""
    sk = getattr(getattr(mesh_obj, "data", None), "shape_keys", None)
    table = _read_rbf_table(mesh_obj) if sk is not None else []
    if not table:
        return 0
    updated = 0
    for bname, grp in _group_by_bone(table).items():
        if not bname or not _group_needs_runtime(grp):
            continue
        arm_obj = arm_override
        if arm_obj is None:
            # Collect every armature actively bound to this mesh (supports multi-rig setups like BodyRig + FaceRig
            # as well as duplicated rig+mesh copies whose stored armature name still points to the original rig!)
            bound_arms = []
            for mod in getattr(mesh_obj, "modifiers", ()):
                if mod.type == "ARMATURE" and getattr(mod, "object", None) is not None and mod.object.type == "ARMATURE":
                    if mod.object not in bound_arms:
                        bound_arms.append(mod.object)
            par = getattr(mesh_obj, "parent", None)
            if par is not None and par.type == "ARMATURE" and par not in bound_arms:
                bound_arms.append(par)
            stored_arm_name = str(grp[0].get("armature") or "")
            if bound_arms:
                # 1. If the recorded armature is actually bound to THIS mesh, honor it (preserves bound 2nd FaceRig!)
                if stored_arm_name:
                    arm_obj = next((a for a in bound_arms if a.name == stored_arm_name), None)
                # 2. Otherwise (e.g. duplicated CharB + RigB), pick a bound armature that actually contains bname!
                if arm_obj is None:
                    arm_obj = next((a for a in bound_arms if bname in a.pose.bones), None)
            # 3. Fallback to recorded scene armature (supports unbound 2nd facial control rigs driving blendshapes!)
            if arm_obj is None and scene is not None and stored_arm_name:
                arm_obj = scene.objects.get(stored_arm_name)
        if arm_obj is None or arm_obj.type != "ARMATURE" or bname not in arm_obj.pose.bones:
            continue
        for sk_name, w in evaluate_mesh_rbf_weights(mesh_obj, arm_obj, bname).items():
            kb = sk.key_blocks.get(sk_name)
            if kb is None or _shape_key_is_animated_or_driven(sk, sk_name):
                continue
            if abs(float(kb.value) - float(w)) > 1e-4:
                kb.value = float(w)
                updated += 1
    return updated


def _mesh_has_runtime_rbf(obj):
    return _has_rbf_data(obj) and any(_group_needs_runtime(g) for b, g in _group_by_bone(_read_rbf_table(obj)).items() if b)


def _rbf_autofocus_refusal(scene):
    if scene is None:
        return None
    active_meshes = [obj.name for obj in getattr(scene, "objects", ()) if _mesh_has_runtime_rbf(obj)]
    return (RBF_BAKE_REFUSAL, {"objects": ", ".join(sorted(active_meshes))}) if active_meshes else None


_RBF_TRACKED_UIDS = None  # {session_uid: last_name} for meshes carrying runtime RBF entries
_RBF_TRACKED_SCENE_UID = None
_RBF_TRACKED_OBJ_COUNT = -1


def _refresh_rbf_index(scene=None):
    global _RBF_TRACKED_UIDS, _RBF_TRACKED_SCENE_UID, _RBF_TRACKED_OBJ_COUNT
    objs = getattr(scene, "objects", ()) if scene is not None else ()
    _RBF_TRACKED_UIDS = {obj.session_uid: obj.name for obj in objs if _has_rbf_data(obj)}
    _RBF_TRACKED_SCENE_UID = getattr(scene, "session_uid", id(scene)) if scene is not None else None
    _RBF_TRACKED_OBJ_COUNT = len(objs)


def _on_rbf_undo_redo(*_args):
    global _RBF_TRACKED_UIDS, _RBF_TRACKED_SCENE_UID, _RBF_TRACKED_OBJ_COUNT
    _RBF_TABLE_CACHE.clear()
    _RBF_TRACKED_UIDS = None
    _RBF_TRACKED_SCENE_UID = None
    _RBF_TRACKED_OBJ_COUNT = -1


_on_rbf_undo_redo._bpy_persistent = True


def arm_rbf_handlers_for_scene():
    """Scan ``bpy.data.objects`` and arm RBF runtime handlers if any mesh carries runtime RBF entries."""
    global _RBF_TRACKED_UIDS, _RBF_TRACKED_SCENE_UID
    import bpy
    found = {obj.session_uid: obj.name for obj in bpy.data.objects if _mesh_has_runtime_rbf(obj)}
    _RBF_TRACKED_UIDS = None
    _RBF_TRACKED_SCENE_UID = None
    if found:
        ensure_rbf_runtime_handler()
        return True
    return False


@frame_change_contract(check=_rbf_autofocus_refusal)
def _on_rbf_runtime_update(scene, depsgraph=None):
    global _RBF_UPDATING, _RBF_TRACKED_UIDS, _RBF_TRACKED_SCENE_UID
    if _RBF_UPDATING or scene is None:
        return
    if depsgraph is not None:
        updates = getattr(depsgraph, "updates", None)
        if updates is not None and not any(
            getattr(getattr(u, "id", None), "id_type", None) in ("OBJECT", "ARMATURE", "ACTION", None)
            and getattr(getattr(u, "id", None), "type", None) in ("ARMATURE", "MESH", None)
            for u in updates
        ):
            return
    cur_sc_uid = getattr(scene, "session_uid", id(scene))
    cur_obj_cnt = len(getattr(scene, "objects", ()))
    if _RBF_TRACKED_UIDS is None or _RBF_TRACKED_SCENE_UID != cur_sc_uid or cur_obj_cnt != _RBF_TRACKED_OBJ_COUNT:
        _refresh_rbf_index(scene)
    elif depsgraph is not None:
        # Also detect newly duplicated or appended RBF meshes when object count happens to match
        for u in getattr(depsgraph, "updates", ()) or ():
            uid_obj = getattr(u, "id", None)
            orig = getattr(uid_obj, "original", uid_obj)
            if getattr(orig, "type", None) == "MESH" and getattr(orig, "session_uid", None) not in _RBF_TRACKED_UIDS and _has_rbf_data(orig):
                _RBF_TRACKED_UIDS[orig.session_uid] = orig.name
    if not _RBF_TRACKED_UIDS:
        return
    _RBF_UPDATING = True
    try:
        resolved = []
        needs_rescan = False
        for ouid, oname in tuple(_RBF_TRACKED_UIDS.items()):
            obj = scene.objects.get(oname)
            if obj is None or obj.session_uid != ouid:
                needs_rescan = True
                break
            resolved.append(obj)
        if needs_rescan:
            _refresh_rbf_index(scene)
            resolved = [scene.objects.get(nm) for nm in _RBF_TRACKED_UIDS.values()]
        stale = []
        for obj in resolved:
            if obj is None or not _has_rbf_data(obj):
                if obj is not None:
                    stale.append(obj.session_uid)
                continue
            apply_mesh_rbf_runtime(obj, scene)
        for ouid in stale:
            _RBF_TRACKED_UIDS.pop(ouid, None)
    finally:
        _RBF_UPDATING = False


_on_rbf_runtime_update._bpy_persistent = True


def _on_rbf_load_pre(*_args):
    global _RBF_TRACKED_UIDS, _RBF_TRACKED_SCENE_UID
    _RBF_TABLE_CACHE.clear()
    _RBF_TRACKED_UIDS = None
    _RBF_TRACKED_SCENE_UID = None
    unregister_rbf_runtime_handler(keep_load_pre=True)


_on_rbf_load_pre._bpy_persistent = True


def ensure_rbf_runtime_handler():
    """Register non-scripted ``frame_change_pre``, ``frame_change_post``, and ``depsgraph_update_post`` RBF evaluators."""
    global _RBF_TRACKED_UIDS, _RBF_TRACKED_SCENE_UID
    _RBF_TRACKED_UIDS = None
    _RBF_TRACKED_SCENE_UID = None
    import bpy
    from . import app_hooks
    app_hooks.add_handler(bpy.app.handlers.frame_change_pre, _on_rbf_runtime_update)
    app_hooks.add_handler(bpy.app.handlers.frame_change_post, _on_rbf_runtime_update)
    app_hooks.add_handler(bpy.app.handlers.depsgraph_update_post, _on_rbf_runtime_update)
    app_hooks.add_handler(bpy.app.handlers.undo_post, _on_rbf_undo_redo)
    app_hooks.add_handler(bpy.app.handlers.redo_post, _on_rbf_undo_redo)
    app_hooks.add_handler(bpy.app.handlers.load_pre, _on_rbf_load_pre)


def unregister_rbf_runtime_handler(*, keep_load_pre=False):
    """Unregister RBF runtime handlers cleanly on ``load_pre`` or addon unregister."""
    try:
        import bpy
        from . import app_hooks
    except ImportError:
        return
    for name in ("frame_change_pre", "frame_change_post", "depsgraph_update_post"):
        app_hooks.remove_handler(getattr(bpy.app.handlers, name), _on_rbf_runtime_update)
    for name in ("undo_post", "redo_post"):
        app_hooks.remove_handler(getattr(bpy.app.handlers, name), _on_rbf_undo_redo)
    if not keep_load_pre:
        app_hooks.remove_handler(bpy.app.handlers.load_pre, _on_rbf_load_pre)
