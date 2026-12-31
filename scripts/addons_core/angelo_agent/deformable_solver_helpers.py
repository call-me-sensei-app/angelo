# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Internal NumPy plasticity/tearing/DAT helpers and Blender bake/modifier helpers for Deformable Physics."""

import hashlib, os, re, tempfile, uuid  # noqa: E401
from pathlib import Path

import numpy as np

from .deformable_solver_spec import ATTR_TORN_FACE, DEFORMABLE_REST_SK, TEAR_MOD_NAME, TEAR_NG_NAME
from .deformable_solver_utils import write_pc2_point_cache
from . import mesh_buffers

_PC2_SESSION_TAG = uuid.uuid4().hex[:8]
_PC2_DOC_EPOCH = [0, False]  # [load_post_count, hooked]


def apply_dat_truncation(pos_prev, pos_cand, free_mask, *, body_query=None, body_thickness=0.003,
                         vt_pairs=(), ee_pairs=(), faces=None, edges=None, self_thickness=0.0025, gamma=0.85,
                         body_friction=0.0, return_touched=False):
    """Divide-and-Truncate (DAT) separating-plane contact truncation preventing tunneling & clipping."""
    out, trunc_count, g = pos_cand.copy(), 0, max(0.5, min(0.98, float(gamma)))
    touched = np.zeros(len(out), dtype=bool)

    if body_query is not None:
        near_p, near_n, _d = body_query(out)
        sd_cand = np.einsum("ij,ij->i", out - near_p, near_n)
        hit = (sd_cand < body_thickness) & free_mask
        if np.any(hit):
            near_p0, near_n0, _d0 = body_query(pos_prev[hit])
            gap_cur = np.einsum("ij,ij->i", pos_prev[hit] - near_p0, near_n0) - body_thickness
            gap_target = np.where(gap_cur > 1e-4, (1.0 - g) * np.minimum(gap_cur, body_thickness * 0.25), 0.0)
            dn = body_thickness + gap_target - sd_cand[hit]
            xc_proj = out[hit] + near_n[hit] * dn[:, None]
            if float(body_friction) > 0.0:
                rel_t = xc_proj - pos_prev[hit]
                rel_t = rel_t - near_n[hit] * np.einsum("ij,ij->i", rel_t, near_n[hit])[:, None]
                t_len = np.linalg.norm(rel_t, axis=1)
                sc = np.where(t_len > 1e-8, np.minimum(1.0, (float(body_friction) * np.maximum(dn, 0.0)) / np.maximum(t_len, 1e-8)), 0.0)
                xc_proj = xc_proj - rel_t * sc[:, None]
            out[hit], touched[hit] = xc_proj, True
            trunc_count += int(np.sum(hit))

    if vt_pairs and faces is not None:
        for vi, fi, _d2, q_pt, bary in vt_pairs:
            diff = out[vi] - q_pt
            dist = float(np.linalg.norm(diff))
            if 1e-7 < dist < self_thickness:
                nrm, push = diff / dist, (self_thickness - dist) * g
                if free_mask[vi]:
                    out[vi] += nrm * (0.5 * push); touched[vi] = True
                fa, fb, fc = int(faces[fi, 0]), int(faces[fi, 1]), int(faces[fi, 2])
                for fv, bw in ((fa, bary[0]), (fb, bary[1]), (fc, bary[2])):
                    if free_mask[fv]:
                        out[fv] -= nrm * (0.5 * push * bw); touched[fv] = True
                trunc_count += 1

    if ee_pairs and edges is not None:
        for e0, e1, _d2, s, t, c1, c2 in ee_pairs:
            diff = c1 - c2
            dist = float(np.linalg.norm(diff))
            if 1e-7 < dist < self_thickness:
                nrm, push = diff / dist, 0.5 * (self_thickness - dist) * g
                a0, b0, a1, b1 = int(edges[e0, 0]), int(edges[e0, 1]), int(edges[e1, 0]), int(edges[e1, 1])
                for v, w in ((a0, 1.0 - s), (b0, s)):
                    if free_mask[v]:
                        out[v] += nrm * (push * w); touched[v] = True
                for v, w in ((a1, 1.0 - t), (b1, t)):
                    if free_mask[v]:
                        out[v] -= nrm * (push * w); touched[v] = True
                trunc_count += 1
    return (out, trunc_count, touched) if return_touched else (out, trunc_count)


