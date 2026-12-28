# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender scene sampling, anchor trajectory caching, garment discovery & weight I/O for Body Jiggle Studio."""

import hashlib
import json
import uuid

import numpy as np

try:
    import bpy
    from mathutils import Matrix, Vector
except ImportError:  # Host unit tests outside Blender.
    bpy = None
    Matrix = Vector = None

from .spec import (
    JIGGLE_BACKUP_ATTR,
    JIGGLE_LAYER_NAME,
    JIGGLE_MESH_UID_PROP,
    JIGGLE_MODIFIER_NAME,
    REGION_KEYS,
    STATE_PROP,
)


def mesh_driven_by_armature(mesh_obj, arm_obj):
    """Return True if ``mesh_obj`` is deformed by an Armature modifier targeting ``arm_obj`` or parented to it."""
    if mesh_obj is None or arm_obj is None or getattr(mesh_obj, "type", None) != "MESH":
        return False
    if any(m.type == "ARMATURE" and getattr(m, "object", None) == arm_obj for m in getattr(mesh_obj, "modifiers", ())):
        return True
    return getattr(mesh_obj, "parent", None) == arm_obj


def ensure_mesh_uid(mesh_obj, *, scene=None, force_dedupe=False, force_new=False, exclude_uids=()):
    """Return persistent UID stored on ``mesh_obj``, minting a fresh UID if absent, excluded, or duplicated."""
    if mesh_obj is None:
        return ""
    cur = mesh_obj.get(JIGGLE_MESH_UID_PROP) if hasattr(mesh_obj, "get") else None
    excluded = set(exclude_uids or ())
    if not force_new and isinstance(cur, str) and cur and cur not in excluded:
        if force_dedupe and scene is not None:
            dup = any(
                o is not mesh_obj and o.type == "MESH" and o.get(JIGGLE_MESH_UID_PROP) == cur
                for o in scene.objects
            )
            if not dup:
                return cur
        else:
            return cur
    uid = uuid.uuid4().hex[:12]
    while uid in excluded:
        uid = uuid.uuid4().hex[:12]
    try:
        mesh_obj[JIGGLE_MESH_UID_PROP] = uid
    except Exception:
        pass
    return uid


def find_mesh_by_uid_or_name(scene, uid, fallback_name=None, *, arm_obj=None):
    """Find mesh in ``scene`` by persistent ``JIGGLE_MESH_UID_PROP`` scoped to ``arm_obj``, falling back to name.

    When a character is duplicated, both meshes temporarily share the copied UID; filtering by
    ``mesh_driven_by_armature(o, arm_obj)`` guarantees one character can NEVER match another's mesh.
    """
    if scene is None:
        return None
    if uid:
        matches = [
            obj for obj in scene.objects
            if obj.type == "MESH" and obj.get(JIGGLE_MESH_UID_PROP) == uid
        ]
        if arm_obj is not None:
            driven_matches = [o for o in matches if mesh_driven_by_armature(o, arm_obj)]
            if driven_matches:
                # Break ties by exact saved name first
                for o in driven_matches:
                    if fallback_name and o.name == fallback_name:
                        return o
                return driven_matches[0]
        elif matches:
            for o in matches:
                if fallback_name and o.name == fallback_name:
                    return o
            return matches[0]
    if fallback_name:
        obj = scene.objects.get(fallback_name)
        if obj is not None and obj.type == "MESH":
            if arm_obj is None or mesh_driven_by_armature(obj, arm_obj):
                return obj
    return None


def mesh_topology_sig(mesh_obj):
    """Compact topology signature (vertex/edge/polygon counts) to guard index-based weight restore."""
    if mesh_obj is None or getattr(mesh_obj, "type", None) != "MESH" or mesh_obj.data is None:
        return ""
    me = mesh_obj.data
    return f"{len(me.vertices)}:{len(me.edges)}:{len(me.polygons)}"


def write_mesh_weight_backup(mesh_obj, setup_uid, backup_dict):
    """Persist per-vertex weight backup directly on ``mesh_obj`` (keeps arm state < 3 KB for fast UI polls)."""
    if mesh_obj is None or mesh_obj.type != "MESH":
        return
    payload = {
        "setup_uid": str(setup_uid or ""),
        "topo": mesh_topology_sig(mesh_obj),
        "weights": backup_dict or {},
    }
    mesh_obj[JIGGLE_BACKUP_ATTR] = json.dumps(payload, separators=(",", ":"))


