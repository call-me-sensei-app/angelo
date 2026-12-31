# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Seam closure helpers: progressive rest-length ramp, panel-pair seam IDs, truthful status & smooth weld.

Split out of ``garment_interlining``, ``garment_pattern_sim``, and ``garment_studio_pipeline`` so every
module stays strictly under the 500-line ceiling. Lazy-imports ``numpy`` and ``bpy``/``bmesh``.
"""

import math


def init_seam_ramp(pos, stitches, stitch_scale=None, stitch_rest=None, *, sew_limit=0, min_gap_m=0.015, max_ramp_frames=8):
    """Prepare progressive stitch rest-length ramp state (``n_ramp <= 60%`` of ``sew_limit``)."""
    import numpy as np

    if sew_limit < 4 or stitches is None or len(stitches) == 0:
        return None
    st = np.asarray(stitches, dtype=np.int32).reshape(-1, 2)
    n_s = len(st)
    orig_rest = (
        np.asarray(stitch_rest[:n_s], dtype=np.float32).copy()
        if (stitch_rest is not None and len(stitch_rest) >= n_s)
        else np.zeros(n_s, dtype=np.float32)
    )
    act = (
        np.asarray(stitch_scale[:n_s], dtype=np.float64) > 0.0
        if (stitch_scale is not None and len(stitch_scale) >= n_s)
        else np.ones(n_s, dtype=bool)
    )
    if not np.any(act):
        return None
    init_gaps = np.linalg.norm(pos[st[:, 0]] - pos[st[:, 1]], axis=1).astype(np.float64)
    excess = np.maximum(0.0, init_gaps[act] - orig_rest[act])
    if len(excess) == 0 or float(excess.max()) <= float(min_gap_m):
        return None
    cap = max(2, int(max_ramp_frames)) if max_ramp_frames is not None else int(sew_limit)
    n_ramp = max(2, min(int(math.floor(sew_limit * 0.65)), cap))
    return {
        "orig_rest": orig_rest,
        "init_gaps": init_gaps,
        "n_ramp": n_ramp,
        "had_orig": stitch_rest is not None,
    }


def ramped_stitch_rest(ramp_state, sew_step):
    """Compute ramped stitch rest lengths at 1-based sewing frame ``sew_step``."""
    import numpy as np

    orig = ramp_state["orig_rest"]
    n_ramp = max(1, int(ramp_state["n_ramp"]))
    frac = max(0.0, 1.0 - float(sew_step) / float(n_ramp))
    return np.maximum(orig, (ramp_state["init_gaps"] * frac).astype(np.float32)).astype(np.float32)


def derive_seam_pair_ids(seam_pairs, panel_names, faces, face_panel_ids, *, existing_ids=None):
    """Derive human-readable panel-pair seam IDs (e.g. ``back_panel__front_left_panel``) for Studio garments."""
    if seam_pairs is None or len(seam_pairs) == 0:
        return []
    n_s = len(seam_pairs)
    if existing_ids is not None and len(existing_ids) >= n_s and all(str(x or "").strip() for x in existing_ids[:n_s]):
        return [str(x) for x in existing_ids[:n_s]]

    pnames = [str(p) for p in (panel_names or ())]
    vert_pid = {}
    if faces is not None and face_panel_ids is not None and len(faces) == len(face_panel_ids):
        for poly, pid in zip(faces, face_panel_ids):
            ip = int(pid)
            for vi in poly:
                ivi = int(vi)
                if ivi not in vert_pid:
                    vert_pid[ivi] = ip

    out = []
    for pair in seam_pairs:
        a, b = int(pair[0]), int(pair[1])
        pa = vert_pid.get(a, -1)
        pb = vert_pid.get(b, -1)
        na = pnames[pa].lower() if 0 <= pa < len(pnames) else "panel"
        nb = pnames[pb].lower() if 0 <= pb < len(pnames) else "panel"
        if pa == pb and pa >= 0:
            out.append(f"{na}_seam")
        else:
            lo, hi = (na, nb) if na <= nb else (nb, na)
            out.append(f"{lo}__{hi}")
    return out


def derive_seam_pair_ids_from_mesh(garment_obj, seam_pairs, panel_names, *, existing_ids=None):
    """Derive panel-pair seam IDs directly from a Blender garment mesh's ``ATTR_PANEL_ID`` face attribute."""
    import numpy as np
    from .garment_studio_spec import ATTR_PANEL_ID

    if seam_pairs is None or len(seam_pairs) == 0:
        return []
    n_s = len(seam_pairs)
    if existing_ids is not None and len(existing_ids) >= n_s and all(str(x or "").strip() for x in existing_ids[:n_s]):
        return [str(x) for x in existing_ids[:n_s]]

    mesh = getattr(garment_obj, "data", None)
    if mesh is None:
        return derive_seam_pair_ids(seam_pairs, panel_names, None, None)
    pid_attr = mesh.attributes.get(ATTR_PANEL_ID)
    if pid_attr is None or len(pid_attr.data) != len(mesh.polygons):
        return derive_seam_pair_ids(seam_pairs, panel_names, None, None)
    pids = np.empty(len(mesh.polygons), dtype=np.int32)
    pid_attr.data.foreach_get("value", pids)
    faces = [tuple(p.vertices) for p in mesh.polygons]
    return derive_seam_pair_ids(seam_pairs, panel_names, faces, pids)