def build_edge_and_bend_tri_maps(tris, edges, bends):
    """Map each cloth edge and dihedral bend hinge to its incident triangle indices (for tear exclusion)."""
    edge_to_tris = {}
    for ti, (a, b, c) in enumerate(tris):
        ia, ib, ic = int(a), int(b), int(c)
        for u, v in ((ia, ib), (ib, ic), (ic, ia)):
            edge_to_tris.setdefault((min(u, v), max(u, v)), []).append(ti)
    edge_tris = [edge_to_tris.get((min(int(a), int(b)), max(int(a), int(b))), []) for a, b in edges]
    bend_tris = [edge_to_tris.get((min(int(u), int(w)), max(int(u), int(w))), []) for u, w, _o0, _o1 in bends]
    return edge_tris, bend_tris


def refresh_tear_masks(sess):
    """Recompute per-edge and per-bend dead masks from ``sess.torn_faces``."""
    torn = sess.torn_faces
    sess._edge_dead = np.array([bool(ts) and all(torn[ti] for ti in ts) for ts in sess._edge_tris], dtype=bool) if len(sess.edges) else np.zeros(0, dtype=bool)
    sess._bend_dead = np.array([any(torn[ti] for ti in ts) for ts in sess._bend_tris], dtype=bool) if len(sess.bends) else np.zeros(0, dtype=bool)
    base_hw = getattr(sess, "_base_native_hinge_weight", None)
    if base_hw is not None and len(base_hw):
        nh_tris = getattr(sess, "_native_hinge_tris", None)
        if nh_tris is not None and len(nh_tris) == len(base_hw):
            nh_dead = np.array([any(torn[ti] for ti in ts) for ts in nh_tris], dtype=bool)
        else:
            nh_dead = sess._bend_dead if len(sess._bend_dead) == len(base_hw) else np.zeros(len(base_hw), dtype=bool)
        sess._native_hinge_dead = nh_dead
        sess._native_hinge_weight = np.where(nh_dead, 0.0, base_hw).astype(np.float32)


def _hinge_angles_np(pos, hinges):
    x0, x1, x2, x3 = pos[hinges[:, 0]], pos[hinges[:, 1]], pos[hinges[:, 2]], pos[hinges[:, 3]]
    n1, n2, e = np.cross(x2 - x0, x3 - x0), np.cross(x3 - x1, x2 - x1), x3 - x2
    al, bl, el = np.linalg.norm(n1, axis=1), np.linalg.norm(n2, axis=1), np.linalg.norm(e, axis=1)
    ok = (al > 1e-7) & (bl > 1e-7) & (el > 1e-7)
    ang = np.zeros(len(hinges), dtype=np.float32)
    if np.any(ok):
        u1, u2, t_hat = n1[ok] / al[ok, None], n2[ok] / bl[ok, None], e[ok] / el[ok, None]
        ang[ok] = np.arctan2(np.einsum("ij,ij->i", t_hat, np.cross(u1, u2)), np.einsum("ij,ij->i", u1, u2)).astype(np.float32)
    return ang, ok


def initial_overstretch(sess):
    """Catch a pull applied between frames before the stretch solver can relax it."""
    if not sess.enable_tearing or sess.tet_cage is not None or not len(sess.edges):
        return False
    a, b = sess.edges.T
    lengths = np.linalg.norm(sess.pos[b] - sess.pos[a], axis=1)
    return lengths > np.maximum(sess.rest_lens, 1e-6) * sess.tear_stretch_ratio