def read_mesh_weight_backup(mesh_obj):
    """Read persisted weight backup dict ``{"setup_uid", "topo", "weights"}`` from ``mesh_obj``, or None."""
    if mesh_obj is None or not hasattr(mesh_obj, "get"):
        return None
    raw = mesh_obj.get(JIGGLE_BACKUP_ATTR)
    if not isinstance(raw, str) or not raw:
        return None
    try:
        data = json.loads(raw)
        return data if isinstance(data, dict) else None
    except (ValueError, TypeError):
        return None


def clear_mesh_weight_backup(mesh_obj):
    """Remove persisted weight backup property from ``mesh_obj`` if present."""
    if mesh_obj is not None and JIGGLE_BACKUP_ATTR in mesh_obj:
        del mesh_obj[JIGGLE_BACKUP_ATTR]


def is_state_owned_by_armature(arm_obj, state):
    """Detect duplicated armatures whose copied state still points at the original character."""
    if arm_obj is None or not isinstance(state, dict):
        return False
    owner_name = state.get("owner_armature_name")
    owner_uid = state.get("owner_armature_uid")
    cur_uid = int(getattr(arm_obj, "session_uid", 0))
    if owner_uid and cur_uid and int(owner_uid) == cur_uid:
        return True
    # Session UIDs reset across .blend reload, so check name match unless another live armature in the SAME scene owns setup_uid.
    # (StagedActionContext copies live armatures into a separate private staging scene for PREVIEW.)
    if owner_name and owner_name != arm_obj.name:
        if bpy is not None and owner_name in bpy.data.objects:
            orig = bpy.data.objects.get(owner_name)
            if orig is not None and orig != arm_obj and orig.type == "ARMATURE":
                same_scene = any(
                    orig.name in sc.objects and arm_obj.name in sc.objects
                    for sc in bpy.data.scenes
                )
                if same_scene:
                    orig_st = read_jiggle_state(orig)
                    if orig_st and orig_st.get("setup_uid") and orig_st.get("setup_uid") == state.get("setup_uid"):
                        return False
    return True


def read_jiggle_state(arm_obj):
    """Read persisted JSON state dict from ``arm_obj[STATE_PROP]``, ignoring stale copies on duplicated rigs."""
    if arm_obj is None:
        return None
    raw = arm_obj.get(STATE_PROP) if hasattr(arm_obj, "get") else None
    if not isinstance(raw, str) or not raw:
        return None
    try:
        data = json.loads(raw)
        if not isinstance(data, dict):
            return None
        if not is_state_owned_by_armature(arm_obj, data):
            return None
        return data
    except (ValueError, TypeError):
        return None


def write_jiggle_state(arm_obj, state):
    """Persist JSON state dict onto ``arm_obj[STATE_PROP]``."""
    arm_obj[STATE_PROP] = json.dumps(state, sort_keys=True, separators=(",", ":"))


def clear_jiggle_state(arm_obj):
    """Remove persisted state property from ``arm_obj`` if present."""
    if arm_obj is not None and STATE_PROP in arm_obj:
        del arm_obj[STATE_PROP]


def find_armature_for_mesh(mesh_obj):
    """Find the driving Armature of ``mesh_obj`` (Armature modifier first, then parent)."""
    if mesh_obj is None or getattr(mesh_obj, "type", None) != "MESH":
        return None
    for mod in getattr(mesh_obj, "modifiers", ()):
        if mod.type == "ARMATURE" and getattr(mod, "object", None) is not None:
            return mod.object
    if getattr(mesh_obj, "parent", None) is not None and mesh_obj.parent.type == "ARMATURE":
        return mesh_obj.parent
    return None


def find_meshes_for_armature(scene, arm_obj):
    """Return local MESH objects in ``scene`` driven by ``arm_obj`` sorted by descending vertex count."""
    if scene is None or arm_obj is None:
        return []
    out = []
    for obj in scene.objects:
        if obj.type != "MESH" or getattr(obj, "data", None) is None:
            continue
        driven = any(m.type == "ARMATURE" and getattr(m, "object", None) == arm_obj for m in obj.modifiers)
        if driven or obj.parent == arm_obj:
            out.append(obj)
    out.sort(key=lambda o: (-len(o.data.vertices), o.name))
    return out