def build_drape_status(
    unclosed_seams, *, settled=True, max_seam_gap_mm=8.0, crossing_count=0, spike_count=0, extra_warnings=(),
):
    """Build consistent, backwards-compatible drape status fields (``ok``, ``status``, ``seams_closed``, ``warnings``)."""
    unclosed = list(unclosed_seams or ())
    seams_closed = (len(unclosed) == 0)
    is_settled = bool(settled)
    warns = []
    for us in unclosed:
        sid = str(us.get("id") or "seam")
        gap = float(us.get("max_gap_mm", 0.0))
        warns.append(f"Seam '{sid}' open: {gap:.1f} mm (limit {float(max_seam_gap_mm):.1f} mm)")
    if not is_settled:
        warns.append("Cloth did not settle to rest")
    if int(spike_count) > 0:
        warns.append(f"Detected {int(spike_count)} mesh spike(s)")
    if int(crossing_count) > 0:
        warns.append(f"Detected {int(crossing_count)} cloth self-intersection pair(s)")
    for ew in extra_warnings or ():
        if ew and ew not in warns:
            warns.append(str(ew))
    if not seams_closed:
        status = "SEAMS_OPEN"
    elif int(spike_count) > 0 or int(crossing_count) > 0:
        status = "DAMAGED"
    elif not is_settled:
        status = "NOT_SETTLED"
    else:
        status = "OK"
    return {
        "ok": status == "OK",
        "status": status,
        "seams_closed": seams_closed,
        "settled": is_settled,
        "warnings": warns,
    }


def smooth_pull_and_weld_seams(
    garment_obj, seam_pairs, *, merge_dist_m=0.014, seam_ids=None, body_query=None, clearance_m=0.002,
):
    """For seam pairs <= gate (<= 14 mm), pull smoothly to midpoint with 1-ring falloff, verify body clearance, then weld."""
    import numpy as np
    from . import mesh_buffers
    from .garment_quality_audit import weld_closed_seam_pairs_detailed

    mesh = getattr(garment_obj, "data", None)
    if mesh is None or seam_pairs is None or len(seam_pairs) == 0 or len(mesh.vertices) == 0:
        return weld_closed_seam_pairs_detailed(garment_obj, seam_pairs, merge_dist_m=merge_dist_m, seam_ids=seam_ids)

    gate = min(max(float(merge_dist_m), 0.001), 0.014)
    n_v = len(mesh.vertices)
    mw = np.asarray(garment_obj.matrix_world, dtype=np.float64)
    raw = np.empty(n_v * 3, dtype=np.float32)
    mesh_buffers.read_positions(mesh, raw)
    world = raw.reshape(n_v, 3).astype(np.float64) @ mw[:3, :3].T + mw[:3, 3]

    deltas = np.zeros_like(world)
    counts = np.zeros(n_v, dtype=np.float64)
    seam_set = set()
    for pair in seam_pairs:
        a, b = int(pair[0]), int(pair[1])
        if 0 <= a < n_v and 0 <= b < n_v and a != b:
            d_m = float(np.linalg.norm(world[a] - world[b]))
            if 1e-6 < d_m <= gate:
                mid = 0.5 * (world[a] + world[b])
                deltas[a] += mid - world[a]
                deltas[b] += mid - world[b]
                counts[a] += 1.0
                counts[b] += 1.0
                seam_set.add(a)
                seam_set.add(b)

    if seam_set:
        pulled = world.copy()
        s_idx = np.asarray(sorted(seam_set), dtype=np.int32)
        seam_disp = np.zeros_like(world)
        seam_disp[s_idx] = deltas[s_idx] / np.maximum(counts[s_idx, None], 1.0)
        pulled[s_idx] += seam_disp[s_idx]

        # 1-ring smooth neighbor falloff (0.35 weight) prevents a sharp pinch right next to the seam.
        nbr_sum = np.zeros_like(world)
        nbr_cnt = np.zeros(n_v, dtype=np.float64)
        for e in mesh.edges:
            u_e, v_e = int(e.vertices[0]), int(e.vertices[1])
            if u_e in seam_set and v_e not in seam_set:
                nbr_sum[v_e] += seam_disp[u_e]
                nbr_cnt[v_e] += 1.0
            elif v_e in seam_set and u_e not in seam_set:
                nbr_sum[u_e] += seam_disp[v_e]
                nbr_cnt[u_e] += 1.0
        n_idx = np.flatnonzero(nbr_cnt > 0.5)
        if len(n_idx):
            pulled[n_idx] += 0.35 * (nbr_sum[n_idx] / nbr_cnt[n_idx, None])

        if body_query is not None:
            touched = np.unique(np.concatenate([s_idx, n_idx])) if len(n_idx) else s_idx
            near, nrm, sd = body_query(pulled[touched])
            hit = sd < float(clearance_m)
            if np.any(hit):
                pulled[touched[hit]] = near[hit] + nrm[hit] * float(clearance_m)

        mw_inv = np.asarray(garment_obj.matrix_world.inverted(), dtype=np.float64)
        local_co = (pulled @ mw_inv[:3, :3].T + mw_inv[:3, 3]).astype(np.float32).ravel()
        mesh_buffers.write_positions(mesh, local_co)
        if mesh.shape_keys is not None and len(mesh.shape_keys.key_blocks) > 0:
            mesh.shape_keys.key_blocks[0].data.foreach_set("co", local_co)
        mesh.update()

    return weld_closed_seam_pairs_detailed(garment_obj, seam_pairs, merge_dist_m=gate, seam_ids=seam_ids)
