# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Layered Dressing (Start From Solved Frame / Back To First Start), Waist-Slide Check & Surface-Following Hold."""

import hashlib
import json
import math
import re

import numpy as np

from ... import mesh_buffers
from .spec import (
    TAILOR_FIRST_START_KEY, TAILOR_FLAT_REST_KEY, TAILOR_META_PROP, TAILOR_WAIST_HOLD_PROP,
)


_SIM_KEY_RE = re.compile(r"^(?:AngeloSim_F-?\d+|Angelo_Sim_F?-?\d+|Angelo_F-?\d+)$")
_SIM_DP_RE = re.compile(r'key_blocks\[["\'](?:AngeloSim_F-?\d+|Angelo_Sim_F?-?\d+|Angelo_F-?\d+)["\']\]')


def _is_owned_sim_key_name(name):
    return bool(_SIM_KEY_RE.match(str(name or "")))


def _iter_nla_strips(strips):
    for st in (strips or ()):
        yield st
        sub = getattr(st, "strips", None)
        if sub:
            yield from _iter_nla_strips(sub)


def _is_action_slot_shared(sk, act, slot_h):
    """Return True if any other shape-key datablock or NLA strip (incl. nested meta strips) binds (action, slot_h)."""
    try:
        import bpy
        for other in getattr(bpy.data, "shape_keys", ()):
            oad = getattr(other, "animation_data", None)
            if oad is None:
                continue
            if other is not sk and getattr(oad, "action", None) == act:
                if getattr(getattr(oad, "action_slot", None), "handle", None) == slot_h:
                    return True
            for trk in (getattr(oad, "nla_tracks", None) or ()):
                for st in _iter_nla_strips(getattr(trk, "strips", None)):
                    if getattr(st, "action", None) == act:
                        sh = getattr(getattr(st, "action_slot", None), "handle", None)
                        if sh is None:
                            sh = getattr(st, "action_slot_handle", None)
                        if sh is None or sh == slot_h:
                            return True
    except Exception:
        pass
    return False


def _suspend_owned_sim_shape_keys(sk):
    """Zero, mute & scope-clean ONLY exclusively owned Angelo sim playback keys (never touches shared slots or artist keys)."""
    if sk is None:
        return
    for kb in sk.key_blocks[1:]:
        if _is_owned_sim_key_name(kb.name):
            kb.value, kb.mute = 0.0, True
    ad = getattr(sk, "animation_data", None)
    act = getattr(ad, "action", None) if ad is not None else None
    if act is None:
        return
    if hasattr(act, "layers"):
        slot = getattr(ad, "action_slot", None)
        slot_h = getattr(slot, "handle", None) if slot is not None else None
        if slot_h is None or _is_action_slot_shared(sk, act, slot_h):
            return
        for layer in act.layers:
            for strip in getattr(layer, "strips", ()):
                for cb in getattr(strip, "channelbags", ()):
                    if getattr(cb, "slot_handle", None) != slot_h:
                        continue
                    fcs = getattr(cb, "fcurves", None)
                    if fcs is not None:
                        for fc in [c for c in list(fcs) if _SIM_DP_RE.search(str(getattr(c, "data_path", "")))]:
                            fcs.remove(fc)
    elif hasattr(act, "fcurves") and getattr(act, "users", 1) <= 1:
        for fc in [c for c in list(act.fcurves) if _SIM_DP_RE.search(str(getattr(c, "data_path", "")))]:
            act.fcurves.remove(fc)


def _topology_hash(mesh):
    h = hashlib.sha256()
    h.update(f"v={len(mesh.vertices)};e={len(mesh.edges)};p={len(mesh.polygons)}|".encode("utf-8"))
    for p in mesh.polygons:
        h.update(",".join(str(int(vi)) for vi in p.vertices).encode("utf-8"))
        h.update(b";")
    return h.hexdigest()[:16]