_NON_BODY_TOKENS = (
    "eye", "lash", "brow", "teeth", "tooth", "tongue", "cornea", "sclera", "hair", "wig",
    "shirt", "top", "dress", "skirt", "pants", "trouser", "jean", "jacket", "coat", "hoodie",
    "bra", "bikini", "lingerie", "underwear", "shoe", "boot", "sock", "glove", "hat", "cap",
    "belt", "bag", "cape", "cloak", "armor", "armour", "cloth", "garment", "outfit", "accessory",
)
_BODY_NAME_TOKENS = ("body", "skin", "torso", "character", "avatar", "base", "nude", "figure", "human")
_TORSO_VG_HINTS = ("chest", "spine", "hips", "pelvis", "torso", "upperchest")


def choose_body_mesh(scene, arm_obj):
    """Pick the primary character body mesh driven by ``arm_obj`` (torso weights + name + coverage + verts)."""
    meshes = find_meshes_for_armature(scene, arm_obj)
    if not meshes:
        return None
    if len(meshes) == 1:
        return meshes[0]
    scored = []
    for obj in meshes:
        low = obj.name.lower()
        score = 0.0
        if any(tok in low for tok in _BODY_NAME_TOKENS):
            score += 40.0
        if any(tok in low for tok in _NON_BODY_TOKENS):
            score -= 50.0
        vg_names = {vg.name.lower() for vg in obj.vertex_groups}
        torso_hits = sum(1 for h in _TORSO_VG_HINTS if any(h in gn for gn in vg_names))
        score += min(30.0, torso_hits * 10.0)
        # Prefer larger vertical span (full body > top-only or hair-only) and modest vertex-count tie-breaker
        try:
            bb = [obj.matrix_world @ Vector(c) for c in obj.bound_box]
            zs = [v.z for v in bb]
            z_span = max(zs) - min(zs)
            score += min(25.0, z_span * 15.0)
        except Exception:
            pass
        score += min(10.0, len(obj.data.vertices) / 20000.0)
        scored.append((score, len(obj.data.vertices), obj))
    scored.sort(key=lambda r: (-r[0], -r[1], r[2].name))
    return scored[0][2]


def encode_regions_anchor_local(arm_obj, regions_dict):
    """Attach anchor-bone-local coords (`*_anchor`) to every region so character moves never drift regions."""
    if arm_obj is None or arm_obj.type != "ARMATURE":
        return regions_dict
    arm_mw = np.array(arm_obj.matrix_world, dtype=np.float64)
    out = {}
    for rkey, reg in (regions_dict or {}).items():
        r = dict(reg)
        anc_name = r.get("anchor_bone") or ""
        b_rest = arm_obj.data.bones.get(anc_name) if anc_name else None
        bone_w = (arm_mw @ np.array(b_rest.matrix_local, dtype=np.float64)) if b_rest is not None else arm_mw
        try:
            b_inv = np.linalg.inv(bone_w)
        except np.linalg.LinAlgError:
            b_inv = np.eye(4, dtype=np.float64)
        base_w = np.asarray(r["base_world"], dtype=np.float64)
        apex_w = np.asarray(r["apex_world"], dtype=np.float64)
        base_l = (b_inv @ np.append(base_w, 1.0))[:3]
        apex_l = (b_inv @ np.append(apex_w, 1.0))[:3]
        rot_inv = b_inv[:3, :3]
        ax_x_l = rot_inv @ np.asarray(r["axis_x_world"], dtype=np.float64)
        ax_y_l = rot_inv @ np.asarray(r["axis_y_world"], dtype=np.float64)
        ax_z_l = rot_inv @ np.asarray(r["axis_z_world"], dtype=np.float64)
        r["base_anchor"] = [round(float(x), 6) for x in base_l]
        r["apex_anchor"] = [round(float(x), 6) for x in apex_l]
        r["axis_x_anchor"] = [round(float(x), 6) for x in ax_x_l]
        r["axis_y_anchor"] = [round(float(x), 6) for x in ax_y_l]
        r["axis_z_anchor"] = [round(float(x), 6) for x in ax_z_l]
        out[rkey] = r
    return out