def update_plasticity_and_tearing(sess, initial_over=False):
    """Apply yield plasticity (CPU + Metal GPU rest state) and physical cloth tearing, returning ``(new_tears, max_stretch)``."""
    new_tears, max_stretch, rest_dirty = 0, 1.0, False
    if sess.tet_cage is not None or not len(sess.edges):
        return new_tears, max_stretch

    live_e = ~sess._edge_dead
    cur_l = np.linalg.norm(sess.pos[sess.edges[:, 1]] - sess.pos[sess.edges[:, 0]], axis=1)

    if sess.enable_plasticity:
        rate = sess.plastic_flow_rate
        strain = np.abs(cur_l - sess.rest_lens) / np.maximum(sess.rest_lens, 1e-6)
        yielded = live_e & (strain > sess.yield_strain)
        if np.any(yielded):
            sess.rest_lens[yielded] += rate * (cur_l[yielded] - sess.rest_lens[yielded])
            rest_dirty = True
        if len(sess.bends):
            cur_b = np.linalg.norm(sess.pos[sess.bends[:, 3]] - sess.pos[sess.bends[:, 2]], axis=1)
            b_strain = np.abs(cur_b - sess.bend_rest_dist) / np.maximum(sess.bend_rest_dist, 1e-6)
            by = (~sess._bend_dead) & (b_strain > sess.yield_strain)
            if np.any(by):
                sess.bend_rest_dist[by] += rate * (cur_b[by] - sess.bend_rest_dist[by])
                rest_dirty = True
        # Skip upper-triangular 3D Dm^-1 plasticity when general 2x2 UV orthotropic Dm^-1 is active.
        if sess.tri_ortho is None and len(sess.tris) and sess._tri_dm_inv is not None and len(sess._tri_dm_inv) == len(sess.tris):
            p, t = sess.pos, sess.tris
            e1, e2 = p[t[:, 1]] - p[t[:, 0]], p[t[:, 2]] - p[t[:, 0]]
            l1_c = np.linalg.norm(e1, axis=1)
            ok_c = (l1_c > 1e-7) & (~sess.torn_faces)
            u_c = np.zeros_like(e1)
            u_c[ok_c] = e1[ok_c] / l1_c[ok_c, None]
            x2_c = np.einsum("ij,ij->i", e2, u_c)
            y2_c = np.linalg.norm(e2 - x2_c[:, None] * u_c, axis=1)
            a_r = sess._tri_dm_inv[:, 0].astype(np.float64)
            b_r = sess._tri_dm_inv[:, 1].astype(np.float64)
            d_r = sess._tri_dm_inv[:, 3].astype(np.float64)
            ok_r = ok_c & (a_r > 1e-7) & (d_r > 1e-7) & (y2_c > 1e-7)
            if np.any(ok_r):
                l1_r = np.where(ok_r, 1.0 / np.maximum(a_r, 1e-7), 1.0)
                y2_r = np.where(ok_r, 1.0 / np.maximum(d_r, 1e-7), 1.0)
                x2_r = np.where(ok_r, -b_r * l1_r * y2_r, 0.0)
                t_strain = np.maximum(
                    np.abs(l1_c - l1_r) / np.maximum(l1_r, 1e-6),
                    np.maximum(np.abs(y2_c - y2_r) / np.maximum(y2_r, 1e-6),
                               np.abs(x2_c - x2_r) / np.maximum(np.maximum(l1_r, y2_r), 1e-6)),
                )
                ty = ok_r & (t_strain > sess.yield_strain)
                if np.any(ty):
                    l1_n = np.maximum(1e-5, l1_r[ty] + rate * (l1_c[ty] - l1_r[ty]))
                    x2_n = x2_r[ty] + rate * (x2_c[ty] - x2_r[ty])
                    y2_n = np.maximum(1e-5, y2_r[ty] + rate * (y2_c[ty] - y2_r[ty]))
                    sess._tri_area[ty] = (0.5 * l1_n * y2_n).astype(np.float32)
                    sess._tri_dm_inv[ty, 0] = (1.0 / l1_n).astype(np.float32)
                    sess._tri_dm_inv[ty, 1] = (-x2_n / (l1_n * y2_n)).astype(np.float32)
                    sess._tri_dm_inv[ty, 2] = 0.0
                    sess._tri_dm_inv[ty, 3] = (1.0 / y2_n).astype(np.float32)
                    rest_dirty = True
        if sess._native_hinges is not None and len(sess._native_hinges):
            cur_ang, ok_h = _hinge_angles_np(sess.pos, sess._native_hinges)
            ang_d = ((cur_ang - sess._native_hinge_rest + np.pi) % (2.0 * np.pi)) - np.pi
            nh_dead = getattr(sess, "_native_hinge_dead", np.zeros(len(sess._native_hinges), dtype=bool))
            hy = ok_h & (~nh_dead) & (np.abs(ang_d) > sess.yield_strain)
            if np.any(hy):
                sess._native_hinge_rest[hy] = (((sess._native_hinge_rest[hy] + rate * ang_d[hy] + np.pi) % (2.0 * np.pi)) - np.pi).astype(np.float32)
                rest_dirty = True

    ratios = cur_l / np.maximum(sess.rest_lens, 1e-6)
    max_stretch = float(ratios[live_e].max()) if np.any(live_e) else 1.0
    if sess.enable_tearing and len(sess.tris):
        over_e = np.flatnonzero(live_e & (initial_over | (ratios > sess.tear_stretch_ratio)))
        if len(over_e):
            for ei in over_e:
                for ti in sess._edge_tris[int(ei)]:
                    if not sess.torn_faces[ti]:
                        sess.torn_faces[ti] = True
                        new_tears += 1
            if new_tears > 0:
                refresh_tear_masks(sess)
                rest_dirty = True

    if rest_dirty and sess.native is not None:
        sess.native.update_rest_state(
            tri_dm_inv=sess._tri_dm_inv, tri_area=sess._tri_area,
            hinge_rest=sess._native_hinge_rest, hinge_weight=sess._native_hinge_weight,
            edge_rest_len=sess.rest_lens, torn_faces=sess.torn_faces.astype(np.uint8),
        )
        sess._last_synced_torn = sess.torn_faces.copy()
    return new_tears, max_stretch