def _read_mesh_local_coords(mesh):
    n = len(mesh.vertices)
    buf = np.empty(n * 3, dtype=np.float32)
    mesh_buffers.read_positions(mesh, buf)
    return buf.reshape(n, 3).astype(np.float64)


def _write_mesh_local_coords(mesh, coords):
    arr = np.ascontiguousarray(coords, dtype=np.float32).reshape(-1)
    mesh_buffers.write_positions(mesh, arr)
    mesh.update()


def resolve_flat_rest_world(obj):
    """Return immutable metric flat rest coordinates in world space if authored (Angelo_PatternFlat -> _Angelo_FirstStart)."""
    if obj is None or obj.type != "MESH" or obj.data is None:
        return None
    sk = getattr(obj.data, "shape_keys", None)
    if sk is None:
        return None
    n = len(obj.data.vertices)
    if TAILOR_FLAT_REST_KEY in sk.key_blocks:
        key_name = TAILOR_FLAT_REST_KEY
    elif TAILOR_FIRST_START_KEY in sk.key_blocks:
        key_name = TAILOR_FIRST_START_KEY
    else:
        return None
    kb = sk.key_blocks[key_name]
    if len(kb.data) != n:
        return None
    buf = np.empty(n * 3, dtype=np.float32)
    kb.data.foreach_get("co", buf)
    mw = np.array(obj.matrix_world, dtype=np.float64)
    return buf.reshape(n, 3).astype(np.float64) @ mw[:3, :3].T + mw[:3, 3]