def resolve_regions_to_world(arm_obj, regions_dict):
    """Recompute world coordinates from ``*_anchor`` frames using current ``arm_obj.matrix_world``."""
    if arm_obj is None or arm_obj.type != "ARMATURE":
        return {k: dict(v) for k, v in (regions_dict or {}).items()}
    arm_mw = np.array(arm_obj.matrix_world, dtype=np.float64)
    out = {}
    for rkey, reg in (regions_dict or {}).items():
        r = dict(reg)
        if "base_anchor" in r and "apex_anchor" in r:
            anc_name = r.get("anchor_bone") or ""
            b_rest = arm_obj.data.bones.get(anc_name) if anc_name else None
            bone_w = (arm_mw @ np.array(b_rest.matrix_local, dtype=np.float64)) if b_rest is not None else arm_mw
            base_w = (bone_w @ np.append(np.asarray(r["base_anchor"], dtype=np.float64), 1.0))[:3]
            apex_w = (bone_w @ np.append(np.asarray(r["apex_anchor"], dtype=np.float64), 1.0))[:3]
            rot_w = bone_w[:3, :3]
            ax_y = rot_w @ np.asarray(r.get("axis_y_anchor", (0.0, 1.0, 0.0)), dtype=np.float64)
            ax_z = rot_w @ np.asarray(r.get("axis_z_anchor", (0.0, 0.0, 1.0)), dtype=np.float64)
            ny = float(np.linalg.norm(ax_y))
            ax_y = ax_y / ny if ny > 1e-8 else np.array([0.0, -1.0, 0.0], dtype=np.float64)
            ax_z = ax_z - float(np.dot(ax_z, ax_y)) * ax_y
            nz = float(np.linalg.norm(ax_z))
            ax_z = ax_z / nz if nz > 1e-8 else np.array([0.0, 0.0, 1.0], dtype=np.float64)
            ax_x = np.cross(ax_y, ax_z)
            nx = float(np.linalg.norm(ax_x))
            ax_x = ax_x / max(nx, 1e-8)
            ax_z = np.cross(ax_x, ax_y)
            r["base_world"] = [round(float(x), 6) for x in base_w]
            r["apex_world"] = [round(float(x), 6) for x in apex_w]
            r["axis_x_world"] = [round(float(x), 6) for x in ax_x]
            r["axis_y_world"] = [round(float(x), 6) for x in ax_y]
            r["axis_z_world"] = [round(float(x), 6) for x in ax_z]
            r["lever_length"] = round(float(np.linalg.norm(apex_w - base_w)), 6)
        out[rkey] = r
    return out


def resolve_garments_for_rig(scene, arm_obj, body_obj, explicit_garments=()):
    """Resolve bound garment meshes (explicit list or auto-discovered secondary meshes bound to ``arm_obj``)."""
    if explicit_garments:
        out = []
        seen = {body_obj.name} if body_obj is not None else set()
        for ref in explicit_garments:
            obj = scene.objects.get(ref) if isinstance(ref, str) else ref
            if obj is not None and obj.type == "MESH" and obj.name not in seen:
                seen.add(obj.name)
                out.append(obj)
        return out
    all_driven = find_meshes_for_armature(scene, arm_obj)
    if body_obj is None:
        return []
    # Fast bound-box pre-filter before touching vertex arrays on large scenes
    b_bb = [body_obj.matrix_world @ Vector(c) for c in body_obj.bound_box]
    z_min = min(v.z for v in b_bb)
    z_max = max(v.z for v in b_bb)
    height = max(z_max - z_min, 1e-4)
    torso_z_lo = z_min + 0.30 * height
    torso_z_hi = z_min + 0.85 * height
    garments = []
    for o in all_driven:
        if o == body_obj:
            continue
        if getattr(o, "library", None) is not None or getattr(o.data, "library", None) is not None:
            continue
        if len(o.data.vertices) < 16:
            continue
        low = o.name.lower()
        if any(tok in low for tok in ("eye", "lash", "brow", "teeth", "tooth", "tongue", "cornea", "sclera", "hair")):
            continue
        g_bb = [o.matrix_world @ Vector(c) for c in o.bound_box]
        gz_lo = min(v.z for v in g_bb)
        gz_hi = max(v.z for v in g_bb)
        if gz_hi < torso_z_lo or gz_lo > torso_z_hi:
            continue
        garments.append(o)
    return garments


def read_mesh_rest_arrays(mesh_obj):
    """Read rest-pose vertices ``(N, 3)`` and unit vertex normals ``(N, 3)`` in world space."""
    me = mesh_obj.data
    n = len(me.vertices)
    if n == 0:
        return np.zeros((0, 3), dtype=np.float64), np.zeros((0, 3), dtype=np.float64)
    co = np.empty(n * 3, dtype=np.float64)
    me.vertices.foreach_get("co", co)
    co = co.reshape((n, 3))
    nrm = np.empty(n * 3, dtype=np.float64)
    me.vertices.foreach_get("normal", nrm)
    nrm = nrm.reshape((n, 3))

    mw = np.array(mesh_obj.matrix_world, dtype=np.float64)
    rot_s = mw[:3, :3]
    verts_w = co @ rot_s.T + mw[:3, 3]
    try:
        inv_t = np.linalg.inv(rot_s).T
    except np.linalg.LinAlgError:
        inv_t = np.eye(3, dtype=np.float64)
    nrm_w = nrm @ inv_t.T
    lens = np.linalg.norm(nrm_w, axis=1, keepdims=True)
    nrm_w = np.divide(nrm_w, np.maximum(lens, 1e-12))
    return verts_w, nrm_w


