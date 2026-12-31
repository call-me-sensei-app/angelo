# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Exact barycentric Darboux surface-anchor engine (pure NumPy + lazy bpy, cross-platform).

Locks costume trims, ornaments, ribbons, and art-traced 2D face curves to host mesh triangles
using exact nearest-triangle search, scale-invariant barycentric weights ``(u, v, w)``, and
reflection-aware orthonormal Darboux frames ``(T, B, N)``.
"""

import json
import uuid

from .anchors_math import (  # noqa: F401
    _closest_point_on_triangle,
    _darboux_frame_np,
    _norm_uvw,
    _signed_vol_sign,
    _topology_fingerprint,
    compute_barycentric_anchor_records,
    evaluate_barycentric_anchors,
)
from .spec import CHAR_ANCHOR_PROP

PARAM_UID_PROP = "angelo_param_uid"


def ensure_param_uid(obj):
    """Return or stamp a persistent UUID4 ownership token on ``obj`` (and single-user ``obj.data``)."""
    if obj is None:
        return ""
    data_blk = getattr(obj, "data", None)
    uid = obj.get(PARAM_UID_PROP)
    if not isinstance(uid, str) or not uid:
        if data_blk is not None and getattr(data_blk, "users", 1) == 1:
            duid = data_blk.get(PARAM_UID_PROP)
            if isinstance(duid, str) and duid:
                uid = duid
    if not isinstance(uid, str) or not uid:
        uid = uuid.uuid4().hex[:16]
    obj[PARAM_UID_PROP] = uid
    if data_blk is not None and getattr(data_blk, "users", 1) == 1:
        data_blk[PARAM_UID_PROP] = uid
    return uid


def read_param_uid(obj):
    if obj is None:
        return ""
    uid = obj.get(PARAM_UID_PROP)
    if isinstance(uid, str) and uid:
        return uid
    data_blk = getattr(obj, "data", None)
    if data_blk is not None:
        duid = data_blk.get(PARAM_UID_PROP)
        if isinstance(duid, str) and duid:
            return duid
    return ""


def _effective_world_matrix(obj, world_matrix_override=None):
    import numpy as np

    if world_matrix_override is not None:
        return np.asarray(world_matrix_override, dtype=np.float64)
    return np.asarray(obj.matrix_world, dtype=np.float64)


def _obj_world_verts_tris(obj, *, eval_shape_keys=True, world_matrix_override=None):
    """Extract world-space vertices (evaluating active shape keys by default) and loop triangles."""
    import numpy as np

    mesh = obj.data
    n_v = len(mesh.vertices)
    if eval_shape_keys and getattr(mesh, "shape_keys", None) is not None:
        try:
            from ...char_body_eval import eval_shape_key_rest_local
            local_v = eval_shape_key_rest_local(obj)
        except Exception:
            co = np.empty(n_v * 3, dtype=np.float64)
            mesh.vertices.foreach_get("co", co)
            local_v = co.reshape(n_v, 3)
    else:
        co = np.empty(n_v * 3, dtype=np.float64)
        mesh.vertices.foreach_get("co", co)
        local_v = co.reshape(n_v, 3)

    mw = _effective_world_matrix(obj, world_matrix_override)
    verts_w = local_v @ mw[:3, :3].T + mw[:3, 3]
    mesh.calc_loop_triangles()
    n_t = len(mesh.loop_triangles)
    tv = np.empty(n_t * 3, dtype=np.int32)
    if n_t > 0:
        mesh.loop_triangles.foreach_get("vertices", tv)
    return verts_w, tv.reshape(n_t, 3), (1 if float(np.linalg.det(mw[:3, :3])) >= 0.0 else -1)


def resolve_live_name(context, obj):
    """Return the committed/live object name for ``obj`` whether in a staged context or direct scene."""
    if obj is None:
        return ""
    extras = getattr(context, "extras", None)
    if isinstance(extras, dict):
        from ...program_names import committed_name, current_name
        for mapping in (getattr(context, "objects", None), getattr(context, "aliases", None)):
            if isinstance(mapping, dict):
                for ref, cand in mapping.items():
                    if cand == obj:
                        return current_name(extras, ref, obj)
        return committed_name(extras, obj)
    return obj.name


def write_local_verts_preserving_keys(mesh, new_local):
    """Write ``new_local`` ``(N, 3)`` onto ``mesh`` while keeping relative shape keys synchronized."""
    import numpy as np

    n_v = len(mesh.vertices)
    old_co = np.empty(n_v * 3, dtype=np.float64)
    mesh.vertices.foreach_get("co", old_co)
    delta = np.asarray(new_local, dtype=np.float64) - old_co.reshape(n_v, 3)
    flat = np.ascontiguousarray(new_local, dtype=np.float32).ravel()
    mesh.vertices.foreach_set("co", flat)
    sk = getattr(mesh, "shape_keys", None)
    if sk is not None and sk.key_blocks:
        ref_kb = sk.reference_key or sk.key_blocks[0]
        ref_kb.data.foreach_set("co", flat)
        buf = np.empty(n_v * 3, dtype=np.float64)
        for kb in sk.key_blocks:
            if kb == ref_kb or kb.name == "_Angelo_ParamBase":
                continue
            kb.data.foreach_get("co", buf)
            kb.data.foreach_set("co", np.ascontiguousarray(buf.reshape(n_v, 3) + delta, dtype=np.float32).ravel())
    mesh.update()


def bind_object_to_host_triangles(
    anchored_obj,
    host_obj,
    *,
    rigid_group=False,
    role="TRIM",
    host_name=None,
    anchored_world_matrix=None,
    subset_indices=None,
):
    """Store exact barycentric Darboux surface-anchor metadata on ``anchored_obj``."""
    hv, ht, h_hand = _obj_world_verts_tris(host_obj)
    av, _at, _a_hand = _obj_world_verts_tris(anchored_obj, world_matrix_override=anchored_world_matrix)
    if subset_indices is not None:
        idx_list = [int(i) for i in subset_indices if 0 <= int(i) < len(av)]
        sample_pts = av[idx_list] if idx_list else av
    else:
        idx_list = None
        sample_pts = av
    payload = compute_barycentric_anchor_records(
        hv, ht, sample_pts, rigid_group=rigid_group, host_handedness=h_hand,
    )
    payload["host_object"] = str(host_name or host_obj.name)
    payload["host_uid"] = ensure_param_uid(host_obj)
    payload["host_vertex_count"] = len(host_obj.data.vertices)
    payload["role"] = str(role)
    if idx_list is not None:
        payload["subset_indices"] = idx_list
    payload_str = json.dumps(payload, separators=(",", ":"))
    anchored_obj[CHAR_ANCHOR_PROP] = payload_str
    if getattr(anchored_obj, "data", None) is not None and getattr(anchored_obj.data, "users", 1) == 1:
        anchored_obj.data[CHAR_ANCHOR_PROP] = payload_str
    return payload


def read_anchor_payload(obj):
    """Read anchor payload preferring object-level ownership (safe under ``Alt+D`` linked data)."""
    if obj is None:
        return None
    raw = obj.get(CHAR_ANCHOR_PROP)
    if not isinstance(raw, str) or not raw:
        data_blk = getattr(obj, "data", None)
        raw = data_blk.get(CHAR_ANCHOR_PROP) if data_blk is not None else None
    if not isinstance(raw, str) or not raw:
        return None
    try:
        data = json.loads(raw)
        return data if isinstance(data, dict) else None
    except ValueError:
        return None


def _validate_host_match(data, host_obj, hv, ht):
    if int(data.get("host_vertex_count", -1)) != len(hv):
        return False, "TOPOLOGY_CHANGED"
    exp_hash = data.get("host_tri_hash")
    if isinstance(exp_hash, str) and exp_hash:
        if _topology_fingerprint(len(hv), ht) != exp_hash:
            return False, "TOPOLOGY_CONNECTIVITY_CHANGED"
    return True, None


def update_anchored_object_from_host(anchored_obj, host_obj):
    """Re-seat ``anchored_obj`` onto deformed ``host_obj`` preserving shape keys and guarding singular transforms."""
    import numpy as np

    data = read_anchor_payload(anchored_obj)
    if data is None or host_obj is None or host_obj.type != "MESH" or anchored_obj.type != "MESH":
        return {"updated": False, "reason": "INVALID_ANCHOR", "max_drift_mm": None}
    hv, ht, h_hand = _obj_world_verts_tris(host_obj)
    ok_topo, reason = _validate_host_match(data, host_obj, hv, ht)
    if not ok_topo:
        return {"updated": False, "reason": reason, "max_drift_mm": None}
    mw_a = np.asarray(anchored_obj.matrix_world, dtype=np.float64)
    if abs(float(np.linalg.det(mw_a[:3, :3]))) <= 1e-12:
        return {"updated": False, "reason": "SINGULAR_TRANSFORM", "max_drift_mm": None}

    new_world = evaluate_barycentric_anchors(hv, data, host_handedness=h_hand)
    subset = data.get("subset_indices")
    n_v = len(anchored_obj.data.vertices)
    if new_world is None:
        return {"updated": False, "reason": "ANCHOR_MISMATCH", "max_drift_mm": None}
    inv_mw = np.linalg.inv(mw_a)
    if subset is not None:
        if len(new_world) != len(subset):
            return {"updated": False, "reason": "ANCHOR_MISMATCH", "max_drift_mm": None}
        co = np.empty(n_v * 3, dtype=np.float64)
        anchored_obj.data.vertices.foreach_get("co", co)
        local_all = co.reshape(n_v, 3)
        local_sub = new_world @ inv_mw[:3, :3].T + inv_mw[:3, 3]
        local_all[np.asarray(subset, dtype=np.int32)] = local_sub
        write_local_verts_preserving_keys(anchored_obj.data, local_all)
    else:
        if len(new_world) != n_v:
            return {"updated": False, "reason": "ANCHOR_MISMATCH", "max_drift_mm": None}
        local_v = new_world @ inv_mw[:3, :3].T + inv_mw[:3, 3]
        write_local_verts_preserving_keys(anchored_obj.data, local_v)
    drift = measure_anchor_drift_mm(anchored_obj, host_obj)
    return {"updated": True, "object": anchored_obj.name, "max_drift_mm": drift}


def measure_anchor_drift_mm(anchored_obj, host_obj):
    """Independently measure max millimeter drift between ``anchored_obj`` and Darboux target (``None`` if invalid)."""
    import numpy as np

    data = read_anchor_payload(anchored_obj)
    if data is None or host_obj is None or host_obj.type != "MESH" or anchored_obj.type != "MESH":
        return None
    hv, ht, h_hand = _obj_world_verts_tris(host_obj)
    ok_topo, _reason = _validate_host_match(data, host_obj, hv, ht)
    if not ok_topo:
        return None
    expected = evaluate_barycentric_anchors(hv, data, host_handedness=h_hand)
    if expected is None:
        return None
    cur, _ct, _ah = _obj_world_verts_tris(anchored_obj)
    subset = data.get("subset_indices")
    if subset is not None:
        if len(expected) != len(subset) or (subset and max(subset) >= len(cur)):
            return None
        cur_eval = cur[np.asarray(subset, dtype=np.int32)]
    else:
        if len(expected) != len(cur):
            return None
        cur_eval = cur
    return round(float(np.max(np.linalg.norm(cur_eval - expected, axis=1)) * 1000.0), 4)