def scale_rest_state(sess, scale_factor):
    """Apply isotropic elastic rest-shape scaling to NumPy & native GPU/CPU buffers."""
    if sess.tet_cage is not None:
        return
    s = max(0.5, min(1.5, float(scale_factor)))
    if len(sess._base_rest_lens): sess.rest_lens = sess._base_rest_lens * s
    if len(sess._base_bend_rest_dist): sess.bend_rest_dist = sess._base_bend_rest_dist * s
    if sess._base_tri_dm_inv is not None and len(sess._base_tri_dm_inv):
        sess._tri_dm_inv = (sess._base_tri_dm_inv / s).astype(np.float32)
        sess._tri_area = (sess._base_tri_area * (s * s)).astype(np.float32)
    if sess.native is not None:
        sess.native.update_rest_state(tri_dm_inv=sess._tri_dm_inv, tri_area=sess._tri_area, edge_rest_len=sess.rest_lens)


def write_torn_face_attr(obj, torn_face_mask):
    """Map triangulated torn face booleans onto polygon ``angelo_torn`` FACE attribute."""
    mesh = obj.data
    n_polys = len(mesh.polygons)
    if n_polys == 0:
        return 0
    poly_torn = [False] * n_polys
    tri_cursor = 0
    for pi, p in enumerate(mesh.polygons):
        n_t = max(1, len(p.vertices) - 2)
        if any(bool(torn_face_mask[tri_cursor + k]) for k in range(n_t) if (tri_cursor + k) < len(torn_face_mask)):
            poly_torn[pi] = True
        tri_cursor += n_t

    attr = mesh.attributes.get(ATTR_TORN_FACE)
    if attr is not None and (attr.domain != "FACE" or attr.data_type != "BOOLEAN"):
        mesh.attributes.remove(attr)
        attr = None
    if attr is None:
        attr = mesh.attributes.new(name=ATTR_TORN_FACE, type="BOOLEAN", domain="FACE")
    attr.data.foreach_set("value", poly_torn)
    mesh.update()
    return sum(1 for v in poly_torn if v)