def start_from_solved_frame(obj, scene, *, frame=None, depsgraph=None):
    """Freeze the evaluated solved garment pose as the new simulation start while preserving immutable rest & first-start."""
    if obj is None or obj.type != "MESH" or obj.data is None or not obj.data.vertices:
        raise ValueError("START_FROM_FRAME requires a valid MESH garment object")
    mesh = obj.data
    n_v = len(mesh.vertices)
    topo_h = _topology_hash(mesh)

    # 1. Capture immutable _Angelo_FirstStart ONCE on first layering (prefer pre-sim Angelo_SimRest if APPLY_FRAME already ran!).
    if mesh.shape_keys is None:
        obj.shape_key_add(name="Basis", from_mix=False)
    sk = mesh.shape_keys
    if TAILOR_FIRST_START_KEY not in sk.key_blocks:
        if "Angelo_SimRest" in sk.key_blocks and len(sk.key_blocks["Angelo_SimRest"].data) == n_v:
            buf_r = np.empty(n_v * 3, dtype=np.float32)
            sk.key_blocks["Angelo_SimRest"].data.foreach_get("co", buf_r)
            base_co = buf_r.reshape(n_v, 3).astype(np.float64)
        else:
            base_co = _read_mesh_local_coords(mesh)
        kb = obj.shape_key_add(name=TAILOR_FIRST_START_KEY, from_mix=False)
        kb.value = 0.0
        kb.data.foreach_set("co", base_co.astype(np.float32).ravel())

    # 2. Sample evaluated simulated surface (before Finished View modifiers).
    if depsgraph is None:
        try:
            import bpy
            depsgraph = bpy.context.evaluated_depsgraph_get()
        except Exception:
            depsgraph = None
    orig_frame = int(scene.frame_current) if scene is not None else 1
    target_frame = int(frame) if frame is not None else orig_frame
    changed_frame = False
    if scene is not None and target_frame != orig_frame:
        scene.frame_set(target_frame)
        changed_frame = True
    muted = []
    for m in obj.modifiers:
        if m.name.startswith("Angelo_FinishedView") or m.type in ("SUBSURF", "SOLIDIFY"):
            if m.show_viewport:
                m.show_viewport = False
                muted.append(m)
    try:
        if depsgraph is not None and hasattr(depsgraph, "update"):
            depsgraph.update()
        ev = obj.evaluated_get(depsgraph) if depsgraph is not None else obj
        ev_me = ev.to_mesh()
        try:
            if len(ev_me.vertices) != n_v:
                raise ValueError(f"START_FROM_FRAME vertex mismatch ({len(ev_me.vertices)} != {n_v}); disable topology modifiers first")
            solved = np.empty(n_v * 3, dtype=np.float32)
            ev_me.vertices.foreach_get("co", solved)
            solved = solved.reshape(n_v, 3).astype(np.float64)
        finally:
            ev.to_mesh_clear()
    finally:
        for m in muted:
            m.show_viewport = True
        if changed_frame and scene is not None:
            scene.frame_set(orig_frame)

    # 3. Write solved pose into Basis, active vertices & Angelo_SimRest; suspend ONLY owned Angelo sim playback keys!
    _write_mesh_local_coords(mesh, solved)
    solved_f32 = solved.astype(np.float32).ravel()
    sk.key_blocks[0].data.foreach_set("co", solved_f32)
    if "Angelo_SimRest" in sk.key_blocks and len(sk.key_blocks["Angelo_SimRest"].data) == n_v:
        sk.key_blocks["Angelo_SimRest"].data.foreach_set("co", solved_f32)
    _suspend_owned_sim_shape_keys(sk)

    meta = {}
    if TAILOR_META_PROP in mesh:
        try:
            meta = json.loads(str(mesh[TAILOR_META_PROP]))
        except (ValueError, TypeError):
            meta = {}
    meta["layered_start_frame"] = int(target_frame)
    meta["layered_start_count"] = int(meta.get("layered_start_count", 0)) + 1
    meta["first_start_topology_hash"] = meta.get("first_start_topology_hash") or topo_h
    meta["has_flat_rest"] = bool(TAILOR_FLAT_REST_KEY in sk.key_blocks)
    mesh[TAILOR_META_PROP] = json.dumps(meta, sort_keys=True)

    first_co = np.empty(n_v * 3, dtype=np.float32)
    sk.key_blocks[TAILOR_FIRST_START_KEY].data.foreach_get("co", first_co)
    delta_mm = float(np.max(np.linalg.norm(solved - first_co.reshape(n_v, 3), axis=1))) * 1000.0
    return {
        "object": obj.name, "started_from_frame": int(target_frame), "layered_start_count": int(meta["layered_start_count"]),
        "first_start_preserved": True, "flat_rest_preserved": bool(meta["has_flat_rest"]),
        "topology_hash": topo_h, "max_shift_from_first_start_mm": round(delta_mm, 3),
    }


def back_to_first_start(obj):
    """Restore exact original placement from immutable ``_Angelo_FirstStart`` (0.000 mm drift)."""
    if obj is None or obj.type != "MESH" or obj.data is None:
        raise ValueError("BACK_TO_FIRST_START requires a valid MESH garment object")
    mesh = obj.data
    sk = getattr(mesh, "shape_keys", None)
    if sk is None or TAILOR_FIRST_START_KEY not in sk.key_blocks:
        raise ValueError(f"Object {obj.name!r} has no saved {TAILOR_FIRST_START_KEY!r} snapshot")
    kb = sk.key_blocks[TAILOR_FIRST_START_KEY]
    n_v = len(mesh.vertices)
    if len(kb.data) != n_v:
        raise ValueError(f"First-start vertex count mismatch ({len(kb.data)} != {n_v})")
    first_co = np.empty(n_v * 3, dtype=np.float32)
    kb.data.foreach_get("co", first_co)
    _write_mesh_local_coords(mesh, first_co.reshape(n_v, 3))
    sk.key_blocks[0].data.foreach_set("co", first_co)
    if "Angelo_SimRest" in sk.key_blocks and len(sk.key_blocks["Angelo_SimRest"].data) == n_v:
        sk.key_blocks["Angelo_SimRest"].data.foreach_set("co", first_co)
    _suspend_owned_sim_shape_keys(sk)
    readback = _read_mesh_local_coords(mesh)
    err_mm = float(np.max(np.linalg.norm(readback - first_co.reshape(n_v, 3).astype(np.float64), axis=1))) * 1000.0 if n_v > 0 else 0.0
    return {"object": obj.name, "restored_first_start": True, "max_restore_error_mm": round(err_mm, 6)}