def read_armature_bones_world(arm_obj):
    """Return list of rest-pose bone dicts ``{"name", "head", "tail", "parent"}`` in world space + deform flags."""
    if arm_obj is None or arm_obj.type != "ARMATURE":
        return [], {}
    mw = arm_obj.matrix_world
    bones = []
    deforms = {}
    for b in arm_obj.data.bones:
        h = mw @ b.head_local
        t = mw @ b.tail_local
        bones.append({
            "name": b.name,
            "head": [float(h.x), float(h.y), float(h.z)],
            "tail": [float(t.x), float(t.y), float(t.z)],
            "parent": b.parent.name if b.parent else None,
            "deform": bool(b.use_deform),
        })
        deforms[b.name] = bool(b.use_deform)
    return bones, deforms


def detect_b_bone_warnings(arm_obj, anchor_bone_names):
    """Warn when an anchor bone uses B-bone segments > 1 (bone-parented empties don't follow B-bone curve)."""
    warns = []
    if arm_obj is None or arm_obj.type != "ARMATURE":
        return warns
    for bname in sorted(set(anchor_bone_names or ())):
        b = arm_obj.data.bones.get(bname)
        if b is not None and int(getattr(b, "bbone_segments", 1)) > 1:
            warns.append(
                f"Anchor bone '{bname}' has {b.bbone_segments} B-bone segments; "
                "Mesh-mode empties follow rigid bone transforms, not B-bone curvature."
            )
    return warns


def resolve_frame_range(scene, arm_obj, frame_start=None, frame_end=None):
    """Resolve effective [frame_start, frame_end] from explicit args, Action/NLA range, or scene range."""
    fs = int(frame_start) if frame_start is not None else None
    fe = int(frame_end) if frame_end is not None else None
    if fs is None or fe is None:
        ad = getattr(arm_obj, "animation_data", None) if arm_obj is not None else None
        act = getattr(ad, "action", None) if ad is not None else None
        rng_lo, rng_hi = None, None
        if act is not None:
            try:
                r0, r1 = act.frame_range
                if r1 > r0:
                    rng_lo, rng_hi = int(round(r0)), int(round(r1))
            except Exception:
                pass
        if rng_lo is None and ad is not None and len(ad.nla_tracks) > 0:
            starts, ends = [], []
            for trk in ad.nla_tracks:
                if trk.mute:
                    continue
                for st in trk.strips:
                    if not st.mute:
                        starts.append(int(round(st.frame_start)))
                        ends.append(int(round(st.frame_end)))
            if starts and ends:
                rng_lo, rng_hi = min(starts), max(ends)
        if fs is None:
            fs = rng_lo if rng_lo is not None else int(scene.frame_start)
        if fe is None:
            fe = rng_hi if rng_hi is not None else int(scene.frame_end)
    if fe < fs:
        fe = fs
    return int(fs), int(fe)


def _expand_watched_bones(arm_obj, anchor_bones):
    """Expand anchor bones to include every ancestor bone and constraint subtarget on the armature."""
    watched = set()
    ext_targets = []
    if arm_obj is None or arm_obj.type != "ARMATURE":
        return watched, ext_targets
    queue = [b for b in (anchor_bones or ()) if b]
    while queue:
        bname = queue.pop()
        if bname in watched:
            continue
        watched.add(bname)
        b = arm_obj.data.bones.get(bname)
        if b is not None and b.parent is not None and b.parent.name not in watched:
            queue.append(b.parent.name)
        pb = arm_obj.pose.bones.get(bname) if arm_obj.pose is not None else None
        if pb is not None:
            for con in pb.constraints:
                if getattr(con, "mute", False):
                    continue
                tgt = getattr(con, "target", None)
                sub = getattr(con, "subtarget", "") or ""
                if tgt == arm_obj and sub and sub not in watched:
                    queue.append(sub)
                elif tgt is not None and tgt != arm_obj:
                    ext_targets.append((tgt, sub))
    return watched, ext_targets