def attach_tear_geonodes_modifier(obj, *, track_id=None, remove_old_ng=True):
    """Attach non-destructive ``GeometryNodeDeleteGeometry`` tear mask reading ``angelo_torn``."""
    import bpy

    ng = bpy.data.node_groups.new(f"{TEAR_NG_NAME}_{obj.name[:24]}", "GeometryNodeTree")
    if track_id is not None:
        track_id(ng)
    ng.interface.new_socket(name="Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    ng.interface.new_socket(name="Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    nodes, links = ng.nodes, ng.links
    gin, gout = nodes.new("NodeGroupInput"), nodes.new("NodeGroupOutput")
    n_attr = nodes.new("GeometryNodeInputNamedAttribute")
    n_attr.data_type = "BOOLEAN"
    n_attr.inputs["Name"].default_value = ATTR_TORN_FACE
    n_del = nodes.new("GeometryNodeDeleteGeometry")
    n_del.domain = "FACE"
    links.new(gin.outputs[0], n_del.inputs["Geometry"])
    links.new(n_attr.outputs["Attribute"], n_del.inputs["Selection"])
    links.new(n_del.outputs["Geometry"], gout.inputs[0])

    old = obj.modifiers.get(TEAR_MOD_NAME)
    if old is not None:
        old_ng = getattr(old, "node_group", None)
        obj.modifiers.remove(old)
        if remove_old_ng and old_ng is not None and old_ng.name.startswith(TEAR_NG_NAME) and old_ng.users == 0:
            bpy.data.node_groups.remove(old_ng)
    mod = obj.modifiers.new(TEAR_MOD_NAME, "NODES")
    mod.node_group = ng
    return mod, ng


def _default_pc2_doc_scope():
    """Return a deterministic per-document folder name so default PC2 caches never collide across .blend files."""
    try:
        import bpy
        bfp = str(getattr(bpy.data, "filepath", "") or "").strip()
        if bfp:
            return "doc_" + hashlib.sha256(str(Path(bfp).resolve()).encode("utf-8")).hexdigest()[:12]
        if not _PC2_DOC_EPOCH[1] and hasattr(getattr(bpy, "app", None), "handlers"):
            lp = getattr(bpy.app.handlers, "load_post", None)
            if lp is not None:
                def _bump(*_a): _PC2_DOC_EPOCH[0] += 1
                try: _bump = bpy.app.handlers.persistent(_bump)
                except Exception: pass
                lp.append(_bump); _PC2_DOC_EPOCH[1] = True
        ptr = bpy.data.as_pointer() if hasattr(bpy.data, "as_pointer") else id(bpy.data)
        return "unsaved_" + hashlib.sha256(f"{_PC2_SESSION_TAG}:{os.getpid()}:{_PC2_DOC_EPOCH[0]}:{ptr}".encode("utf-8")).hexdigest()[:12]
    except Exception:
        return "host_" + hashlib.sha256(f"{_PC2_SESSION_TAG}:{os.getpid()}".encode("utf-8")).hexdigest()[:8]


def safe_pc2_filepath(cache_dir, obj_name):
    """Sanitize object name and confine ``.pc2`` destination strictly within ``cache_dir`` (per-document if default)."""
    if cache_dir:
        base_dir = Path(cache_dir)
    else:
        doc_scope = _default_pc2_doc_scope()
        try:
            from . import private_roots
            base_dir = private_roots.scratch_root() / "angelo-sim-cache" / doc_scope
        except (ImportError, OSError, ValueError):
            base_dir = Path(tempfile.gettempdir()) / "angelo-sim-cache" / doc_scope
    out_dir, raw_nm = base_dir.resolve(), str(obj_name or "")
    safe_stem = re.sub(r"[^A-Za-z0-9_.-]+", "_", raw_nm).strip("._")[:24] or "sim"
    name_tag = hashlib.sha256(raw_nm.encode("utf-8")).hexdigest()[:8]
    pc2_file = out_dir / f"{safe_stem}_{name_tag}.pc2"
    if pc2_file.is_symlink():
        raise ValueError("Refusing a linked PC2 cache destination")
    if not pc2_file.is_relative_to(out_dir):
        raise ValueError(f"Unsafe point-cache destination for {obj_name!r}")
    return pc2_file


def ensure_rest_shape_key(obj):
    if obj.data.shape_keys is None: obj.shape_key_add(name="Basis", from_mix=False)
    if DEFORMABLE_REST_SK not in obj.data.shape_keys.key_blocks:
        sk = obj.shape_key_add(name=DEFORMABLE_REST_SK, from_mix=False)
        for i, v in enumerate(obj.data.vertices): sk.data[i].co = v.co.copy()


def bake_sim_frames_to_object(obj, scene, baked_frames_local, *, bake_mode="APPLY_FRAME", cache_dir=None, track_id=None, start_frame=None):
    """Write simulated local frames to mesh vertices, animated Shape Keys, or confined ``.pc2`` cache."""
    bake_u = str(bake_mode or "APPLY_FRAME").upper()
    if bake_u not in ("APPLY_FRAME", "SHAPE_KEYS", "POINT_CACHE_PC2"):
        raise ValueError(f"Unsupported bake_mode {bake_mode!r} for direct mesh baking")
    cache_path, shape_keys_written = "", 0
    eff_start_f = int(start_frame) if start_frame is not None else (int(scene.frame_start) if scene is not None else 1)
    if bake_u == "SHAPE_KEYS":
        ensure_rest_shape_key(obj); sks = obj.data.shape_keys
        for old_kb in [k for k in sks.key_blocks if re.match(r"^AngeloSim_F-?\d+$", k.name)]: obj.shape_key_remove(old_kb)
        for fi, coords in enumerate(baked_frames_local):
            f = eff_start_f + fi
            sk = obj.shape_key_add(name=f"AngeloSim_F{f:04d}", from_mix=False)
            sk.data.foreach_set("co", coords.ravel())
            for kf, val in ((f - 1, 0.0), (f, 1.0), (f + 1, 0.0)):
                sk.value = val; sk.keyframe_insert(data_path="value", frame=kf)
            shape_keys_written += 1
        if shape_keys_written > 0: sks.key_blocks[-1].value = 1.0
        if track_id is not None and obj.data.shape_keys is not None:
            track_id(obj.data.shape_keys)
            ad = obj.data.shape_keys.animation_data
            if ad is not None and ad.action is not None: track_id(ad.action)
    elif bake_u == "POINT_CACHE_PC2":
        from . import owned_paths
        from .v300_path_guard import current_server_scope, require_write_path
        from .deformable_pc2 import bake_pc2, owned_modifier
        owned_modifier(obj, strict=True)
        if current_server_scope() is not None:
            cache_dir = require_write_path(cache_dir, default_name="angelo-sim-cache")
            pc2_file = require_write_path(safe_pc2_filepath(cache_dir, obj.name))
        elif cache_dir:
            pc2_file = require_write_path(safe_pc2_filepath(cache_dir, obj.name))
        else:
            pc2_file = safe_pc2_filepath(None, obj.name)
            try: owned_paths.require_writable(pc2_file)
            except PermissionError as err:
                from .refusal_codes import RefusalError
                raise RefusalError(str(err), code="READ_ONLY") from err
        bake_pc2(obj, pc2_file, np.stack(baked_frames_local, axis=0), eff_start_f, write_pc2_point_cache)
        cache_path = str(pc2_file)
    else:
        ensure_rest_shape_key(obj)
        flat = baked_frames_local[-1].ravel()
        mesh_buffers.write_positions(obj.data, flat)
        if obj.data.shape_keys is not None and len(obj.data.shape_keys.key_blocks) > 0:
            obj.data.shape_keys.key_blocks[0].data.foreach_set("co", flat)
        if track_id is not None and obj.data.shape_keys is not None: track_id(obj.data.shape_keys)
        obj.data.update()
    return bake_u, cache_path, shape_keys_written


def extract_mesh_topology(obj, pin_group="", stiff_group="", dens_group="", bend_group="", *, loose_edge_filter="TAGGED_FIRST"):
    """Extract world-space verts, triangles, edges, merged stitches, and vertex-group maps from a Blender mesh."""
    import bmesh

    mw, mesh = obj.matrix_world, obj.data
    mw_np = np.asarray(mw, dtype=np.float64)
    flip_winding = bool(np.linalg.det(mw_np[:3, :3]) < 0.0)
    verts = np.empty(len(mesh.vertices) * 3, dtype=np.float64)
    mesh.vertices.foreach_get("co", verts)
    verts = verts.reshape(-1, 3) @ mw_np[:3, :3].T + mw_np[:3, 3]

    tris, face_edges = [], set()
    if hasattr(mesh, "calc_loop_triangles"):
        mesh.calc_loop_triangles()
        for lt in mesh.loop_triangles:
            a, b, c = int(lt.vertices[0]), int(lt.vertices[1]), int(lt.vertices[2])
            tris.append((a, c, b) if flip_winding else (a, b, c))
        for poly in mesh.polygons:
            for a, b in poly.edge_keys: face_edges.add((a, b) if a < b else (b, a))
    else:
        bm = bmesh.new(); bm.from_mesh(mesh)
        bm.verts.ensure_lookup_table(); bm.edges.ensure_lookup_table(); bm.faces.ensure_lookup_table()
        for f in bm.faces:
            vs = [v.index for v in f.verts]
            for k in range(1, len(vs) - 1):
                tris.append((vs[0], vs[k + 1], vs[k]) if flip_winding else (vs[0], vs[k], vs[k + 1]))
            for e in f.edges:
                a, b = e.verts[0].index, e.verts[1].index; face_edges.add((min(a, b), max(a, b)))
        bm.free()
    nv = len(verts)
    from .garment_sewing_helpers import extract_mesh_sewing_stitches
    loose_edges = extract_mesh_sewing_stitches(mesh, loose_edge_filter=loose_edge_filter)[0]

    def _vg_weights(gname, default_val):
        arr = np.full(nv, float(default_val), dtype=np.float64)
        vg = obj.vertex_groups.get(gname) if gname else None
        if vg is None: return arr
        gi = vg.index
        for v in mesh.vertices:
            for g in v.groups:
                if g.group == gi: arr[v.index] = float(g.weight); break
        return arr
    pin_ids = [int(i) for i in np.where(_vg_weights(pin_group, 0.0) >= 0.5)[0]]
    stiff_m = 0.25 + 1.75 * _vg_weights(stiff_group, 0.5) if stiff_group else None
    dens_m = 0.25 + 1.75 * _vg_weights(dens_group, 0.5) if dens_group else None
    bend_m = 0.25 + 1.75 * _vg_weights(bend_group, 0.5) if bend_group else None
    return verts, tris, sorted(face_edges), loose_edges, pin_ids, stiff_m, dens_m, bend_m


def extract_combined_colliders(colliders):
    """Concatenate world-space triangle meshes from all collider objects into float32/int32 arrays."""
    all_v, all_t, v_off = [], [], 0
    for c in colliders:
        if c is None or c.type != "MESH" or len(c.data.polygons) == 0: continue
        mw = np.asarray(c.matrix_world, dtype=np.float64)
        raw = np.empty(len(c.data.vertices) * 3, dtype=np.float32); mesh_buffers.read_positions(c.data, raw)
        pts = raw.reshape(-1, 3) @ mw[:3, :3].T + mw[:3, 3]; all_v.append(pts.astype(np.float32))
        for p in c.data.polygons:
            vs = p.vertices
            for k in range(1, len(vs) - 1): all_t.append((v_off + vs[0], v_off + vs[k], v_off + vs[k + 1]))
        v_off += len(pts)
    if not all_v or not all_t: return None, None
    return np.concatenate(all_v, axis=0), np.asarray(all_t, dtype=np.int32)


def make_multi_collider_query(colliders):
    """Build combined NumPy BVH nearest-surface query across one or more collider objects."""
    from mathutils.bvhtree import BVHTree
    from .cloth_refit_sim import make_bvh_body_query

    queries = []
    for obj in colliders:
        if obj is None or obj.type != "MESH" or len(obj.data.polygons) == 0: continue
        mw = obj.matrix_world; verts = [mw @ v.co for v in obj.data.vertices]
        tris = [(p.vertices[0], p.vertices[k], p.vertices[k + 1]) for p in obj.data.polygons for k in range(1, len(p.vertices) - 1)]
        if tris:
            cx, cy = sum(v.x for v in verts) / len(verts), sum(v.y for v in verts) / len(verts)
            queries.append(make_bvh_body_query(BVHTree.FromPolygons(verts, tris, all_triangles=True), (cx, cy)))
    if not queries: return None
    if len(queries) == 1: return queries[0]

    def _query(pts):
        best_p, best_n, best_d = queries[0](pts)
        for q in queries[1:]:
            p, n, d = q(pts); closer = d < best_d
            best_p[closer], best_n[closer], best_d[closer] = p[closer], n[closer], d[closer]
        return best_p, best_n, best_d
    return _query


def concat_coupled_cloth(targets, pin_group, stiff_group, dens_group, bend_group, pin_target, *, loose_edge_filter="TAGGED_FIRST"):
    """Concatenate primary + coupled cloth meshes into one combined topology with per-object slices."""
    all_v, all_t, all_e, all_l, all_pins = [], [], [], [], []
    all_stiff, all_dens, all_bend, slices = [], [], [], []
    any_stiff, any_dens, any_bend = bool(stiff_group), bool(dens_group), bool(bend_group)
    v_off, t_off = 0, 0
    for o in targets:
        v, t, e, le, p_ids, sm, dm, bm = extract_mesh_topology(o, pin_group=pin_group, stiff_group=stiff_group, dens_group=dens_group, bend_group=bend_group, loose_edge_filter=loose_edge_filter)
        nv, nt = len(v), len(t); all_v.append(v)
        all_t.extend((a + v_off, b + v_off, c + v_off) for a, b, c in t)
        all_e.extend((a + v_off, b + v_off) for a, b in e); all_l.extend((a + v_off, b + v_off) for a, b in le)
        all_pins.extend(idx + v_off for idx in p_ids)
        all_stiff.append(sm if sm is not None else np.ones(nv, dtype=np.float64))
        all_dens.append(dm if dm is not None else np.ones(nv, dtype=np.float64))
        all_bend.append(bm if bm is not None else np.ones(nv, dtype=np.float64))
        slices.append((o, v_off, v_off + nv, t_off, t_off + nt)); v_off, t_off = v_off + nv, t_off + nt
    verts = np.concatenate(all_v, axis=0); pin_targets = verts.copy()
    if pin_target is not None and pin_target.type == "MESH" and len(pin_target.data.vertices) > 0:
        pt_mw = pin_target.matrix_world
        pt_pts = np.array([tuple(pt_mw @ v.co) for v in pin_target.data.vertices], dtype=np.float64)
        for idx in all_pins: pin_targets[idx] = pt_pts[int(np.argmin(np.linalg.norm(pt_pts - verts[idx], axis=1)))]
    return (verts, all_t, all_e, all_l, all_pins, pin_targets, np.concatenate(all_stiff) if any_stiff else None,
            np.concatenate(all_dens) if any_dens else None, np.concatenate(all_bend) if any_bend else None, slices)