def _slice_body_girth_at_z(body_verts_world, z_val, band_m=0.025):
    z = body_verts_world[:, 2]
    mask = np.abs(z - float(z_val)) <= float(band_m)
    if int(np.sum(mask)) < 6:
        idx = np.argsort(np.abs(z - float(z_val)))[:max(8, min(32, len(body_verts_world)))]
        pts = body_verts_world[idx, :2]
    else:
        pts = body_verts_world[mask, :2]
    ctr = pts.mean(axis=0)
    ang = np.arctan2(pts[:, 1] - ctr[1], pts[:, 0] - ctr[0])
    # Bin into 24 angular sectors for convex-like outer perimeter estimate.
    bins = np.linspace(-math.pi, math.pi, 25)
    ring = []
    for bi in range(24):
        m = (ang >= bins[bi]) & (ang < bins[bi + 1])
        if np.any(m):
            sub = pts[m]
            r2 = np.sum((sub - ctr) ** 2, axis=1)
            ring.append(sub[int(np.argmax(r2))])
    if len(ring) < 3:
        r_mean = float(np.mean(np.linalg.norm(pts - ctr, axis=1)))
        return 2.0 * math.pi * r_mean
    r_arr = np.asarray(ring, dtype=np.float64)
    diffs = np.roll(r_arr, -1, axis=0) - r_arr
    return float(np.sum(np.linalg.norm(diffs, axis=1)))


def _detect_top_opening_verts(obj, verts_world):
    """Isolate connected boundary loops and select the primary top/waist opening loop."""
    z = verts_world[:, 2]
    z_max, span = float(z.max()), max(0.02, float(z.max()) - float(z.min()))
    edge_cnt = {}
    for p in obj.data.polygons:
        vs, m = p.vertices, len(p.vertices)
        for i in range(m):
            a, b = int(vs[i]), int(vs[(i + 1) % m])
            ek = (a, b) if a < b else (b, a)
            edge_cnt[ek] = edge_cnt.get(ek, 0) + 1
    adj = {}
    for (a, b), c in edge_cnt.items():
        if c == 1:
            adj.setdefault(a, []).append(b); adj.setdefault(b, []).append(a)
    visited, loops = set(), []
    for start in sorted(adj.keys()):
        if start in visited: continue
        comp, stack = [], [start]; visited.add(start)
        while stack:
            cur = stack.pop(); comp.append(cur)
            for nb in adj.get(cur, ()):
                if nb not in visited: visited.add(nb); stack.append(nb)
        if len(comp) >= 4: loops.append(sorted(comp))
    top_loops = [lp for lp in loops if float(np.mean(verts_world[lp, 2])) >= z_max - min(0.06, span * 0.18)]
    if top_loops:
        gxy = verts_world[:, :2].mean(axis=0)
        return min(top_loops, key=lambda lp: (float(np.linalg.norm(verts_world[lp, :2].mean(axis=0) - gxy)), -float(np.mean(verts_world[lp, 2]))))
    cand = [v for v in sorted(adj.keys()) if verts_world[v, 2] >= z_max - min(0.045, span * 0.14)]
    return cand if len(cand) >= 4 else np.where(z >= z_max - min(0.04, span * 0.12))[0].tolist()


from .allowance_geom import closest_point_on_tri as _closest_point_on_tri