def _hash_action_fcurves(h, act, slot, watched_bones):
    """Hash all matching F-curves in ``act`` (full keyframe array via C++ foreach_get; skips Angelo_Jiggle)."""
    has_obj_transform = False
    obj_paths = {"location", "rotation_euler", "rotation_quaternion", "scale"}
    for lay in getattr(act, "layers", ()):
        if lay.name == JIGGLE_LAYER_NAME:
            continue
        h.update(f"|L:{lay.name}:{lay.mute}:{lay.influence:.3f}:{lay.mix_mode}".encode("utf-8"))
        if slot is None or len(lay.strips) == 0:
            continue
        bag = lay.strips[0].channelbag(slot, ensure=False)
        if bag is None:
            continue
        for fc in bag.fcurves:
            dp = fc.data_path
            if dp in obj_paths:
                has_obj_transform = True
            elif watched_bones and not any(f'"{b}"' in dp for b in watched_bones):
                continue
            kps = fc.keyframe_points
            n_k = len(kps)
            if n_k > 0:
                buf = np.empty(n_k * 2, dtype=np.float32)
                kps.foreach_get("co", buf)
                h.update(f"|fc:{dp}[{fc.array_index}]:{n_k}:".encode("utf-8"))
                h.update(buf.tobytes())
            else:
                h.update(f"|fc:{dp}[{fc.array_index}]:0".encode("utf-8"))
    return has_obj_transform


def compute_anchor_animation_hash(scene, arm_obj, anchor_bones, frame_start, frame_end):
    """Full fingerprint of anchor + ancestor + constraint-target + NLA animation (scrub-invariant)."""
    h = hashlib.sha256()
    fps = float(scene.render.fps) / max(1e-6, float(scene.render.fps_base))
    h.update(f"{arm_obj.name}|{frame_start}|{frame_end}|{fps:.4f}".encode("utf-8"))
    watched_bones, ext_targets = _expand_watched_bones(arm_obj, anchor_bones)
    has_obj_xform_anim = False

    ad = getattr(arm_obj, "animation_data", None)
    if ad is not None:
        act = ad.action
        if act is not None:
            h.update(f"|act:{act.name}".encode("utf-8"))
            slot = getattr(ad, "action_slot", None)
            if slot is not None:
                h.update(f"|slot:{slot.identifier}".encode("utf-8"))
            if _hash_action_fcurves(h, act, slot, watched_bones):
                has_obj_xform_anim = True
        for trk in ad.nla_tracks:
            h.update(f"|nla:{trk.name}:{trk.mute}".encode("utf-8"))
            if trk.mute:
                continue
            for st in trk.strips:
                h.update(f"|st:{st.name}:{st.mute}:{st.frame_start:.2f}:{st.frame_end:.2f}:{st.scale:.3f}:{st.repeat:.3f}".encode("utf-8"))
                if not st.mute and getattr(st, "action", None) is not None:
                    st_slot = getattr(st, "action_slot", None) or (st.action.slots[0] if len(st.action.slots) else None)
                    if _hash_action_fcurves(h, st.action, st_slot, watched_bones):
                        has_obj_xform_anim = True
        for drv in getattr(ad, "drivers", ()):
            dp = drv.data_path
            if not watched_bones or any(f'"{b}"' in dp for b in watched_bones):
                h.update(f"|drv:{dp}[{drv.array_index}]:{getattr(drv.driver, 'expression', '')}".encode("utf-8"))

    # Hash external constraint targets' animations too
    for tgt_obj, sub in ext_targets:
        t_ad = getattr(tgt_obj, "animation_data", None)
        if t_ad is not None and t_ad.action is not None:
            t_slot = getattr(t_ad, "action_slot", None)
            h.update(f"|ext:{tgt_obj.name}:{sub}:{t_ad.action.name}".encode("utf-8"))
            _hash_action_fcurves(h, t_ad.action, t_slot, {sub} if sub else set())

    # Only include static object matrix when arm_obj is NOT object-transform animated (prevents scrub false positives!)
    if not has_obj_xform_anim:
        mw = tuple(round(float(v), 5) for row in arm_obj.matrix_world for v in row)
        h.update(f"|mw:{mw}".encode("utf-8"))
    return h.hexdigest()[:24]


def _mute_jiggle_outputs(scene, arm_obj):
    """Temporarily mute Angelo_Jiggle Action layer and GN modifiers so sampling never compounds."""
    saved_layers = []
    saved_mods = []
    ad = getattr(arm_obj, "animation_data", None)
    act = getattr(ad, "action", None) if ad is not None else None
    if act is not None:
        for lay in getattr(act, "layers", ()):
            if lay.name == JIGGLE_LAYER_NAME:
                saved_layers.append((lay, bool(lay.mute)))
                lay.mute = True
    for obj in scene.objects:
        if obj.type == "MESH":
            mod = obj.modifiers.get(JIGGLE_MODIFIER_NAME)
            if mod is not None:
                saved_mods.append((mod, bool(mod.show_viewport)))
                mod.show_viewport = False
    return saved_layers, saved_mods


