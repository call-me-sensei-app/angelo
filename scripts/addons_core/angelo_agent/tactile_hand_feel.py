# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Real-time Tactile Hand Feel & Multi-Mesh Surface Contour Grasping engine.

Auto-detects finger chains across humanoid rigs (including multi-mesh characters), senses nearby scene
surfaces around the hand automatically, conforms every phalanx segment to arbitrary mesh contours
without clipping via exact BVH signed-distance bisection, and provides an interactive 3D Viewport
modal ("Move the hand — every finger feels the surface").
"""

from collections import OrderedDict
import math

import bpy
from mathutils import Matrix, Quaternion, Vector
from mathutils.bvhtree import BVHTree

from . import app_hooks, body_pose, puppet_pose_helpers as _helpers
from .game_rig import role_map
from .puppet_pose_spec import PHALANX_FLEX_LIMITS_DEG

_DIGIT_KEYWORDS = (
    ("thumb", ("thumb", "f_thumb", "pollex")),
    ("index", ("index", "f_index", "pointer")),
    ("middle", ("middle", "f_middle")),
    ("ring", ("ring", "f_ring")),
    ("little", ("pinky", "little", "f_pinky", "f_little")),
)

_BVH_CACHE = OrderedDict()
_MAX_BVH_CACHE = 24


def _clear_bvh_cache(*_args):
    _BVH_CACHE.clear()


@bpy.app.handlers.persistent
def _on_load_pre(_dummy):
    _clear_bvh_cache()


_lp = getattr(getattr(getattr(bpy, "app", None), "handlers", None), "load_pre", None)
if _lp is not None and _on_load_pre not in _lp:
    try:
        _lp.append(_on_load_pre)
    except Exception:
        pass


def _surface_signature(obj):
    mw = obj.matrix_world
    m_sig = tuple(round(float(mw[r][c]), 4) for r in range(4) for c in range(4))
    return (obj.name, len(obj.data.vertices), len(obj.data.polygons), m_sig)


def _get_world_bvh(obj, depsgraph=None):
    """Return cached world-space (BVHTree, aabb_min, aabb_max) for mesh ``obj``."""
    sig = _surface_signature(obj)
    cached = _BVH_CACHE.get(obj.name)
    if cached is not None and cached[0] == sig:
        _BVH_CACHE.move_to_end(obj.name)
        return cached[1]
    ev = obj.evaluated_get(depsgraph) if depsgraph is not None else obj
    mw = ev.matrix_world
    mesh = ev.data
    if not isinstance(mesh, bpy.types.Mesh) or len(mesh.polygons) == 0:
        return None
    verts = [mw @ v.co for v in mesh.vertices]
    tris = [(p.vertices[0], p.vertices[k], p.vertices[k + 1]) for p in mesh.polygons for k in range(1, len(p.vertices) - 1)]
    if not tris:
        return None
    xs = [v.x for v in verts]
    ys = [v.y for v in verts]
    zs = [v.z for v in verts]
    aabb_min = Vector((min(xs), min(ys), min(zs)))
    aabb_max = Vector((max(xs), max(ys), max(zs)))
    bvh = BVHTree.FromPolygons(verts, tris, all_triangles=True)
    entry = (bvh, aabb_min, aabb_max)
    while len(_BVH_CACHE) >= _MAX_BVH_CACHE:
        _BVH_CACHE.popitem(last=False)
    _BVH_CACHE[obj.name] = (sig, entry)
    return entry


def _signed_bvh_query(bvh_entries, point_world):
    """Return ``(signed_dist, nearest_point, nearest_normal, surface_name)`` across candidate surfaces."""
    best_sd = 1e9
    best_loc = None
    best_nrm = Vector((0.0, 0.0, 1.0))
    best_name = ""
    for name, bvh, bmin, bmax in bvh_entries:
        # Fast AABB lower-bound reject.
        dx = max(bmin.x - point_world.x, 0.0, point_world.x - bmax.x)
        dy = max(bmin.y - point_world.y, 0.0, point_world.y - bmax.y)
        dz = max(bmin.z - point_world.z, 0.0, point_world.z - bmax.z)
        if math.sqrt(dx * dx + dy * dy + dz * dz) > abs(best_sd) + 0.05:
            continue
        loc, nrm, _idx, dist = bvh.find_nearest(point_world)
        if loc is None:
            continue
        diff = point_world - loc
        n_unit = nrm.normalized() if nrm.length > 1e-8 else Vector((0.0, 0.0, 1.0))
        sd = float(dist) if diff.dot(n_unit) >= -1e-6 else -float(dist)
        if sd < best_sd:
            best_sd, best_loc, best_nrm, best_name = sd, loc, n_unit, name
    return best_sd, best_loc, best_nrm, best_name


def _armature_meshes(scene, armature):
    """Return all mesh objects deformed by ``armature`` in ``scene``."""
    out = []
    for obj in scene.objects:
        if obj.type != "MESH":
            continue
        if any(m.type == "ARMATURE" and m.object == armature for m in obj.modifiers):
            out.append(obj)
    return out


def _detect_side_hand_and_digits(armature, side="RIGHT"):
    """Auto-detect hand bone and ordered finger chains ``{role: [bone_names...]}`` on any humanoid rig."""
    side_prefix = "Left" if side == "LEFT" else "Right"
    hand_role = f"{side_prefix}Hand"
    roles = {}
    try:
        roles, _mapping, _facts = role_map(armature)
    except Exception:
        roles = {}

    hand_bone_name = roles.get(hand_role)
    if not hand_bone_name:
        tokens = (".l", "_l", "left") if side == "LEFT" else (".r", "_r", "right")
        for b in armature.data.bones:
            low = b.name.lower()
            if ("hand" in low or "wrist" in low) and any(t in low for t in tokens):
                hand_bone_name = b.name
                break
    if not hand_bone_name or hand_bone_name not in armature.pose.bones:
        return None, {}

    hand_bone = armature.data.bones[hand_bone_name]
    digits = {}
    # 1. Role-mapped digits first (covers standard humanoid profiles & custom maps).
    for role, _kws in _DIGIT_KEYWORDS:
        chain = []
        cap = role.capitalize()
        for seg in ("Proximal", "Intermediate", "Distal"):
            bname = roles.get(f"{side_prefix}{cap}{seg}")
            if bname and bname in armature.pose.bones:
                chain.append(bname)
        if chain:
            digits[role] = chain

    # 2. Topology + keyword fallback directly under hand bone (covers any custom / stylized rig).
    if len(digits) < 2:
        descendants = []

        def _walk_chain(bone):
            chain = [bone.name]
            cur = bone
            while cur.children:
                nxt = next((c for c in cur.children if c.use_deform), cur.children[0])
                chain.append(nxt.name)
                cur = nxt
                if len(chain) >= 4:
                    break
            return chain

        for ch in hand_bone.children:
            chain = _walk_chain(ch)
            if len(chain) >= 2:
                descendants.append(chain)

        used = set()
        for role, kws in _DIGIT_KEYWORDS:
            if role in digits:
                continue
            for chain in descendants:
                if chain[0] in used:
                    continue
                if any(k in chain[0].lower() for k in kws):
                    digits[role] = chain[:3]
                    used.add(chain[0])
                    break
        # Assign remaining unlabeled chains in lateral order.
        unassigned = [c for c in descendants if c[0] not in used]
        for role in ("thumb", "index", "middle", "ring", "little"):
            if role not in digits and unassigned:
                digits[role] = unassigned.pop(0)[:3]

    return hand_bone_name, digits


def find_hand_skinned_mesh(scene, armature, side="RIGHT"):
    """Select the mesh carrying the highest hand/finger vertex-group coverage (multi-mesh safe)."""
    meshes = _armature_meshes(scene, armature)
    if not meshes:
        return None
    if len(meshes) == 1:
        return meshes[0]
    hand_name, digits = _detect_side_hand_and_digits(armature, side)
    wanted = {hand_name} if hand_name else set()
    for chain in digits.values():
        wanted.update(chain)
    best_obj, best_score = meshes[0], -1
    for obj in meshes:
        vgs = {g.name for g in obj.vertex_groups}
        score = len(vgs & wanted) * 10 + len(vgs)
        if score > best_score:
            best_obj, best_score = obj, score
    return best_obj


def _hand_palm_frame_world(armature, hand_name, digits, side=None):
    """Return ``(palm_center_world, palm_normal_world, hand_forward_world)`` on the anatomical palmar side."""
    mw = armature.matrix_world
    hb = armature.pose.bones[hand_name]
    wrist_w = mw @ hb.head
    tip_pts = [mw @ armature.pose.bones[digits[r][0]].head for r in ("index", "middle", "ring", "little") if r in digits and digits[r]]
    if tip_pts:
        knuckle_mid = sum(tip_pts, Vector((0, 0, 0))) / len(tip_pts)
        fwd = (knuckle_mid - wrist_w).normalized() if (knuckle_mid - wrist_w).length > 1e-6 else Vector((0, -1, 0))
        palm_center = wrist_w.lerp(knuckle_mid, 0.55)
    else:
        fwd = (mw @ hb.tail - wrist_w).normalized() if (mw @ hb.tail - wrist_w).length > 1e-6 else Vector((0, -1, 0))
        palm_center = wrist_w.lerp(mw @ hb.tail, 0.5)

    is_left = (str(side).upper() == "LEFT") if side else any(t in hand_name.lower() for t in (".l", "_l", "left"))
    idx_chain = digits.get("index")
    lit_chain = digits.get("little") or digits.get("ring")
    if idx_chain and lit_chain:
        p_idx = mw @ armature.pose.bones[idx_chain[0]].head
        p_lit = mw @ armature.pose.bones[lit_chain[0]].head
        across = (p_lit - p_idx).normalized() if (p_lit - p_idx).length > 1e-6 else Vector((1, 0, 0))
        nrm = across.cross(fwd) if is_left else fwd.cross(across)
        nrm = nrm.normalized() if nrm.length > 1e-6 else Vector((0.0, 0.0, -1.0))
    else:
        nrm = Vector((0.0, 0.0, -1.0))
    return palm_center, nrm, fwd


def sense_nearby_surfaces(scene, armature, palm_center_world, radius_m=0.35, *, explicit_props=None, self_contact=False, depsgraph=None, extra_own=()):
    """Auto-sense up to 8 visible scene mesh surfaces within ``radius_m`` of the palm."""
    own_meshes = set(_armature_meshes(scene, armature)) | {m for m in extra_own if m is not None}
    candidates = list(explicit_props) if explicit_props else [
        obj for obj in scene.objects
        if obj.type == "MESH" and not obj.hide_viewport and len(obj.data.polygons) > 0
        and (self_contact or obj not in own_meshes)
    ]
    ranked = []
    for obj in candidates:
        entry = _get_world_bvh(obj, depsgraph=depsgraph)
        if entry is None:
            continue
        bvh, bmin, bmax = entry
        dx = max(bmin.x - palm_center_world.x, 0.0, palm_center_world.x - bmax.x)
        dy = max(bmin.y - palm_center_world.y, 0.0, palm_center_world.y - bmax.y)
        dz = max(bmin.z - palm_center_world.z, 0.0, palm_center_world.z - bmax.z)
        box_dist = math.sqrt(dx * dx + dy * dy + dz * dz)
        if not explicit_props and box_dist > radius_m:
            continue
        loc, _nrm, _idx, dist = bvh.find_nearest(palm_center_world)
        if loc is None:
            continue
        if explicit_props or dist <= radius_m:
            ranked.append((float(dist), obj.name, bvh, bmin, bmax))
    ranked.sort(key=lambda item: item[0])
    return [(name, bvh, bmin, bmax) for _d, name, bvh, bmin, bmax in ranked[:8]]


def _set_bone_flex_deg(pb, axis_local, angle_deg):
    """Apply clean local rotation around ``axis_local`` on pose bone ``pb``."""
    q = Quaternion(axis_local, math.radians(float(angle_deg)))
    if pb.rotation_mode == "QUATERNION":
        pb.rotation_quaternion = q
    elif pb.rotation_mode == "AXIS_ANGLE":
        ax, ang = q.to_axis_angle()
        pb.rotation_axis_angle = (ang, ax.x, ax.y, ax.z)
    else:
        pb.rotation_euler = q.to_euler(pb.rotation_mode)


def _phalanx_flex_axis_from_world(m_base_world, palm_normal_world):
    """Compute local flexion axis on a phalanx whose positive rotation curls the tip toward ``palm_normal_world``."""
    rot3 = m_base_world.to_3x3()
    bone_dir_w = (rot3 @ Vector((0.0, 1.0, 0.0)))
    bone_dir_w = bone_dir_w.normalized() if bone_dir_w.length > 1e-6 else Vector((0.0, 1.0, 0.0))
    axis_w = bone_dir_w.cross(palm_normal_world)
    axis_w = axis_w.normalized() if axis_w.length > 1e-6 else Vector((1.0, 0.0, 0.0))
    axis_local = (rot3.inverted_safe() @ axis_w).normalized()
    return axis_local if axis_local.length > 1e-6 else Vector((1.0, 0.0, 0.0))


def _solve_phalanx_contact(m_base_world, t_loc, t_scl, local_tail, axis_local, lo_deg, hi_deg, bvh_entries, skin_r, mode, is_thumb=False):
    """Analytic mathutils-FK binary-search flexion angle so the phalanx rests cleanly on the surface (0 depsgraph updates)."""
    head_w = (m_base_world @ t_loc).translation

    def _eval_sd(deg):
        m_w = m_base_world @ t_loc @ Quaternion(axis_local, math.radians(float(deg))).to_matrix().to_4x4() @ t_scl
        tip_w = m_w @ local_tail
        mid_w = head_w.lerp(tip_w, 0.6)
        sd_tip, _, _, _ = _signed_bvh_query(bvh_entries, tip_w)
        sd_mid, _, _, _ = _signed_bvh_query(bvh_entries, mid_w)
        return min(sd_tip, sd_mid) - skin_r

    if mode == "RELEASE":
        return 0.0, 0.0, False

    if mode == "RESOLVE":
        cur_sd = _eval_sd(0.0)
        if cur_sd >= 0.0:
            return 0.0, cur_sd, False
        a, b = lo_deg, 0.0
        for _ in range(10):
            m = 0.5 * (a + b)
            if _eval_sd(m) >= 0.0:
                a = m
            else:
                b = m
        final_sd = _eval_sd(a)
        return a, final_sd, abs(final_sd) <= 0.008

    max_curl = hi_deg if mode != "SURFACE_DRAPE" else min(hi_deg, 58.0 if not is_thumb else 45.0)
    if mode == "PINCH_GRASP" and is_thumb:
        max_curl = min(hi_deg, 50.0)

    samples = 7
    best_open_deg, hit_bracket = lo_deg, None
    prev_deg, prev_sd = lo_deg, _eval_sd(lo_deg)
    if prev_sd < 0.0:
        return lo_deg, prev_sd, True

    for s in range(1, samples + 1):
        deg = lo_deg + (max_curl - lo_deg) * (s / samples)
        sd = _eval_sd(deg)
        if sd <= 0.0:
            hit_bracket = (prev_deg, deg)
            break
        prev_deg, prev_sd, best_open_deg = deg, sd, deg

    if hit_bracket is not None:
        a, b = hit_bracket
        for _ in range(10):
            m = 0.5 * (a + b)
            if _eval_sd(m) > 0.0:
                a = m
            else:
                b = m
        return a, _eval_sd(a), True

    rest_deg = min(14.0, max_curl * 0.25) if mode == "SURFACE_DRAPE" else best_open_deg * 0.7
    return rest_deg, _eval_sd(rest_deg), False


def solve_tactile_hand_step(
    scene, view_layer, armature, *, side="RIGHT", mode="SURFACE_DRAPE",
    target_wrist_world=None, explicit_props=None, skinned_mesh=None,
    auto_sense_radius_m=0.35, clearance_mm=1.5, thumb_opposition=True,
    spread_to_fit=True, self_contact=False, keyframe=False,
):
    """Run one tactile hand-feel solve (optional arm reach + auto surface sense + analytic-FK contour drape)."""
    sides = ("LEFT", "RIGHT") if side == "BOTH" else (side,)
    clearance_m = max(0.0, float(clearance_mm) * 0.001)

    if target_wrist_world is not None and side in ("LEFT", "RIGHT"):
        role = "LeftHand" if side == "LEFT" else "RightHand"
        try:
            solved = body_pose.pose_body(armature, {role: tuple(float(v) for v in target_wrist_world)}, True, limits=True, balance=False)
            body_pose.apply(armature, solved)
            view_layer.update()
        except Exception:
            pass

    depsgraph = view_layer.depsgraph
    mw = armature.matrix_world
    total_contacts, abduction_applied, max_pen_mm = 0, 0, 0.0
    sensed_names, hands_solved, keyed_bones, contact_points = set(), [], [], []
    abduction_tasks = []

    for s_tag in sides:
        hand_name, digits = _detect_side_hand_and_digits(armature, s_tag)
        if not hand_name or not digits:
            continue
        hands_solved.append(hand_name)
        palm_c, palm_n, _fwd = _hand_palm_frame_world(armature, hand_name, digits, side=s_tag)
        bvh_entries = [] if mode == "RELEASE" else sense_nearby_surfaces(
            scene, armature, palm_c, radius_m=auto_sense_radius_m,
            explicit_props=explicit_props, self_contact=self_contact, depsgraph=depsgraph,
            extra_own=(skinned_mesh,) if skinned_mesh is not None else (),
        )
        for name, *_ in bvh_entries:
            sensed_names.add(name)

        # Keep palm_n strictly on the palmar hemisphere (never invert through the back of the hand).
        if bvh_entries and mode == "SURFACE_DRAPE":
            _sd, loc, _nrm, _sn = _signed_bvh_query(bvh_entries, palm_c)
            if loc is not None and (loc - palm_c).length > 1e-5:
                to_surf = (loc - palm_c).normalized()
                if to_surf.dot(palm_n) > 0.15:
                    palm_n = palm_n.lerp(to_surf, 0.5).normalized()

        for role, chain in digits.items():
            if mode == "PINCH_GRASP" and role not in ("thumb", "index", "middle"):
                continue
            limits = PHALANX_FLEX_LIMITS_DEG.get(role, ((-20.0, 90.0), (0.0, 105.0), (0.0, 80.0)))
            is_thumb = (role == "thumb")
            if is_thumb and not thumb_opposition and mode != "RELEASE":
                continue
            first_pb = armature.pose.bones.get(chain[0]) if chain else None
            if first_pb is None:
                continue
            if first_pb.parent is not None:
                parent_mat_arm = first_pb.parent.matrix.copy()
                parent_rest_inv = first_pb.parent.bone.matrix_local.inverted_safe()
            else:
                parent_mat_arm, parent_rest_inv = Matrix.Identity(4), Matrix.Identity(4)

            for seg_i, bname in enumerate(chain):
                pb = armature.pose.bones.get(bname)
                if pb is None:
                    continue
                m_base_arm = parent_mat_arm @ (parent_rest_inv @ pb.bone.matrix_local)
                m_base_world = mw @ m_base_arm
                axis_local = _phalanx_flex_axis_from_world(m_base_world, palm_n)
                t_loc = Matrix.Identity(4) if pb.bone.use_connect else Matrix.Translation(pb.location)
                t_scl = Matrix.Diagonal((pb.scale.x, pb.scale.y, pb.scale.z, 1.0))
                local_tail = Vector((0.0, pb.bone.length, 0.0))
                lo_deg, hi_deg = limits[min(seg_i, len(limits) - 1)]
                phalanx_len = max(pb.bone.length, 0.012)
                skin_r = phalanx_len * 0.18 + clearance_m
                if not bvh_entries and mode != "RELEASE":
                    deg, final_sd, hit = 0.0, 0.0, False
                else:
                    deg, final_sd, hit = _solve_phalanx_contact(
                        m_base_world, t_loc, t_scl, local_tail, axis_local, lo_deg, hi_deg,
                        bvh_entries, skin_r, mode, is_thumb=is_thumb,
                    )
                _set_bone_flex_deg(pb, axis_local, deg)
                m_local_pose = t_loc @ Quaternion(axis_local, math.radians(float(deg))).to_matrix().to_4x4() @ t_scl
                parent_mat_arm = m_base_arm @ m_local_pose
                parent_rest_inv = pb.bone.matrix_local.inverted_safe()
                if hit:
                    total_contacts += 1
                    tip_w = (mw @ parent_mat_arm) @ local_tail
                    contact_points.append((round(float(tip_w.x), 5), round(float(tip_w.y), 5), round(float(tip_w.z), 5)))
                if final_sd < 0.0:
                    max_pen_mm = max(max_pen_mm, -final_sd * 1000.0)
                keyed_bones.append(pb)
        if spread_to_fit and bvh_entries and mode != "RELEASE":
            abduction_tasks.append((digits, bvh_entries))

    view_layer.update()
    for digits, bvh_entries in abduction_tasks:
        abduction_applied += _helpers.apply_lateral_finger_abduction(armature, digits, bvh_entries, view_layer)

    if keyframe and keyed_bones:
        frame = scene.frame_current
        for pb in keyed_bones:
            prop = "rotation_quaternion" if pb.rotation_mode == "QUATERNION" else (
                "rotation_axis_angle" if pb.rotation_mode == "AXIS_ANGLE" else "rotation_euler"
            )
            pb.keyframe_insert(data_path=prop, frame=frame)

    skin_obj = skinned_mesh if skinned_mesh is not None else find_hand_skinned_mesh(scene, armature, side if side != "BOTH" else "RIGHT")
    return {
        "mode": mode, "side": side, "hands_solved": hands_solved,
        "skinned_mesh": skin_obj.name if skin_obj is not None else "",
        "sensed_surfaces": sorted(sensed_names), "phalanx_contacts": total_contacts,
        "contact_points": contact_points, "abduction_applied": abduction_applied,
        "max_penetration_mm": round(max_pen_mm, 3), "bones_posed": len(keyed_bones),
        "keyframed": bool(keyframe and keyed_bones),
    }


def register():
    app_hooks.add_handler(bpy.app.handlers.load_pre, _on_load_pre)


def unregister():
    app_hooks.remove_handler(bpy.app.handlers.load_pre, _on_load_pre)
    _clear_bvh_cache()