def check_fit_slide(garment_obj, body_obj, *, depsgraph=None):
    """Measure garment waist/top-opening circumference vs body girth profile below it to predict sliding."""
    if garment_obj is None or garment_obj.type != "MESH" or body_obj is None or body_obj.type != "MESH":
        raise ValueError("CHECK_FIT_SLIDE requires valid garment and body MESH objects")
    if depsgraph is None:
        try:
            import bpy
            depsgraph = bpy.context.evaluated_depsgraph_get()
        except Exception:
            depsgraph = None
    # Sample evaluated garment pose (before Finished View modifiers) against evaluated body.
    def _eval_world(o, fallback_mesh=False):
        ev = o.evaluated_get(depsgraph) if depsgraph is not None else o
        me = ev.to_mesh()
        try:
            n = len(me.vertices)
            if n > 0 and (not fallback_mesh or n == len(o.data.vertices)):
                co = np.empty(n * 3, dtype=np.float32)
                me.vertices.foreach_get("co", co)
                mw = np.array(ev.matrix_world, dtype=np.float64)
                return co.reshape(n, 3).astype(np.float64) @ mw[:3, :3].T + mw[:3, 3]
        finally:
            ev.to_mesh_clear()
        loc = _read_mesh_local_coords(o.data)
        mw = np.array(o.matrix_world, dtype=np.float64)
        return loc @ mw[:3, :3].T + mw[:3, 3]

    g_w = _eval_world(garment_obj, fallback_mesh=True)
    b_w = _eval_world(body_obj, fallback_mesh=False)

    rim_ids = _detect_top_opening_verts(garment_obj, g_w)
    rim_pts = g_w[rim_ids]
    z_top = float(np.mean(rim_pts[:, 2]))
    ctr = rim_pts[:, :2].mean(axis=0)
    ang = np.arctan2(rim_pts[:, 1] - ctr[1], rim_pts[:, 0] - ctr[0])
    order = np.argsort(ang)
    ordered = rim_pts[order, :2]
    open_girth = float(np.sum(np.linalg.norm(np.roll(ordered, -1, axis=0) - ordered, axis=1)))
    body_girth_top = _slice_body_girth_at_z(b_w, z_top)

    # Walk downward in 10 mm increments to find where body girth catches the opening.
    b_z_min, slide_drop_m, caught = float(b_w[:, 2].min()), 0.0, False
    if open_girth > body_girth_top * 1.005:
        for step in range(1, 45):
            zq = z_top - step * 0.01
            if zq < b_z_min:
                slide_drop_m = max(0.0, z_top - b_z_min); break
            if _slice_body_girth_at_z(b_w, zq) >= open_girth:
                slide_drop_m, caught = step * 0.01, True; break
        else:
            slide_drop_m = 0.45
    else:
        caught = True

    ease_mm, will_slide = (open_girth - body_girth_top) * 1000.0, bool(slide_drop_m > 0.015)
    return {
        "garment": garment_obj.name, "body": body_obj.name, "opening_vertex_count": len(rim_ids),
        "opening_z_m": round(z_top, 4), "opening_girth_mm": round(open_girth * 1000.0, 2),
        "body_girth_mm": round(body_girth_top * 1000.0, 2), "circumferential_ease_mm": round(ease_mm, 2),
        "predicted_slide_mm": round(slide_drop_m * 1000.0, 2), "caught_by_body": bool(caught),
        "will_slide": will_slide, "recommend_hold_waist": will_slide,
    }


def _restore_pin_weights(garment_obj, vg, vert_ids, prev_w, *, exclude=()):
    """Restore prior pin weights on ``vert_ids`` without clobbering artist-authored pins."""
    if vg is None or not vert_ids:
        return
    n_v, excl = len(garment_obj.data.vertices), set(exclude)
    for vi in vert_ids:
        ivi = int(vi)
        if ivi in excl or not (0 <= ivi < n_v):
            continue
        sk_v = str(ivi)
        if sk_v in prev_w and prev_w[sk_v] is not None:
            vg.add([ivi], float(prev_w[sk_v]), "REPLACE")
        else:
            try: vg.remove([ivi])
            except RuntimeError: pass