def _restore_jiggle_outputs(saved_layers, saved_mods):
    for lay, was_muted in saved_layers:
        try:
            lay.mute = was_muted
        except ReferenceError:
            pass
    for mod, was_shown in saved_mods:
        try:
            mod.show_viewport = was_shown
        except ReferenceError:
            pass


def _region_anchor_rest_matrix(region):
    """Build 4x4 rest world matrix for region anchor frame (origin=base, cols=X_lat, Y_out, Z_up)."""
    ax_x = np.asarray(region["axis_x_world"], dtype=np.float64)
    ax_y = np.asarray(region["axis_y_world"], dtype=np.float64)
    ax_z = np.asarray(region["axis_z_world"], dtype=np.float64)
    base = np.asarray(region["base_world"], dtype=np.float64)
    M = np.eye(4, dtype=np.float64)
    M[:3, 0] = ax_x
    M[:3, 1] = ax_y
    M[:3, 2] = ax_z
    M[:3, 3] = base
    return M


def sample_anchor_trajectories(scene, arm_obj, regions, frame_start, frame_end):
    """Sample world apex positions ``(N, 3)`` & orthonormal anchor frames ``(N, 3, 3)`` per enabled region.

    Mutes Angelo's own jiggle outputs during sampling and restores scene frame and mute states in ``finally``.
    """
    fs = int(frame_start)
    fe = max(fs, int(frame_end))
    frames = list(range(fs, fe + 1))
    n_f = len(frames)

    arm_mw_rest = np.array(arm_obj.matrix_world, dtype=np.float64)
    region_offsets = {}
    rest_rots = {}
    for rkey in REGION_KEYS:
        reg = regions.get(rkey)
        if not reg or not reg.get("enabled", False):
            continue
        anc_name = reg.get("anchor_bone") or ""
        b_rest = arm_obj.data.bones.get(anc_name) if anc_name else None
        if b_rest is not None:
            bone_world_rest = arm_mw_rest @ np.array(b_rest.matrix_local, dtype=np.float64)
        else:
            bone_world_rest = arm_mw_rest.copy()
        w_reg_rest = _region_anchor_rest_matrix(reg)
        try:
            bone_inv = np.linalg.inv(bone_world_rest)
        except np.linalg.LinAlgError:
            bone_inv = np.eye(4, dtype=np.float64)
        # Constant offset from anchor bone rest frame -> region frame (at base) + local apex offset (0, ell, 0)
        rel_mat = bone_inv @ w_reg_rest
        ell = float(reg.get("lever_length", 0.06))
        region_offsets[rkey] = (anc_name, rel_mat, ell)
        rest_rots[rkey] = w_reg_rest[:3, :3].copy()

    pos_out = {rkey: np.zeros((n_f, 3), dtype=np.float64) for rkey in region_offsets}
    rot_out = {rkey: np.zeros((n_f, 3, 3), dtype=np.float64) for rkey in region_offsets}

    orig_frame = scene.frame_current
    orig_subframe = float(getattr(scene, "frame_subframe", 0.0))
    orig_pose_pos = arm_obj.data.pose_position
    was_rest_pos = (orig_pose_pos == "REST")
    saved_layers, saved_mods = _mute_jiggle_outputs(scene, arm_obj)
    try:
        if was_rest_pos:
            arm_obj.data.pose_position = "POSE"
        deps = bpy.context.evaluated_depsgraph_get()
        for idx, fr in enumerate(frames):
            scene.frame_set(fr)
            deps.update()
            e_arm = arm_obj.evaluated_get(deps)
            e_mw = np.array(e_arm.matrix_world, dtype=np.float64)
            for rkey, (anc_name, rel_mat, ell) in region_offsets.items():
                pb = e_arm.pose.bones.get(anc_name) if anc_name else None
                if pb is not None:
                    b_w = e_mw @ np.array(pb.matrix, dtype=np.float64)
                else:
                    b_w = e_mw
                reg_w = b_w @ rel_mat
                # Track world apex = base + ell * Y_out (captures linear, angular & centripetal motion!)
                r_mat = reg_w[:3, :3]
                apex_w = reg_w[:3, 3] + r_mat[:, 1] * ell
                pos_out[rkey][idx] = apex_w
                rot_out[rkey][idx] = r_mat
    finally:
        if was_rest_pos:
            try:
                arm_obj.data.pose_position = orig_pose_pos
            except Exception:
                pass
        _restore_jiggle_outputs(saved_layers, saved_mods)
        scene.frame_set(orig_frame, subframe=orig_subframe)

    fps = float(scene.render.fps) / max(1e-6, float(scene.render.fps_base))
    unit_scale = float(getattr(getattr(scene, "unit_settings", None), "scale_length", 1.0) or 1.0)
    return {
        "frames": frames,
        "fps": fps,
        "unit_scale": unit_scale,
        "was_rest_position": was_rest_pos,
        "positions": pos_out,
        "rotations": rot_out,
        "rest_rotations": rest_rots,
    }


def extract_vertex_weights(mesh_obj, active_indices=None):
    """Extract per-vertex weight dicts ``list[dict[str, float]]`` (only reading ``active_indices`` if provided)."""
    vgs = {vg.index: vg.name for vg in mesh_obj.vertex_groups}
    verts = mesh_obj.data.vertices
    n_v = len(verts)
    if active_indices is None:
        out = []
        for v in verts:
            d = {}
            for g in v.groups:
                nm = vgs.get(g.group)
                if nm is not None and g.weight > 1e-6:
                    d[nm] = float(g.weight)
            out.append(d)
        return out
    out = [{} for _ in range(n_v)]
    for vi in active_indices:
        v = verts[int(vi)]
        d = {}
        for g in v.groups:
            nm = vgs.get(g.group)
            if nm is not None and g.weight > 1e-6:
                d[nm] = float(g.weight)
        out[int(vi)] = d
    return out


def write_vertex_weights(mesh_obj, modified_indices, new_weights, touched_group_names):
    """Write redistributed vertex weights on ``modified_indices`` cleanly."""
    if not modified_indices:
        return
    vg_map = {}
    for gname in touched_group_names:
        vg = mesh_obj.vertex_groups.get(gname)
        if vg is None:
            vg = mesh_obj.vertex_groups.new(name=gname)
        vg_map[gname] = vg
    all_vgs = {vg.name: vg for vg in mesh_obj.vertex_groups}
    idx_to_name = {vg.index: vg.name for vg in mesh_obj.vertex_groups}
    verts = mesh_obj.data.vertices
    for vi in modified_indices:
        wdict = new_weights[vi]
        v = verts[vi]
        existing_names = [idx_to_name[g.group] for g in v.groups if g.group in idx_to_name]
        for gn in existing_names:
            if gn not in wdict and gn in all_vgs:
                all_vgs[gn].remove([vi])
        for gn, val in wdict.items():
            vg = all_vgs.get(gn) or vg_map.get(gn)
            if vg is None:
                vg = mesh_obj.vertex_groups.new(name=gn)
                all_vgs[gn] = vg
                idx_to_name[vg.index] = gn
            if val > 1e-6:
                vg.add([vi], float(val), "REPLACE")
            else:
                vg.remove([vi])


def restore_vertex_weights(mesh_obj, backup_dict, injected_bone_names=()):
    """Restore pre-jiggle vertex weights from ``backup_dict`` and remove injected empty groups."""
    if mesh_obj is None or mesh_obj.type != "MESH" or mesh_obj.data is None:
        return 0
    if not backup_dict and not injected_bone_names:
        return 0
    all_vgs = {vg.name: vg for vg in mesh_obj.vertex_groups}
    idx_to_name = {vg.index: vg.name for vg in mesh_obj.vertex_groups}
    verts = mesh_obj.data.vertices
    restored = 0
    n_v = len(verts)
    for vi_str, orig_map in (backup_dict or {}).items():
        vi = int(vi_str)
        if vi < 0 or vi >= n_v:
            continue
        v = verts[vi]
        cur_names = [idx_to_name[g.group] for g in v.groups if g.group in idx_to_name]
        for gn in cur_names:
            if gn not in orig_map and gn in all_vgs:
                all_vgs[gn].remove([vi])
        for gn, val in orig_map.items():
            vg = all_vgs.get(gn)
            if vg is None:
                vg = mesh_obj.vertex_groups.new(name=gn)
                all_vgs[gn] = vg
                idx_to_name[vg.index] = gn
            vg.add([vi], float(val), "REPLACE")
        restored += 1

    for jb in injected_bone_names:
        vg = mesh_obj.vertex_groups.get(jb)
        if vg is not None:
            mesh_obj.vertex_groups.remove(vg)
    return restored