def hold_waist_to_body(garment_obj, body_obj, *, pin_group_name="angelo_pin", hold_stiffness=850.0,
                       hold_damping=0.18, vertex_indices=None, clear=False):
    """Pin top opening / selected waist rim to surface-following body anchors (writes angelo_pin + barycentric anchor metadata)."""
    if garment_obj is None or garment_obj.type != "MESH" or garment_obj.data is None:
        raise ValueError("HOLD_WAIST requires a valid MESH garment object")
    if clear:
        had_prop, prev_rec = (TAILOR_WAIST_HOLD_PROP in garment_obj.data), {}
        if had_prop:
            try: prev_rec = json.loads(str(garment_obj.data[TAILOR_WAIST_HOLD_PROP]))
            except (ValueError, TypeError): prev_rec = {}
            del garment_obj.data[TAILOR_WAIST_HOLD_PROP]
            vg = garment_obj.vertex_groups.get("angelo_waist_hold")
            if vg is not None:
                if prev_rec.get("created_waist_group") is True:
                    garment_obj.vertex_groups.remove(vg)
                else:
                    _restore_pin_weights(garment_obj, vg, prev_rec.get("vertex_indices") or (), prev_rec.get("prev_waist_weights") or {})
        p_name = str(prev_rec.get("pin_group") or pin_group_name)
        _restore_pin_weights(garment_obj, garment_obj.vertex_groups.get(p_name), prev_rec.get("vertex_indices") or (), prev_rec.get("prev_pin_weights") or {})
        return {"garment": garment_obj.name, "cleared": had_prop, "held_vertices": 0}

    g_mw = np.array(garment_obj.matrix_world, dtype=np.float64)
    g_w = _read_mesh_local_coords(garment_obj.data) @ g_mw[:3, :3].T + g_mw[:3, 3]
    rim_ids = [int(v) for v in vertex_indices if 0 <= int(v) < len(g_w)] if vertex_indices else _detect_top_opening_verts(garment_obj, g_w)
    if not rim_ids:
        raise ValueError("HOLD_WAIST could not detect any waist/opening vertices to hold")

    prior_rec = {}
    if TAILOR_WAIST_HOLD_PROP in garment_obj.data:
        try: prior_rec = json.loads(str(garment_obj.data[TAILOR_WAIST_HOLD_PROP]))
        except (ValueError, TypeError): prior_rec = {}
    prior_same_group = (str(prior_rec.get("pin_group") or "") == str(pin_group_name))
    prior_prev_w = dict(prior_rec.get("prev_pin_weights") or {}) if prior_same_group else {}

    if prior_rec and not prior_same_group and prior_rec.get("pin_group"):
        _restore_pin_weights(garment_obj, garment_obj.vertex_groups.get(str(prior_rec["pin_group"])), prior_rec.get("vertex_indices") or (), prior_rec.get("prev_pin_weights") or {})

    existing_pin = garment_obj.vertex_groups.get(pin_group_name)
    if prior_same_group and existing_pin is not None:
        _restore_pin_weights(garment_obj, existing_pin, prior_rec.get("vertex_indices") or (), prior_prev_w, exclude=[int(v) for v in rim_ids])

    def _snap_vg_weights(vg_obj, prior_map):
        out_w, idx_g = {}, (vg_obj.index if vg_obj is not None else -1)
        for vi in rim_ids:
            sk_v = str(int(vi))
            if sk_v in prior_map:
                out_w[sk_v] = prior_map[sk_v]
                continue
            w_old = next((float(g.weight) for g in garment_obj.data.vertices[vi].groups if g.group == idx_g), None) if vg_obj is not None else None
            out_w[sk_v] = w_old
        return out_w

    prev_pin_weights = _snap_vg_weights(existing_pin, prior_prev_w)
    existing_waist = garment_obj.vertex_groups.get("angelo_waist_hold")
    created_waist = bool(prior_rec.get("created_waist_group", existing_waist is None)) if prior_rec else (existing_waist is None)
    prior_waist_w = dict(prior_rec.get("prev_waist_weights") or {}) if prior_rec else {}
    if prior_rec and existing_waist is not None:
        _restore_pin_weights(garment_obj, existing_waist, prior_rec.get("vertex_indices") or (), prior_waist_w, exclude=[int(v) for v in rim_ids])
    prev_waist_weights = _snap_vg_weights(existing_waist, prior_waist_w) if not created_waist else {}

    vg_hold = existing_waist or garment_obj.vertex_groups.new(name="angelo_waist_hold")
    vg_hold.add(rim_ids, 1.0, "REPLACE")
    vg_pin = existing_pin or garment_obj.vertex_groups.new(name=pin_group_name)
    vg_pin.add(rim_ids, 1.0, "REPLACE")

    anchors = []
    if body_obj is not None and body_obj.type == "MESH" and body_obj.data is not None and body_obj.data.vertices:
        b_mw = np.array(body_obj.matrix_world, dtype=np.float64)
        b_w = _read_mesh_local_coords(body_obj.data) @ b_mw[:3, :3].T + b_mw[:3, 3]
        b_tris, v2t = [], {}
        if hasattr(body_obj.data, "calc_loop_triangles"):
            body_obj.data.calc_loop_triangles()
            b_tris = [(int(lt.vertices[0]), int(lt.vertices[1]), int(lt.vertices[2])) for lt in body_obj.data.loop_triangles]
            for ti, t3 in enumerate(b_tris):
                for bk in t3: v2t.setdefault(bk, []).append(ti)
        for vi in rim_ids:
            pt = g_w[vi]; bi = int(np.argmin(np.linalg.norm(b_w - pt, axis=1)))
            rec_a = {"v": int(vi), "body_v": bi, "offset_m": [round(float(x), 5) for x in (pt - b_w[bi])]}
            best_d2, best_t, best_bary, best_q = 1e18, None, None, None
            for ti in v2t.get(bi, ()):
                t3 = b_tris[ti]; q, bary = _closest_point_on_tri(pt, b_w[t3[0]], b_w[t3[1]], b_w[t3[2]])
                d2 = float(np.sum((pt - q) ** 2))
                if d2 < best_d2: best_d2, best_t, best_bary, best_q = d2, t3, bary, q
            if best_t is not None:
                p0, p1, p2 = b_w[best_t[0]], b_w[best_t[1]], b_w[best_t[2]]
                e1 = p1 - p0; t_hat = e1 / max(1e-9, float(np.linalg.norm(e1)))
                nr = np.cross(e1, p2 - p0); n_hat = nr / max(1e-9, float(np.linalg.norm(nr)))
                b_hat, rel = np.cross(n_hat, t_hat), pt - best_q
                rec_a.update({"body_tri": list(best_t), "bary": [round(float(x), 6) for x in best_bary], "local_offset": [round(float(np.dot(rel, ax)), 6) for ax in (t_hat, b_hat, n_hat)]})
            anchors.append(rec_a)

    rec = {
        "body_object": body_obj.name if body_obj is not None else "", "pin_group": str(pin_group_name),
        "hold_stiffness": float(hold_stiffness), "hold_damping": float(hold_damping),
        "vertex_indices": rim_ids, "prev_pin_weights": prev_pin_weights,
        "created_waist_group": created_waist, "prev_waist_weights": prev_waist_weights, "anchors": anchors,
    }
    garment_obj.data[TAILOR_WAIST_HOLD_PROP] = json.dumps(rec, sort_keys=True)
    return {
        "garment": garment_obj.name, "body": body_obj.name if body_obj is not None else "",
        "pin_group": str(pin_group_name), "held_vertices": len(rim_ids),
        "body_anchors_bound": len(anchors), "hold_stiffness": float(hold_stiffness),
    }
