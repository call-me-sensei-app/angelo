# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Deep stylized-hair audits: map-audit hard gates, multi-crossing identity, root width, underside & viewport links.

Pure NumPy for geometry/map metrics; Blender helpers lazy-import ``bpy``.
"""

import numpy as np


def evaluate_map_audit_gates(audit, *, max_slab_merges=0, min_boundary_recall=0.55, max_asymmetry_gap=0.25,
                             max_sliced_locks=0, max_pinched_roots=0, max_hollow_undersides=0):
    """Evaluate hard gates for map fidelity, ID-matte slicing, all-layer root widths, and hollow undersides."""
    failures = []
    checked = 0
    frag = audit.get("id_matte_fragments")
    if isinstance(frag, dict):
        checked += 1
        sliced = int(frag.get("sliced_lock_count", 0) or 0)
        if sliced > int(max_sliced_locks):
            names = [s.get("lock") for s in (frag.get("sliced_locks") or [])[:5]]
            failures.append(f"sliced_lock_count={sliced} > {max_sliced_locks} ({', '.join(map(str, names))})")
    struct = audit.get("map_structure_fidelity")
    if isinstance(struct, dict) and struct.get("checked_views"):
        checked += 3
        slabs = int(struct.get("total_slab_merges", 0) or 0)
        if slabs > int(max_slab_merges):
            locks = [s.get("built_lock") for s in (struct.get("slab_merges") or [])[:5]]
            failures.append(f"slab_merges={slabs} > {max_slab_merges} ({', '.join(map(str, locks))})")
        recall = float(struct.get("mean_boundary_recall", 1.0))
        if recall < float(min_boundary_recall):
            failures.append(f"mean_boundary_recall={recall:.3f} < {min_boundary_recall:.3f}")
        asym = float(struct.get("worst_asymmetry_gap", 0.0))
        if asym > float(max_asymmetry_gap):
            failures.append(f"worst_asymmetry_gap={asym:.3f} > {max_asymmetry_gap:.3f}")
    roots = audit.get("all_layer_root_widths")
    if isinstance(roots, dict) and int(roots.get("checked_locks", 0) or 0) > 0:
        checked += 1
        pinched = int(roots.get("pinched_count", 0) or 0)
        if pinched > int(max_pinched_roots):
            names = [p.get("lock") for p in (roots.get("pinched_locks") or [])[:5]]
            failures.append(f"pinched_roots={pinched} > {max_pinched_roots} ({', '.join(map(str, names))})")
    under = audit.get("hidden_undersides")
    if isinstance(under, dict) and int(under.get("checked_locks", 0) or 0) > 0:
        checked += 1
        hollow = int(under.get("hollow_underside_count", 0) or 0)
        if hollow > int(max_hollow_undersides):
            names = [f.get("lock") for f in (under.get("findings") or [])[:5]]
            failures.append(f"hollow_undersides={hollow} > {max_hollow_undersides} ({', '.join(map(str, names))})")
    return {"passed": len(failures) == 0, "failures": failures, "checked_gates": checked}


def audit_true_root_widths_all_layers(lock_meshes, *, min_root_width_mm=3.0):
    """Measure true 3D root chord width across ALL built hair layers (not just crown) & flag pinched roots."""
    per_lock = []
    pinched = []
    for entry in lock_meshes:
        name = str(entry["name"])
        layer = str(entry.get("layer", ""))
        verts = np.asarray(entry["verts"], dtype=np.float64).reshape(-1, 3)
        if len(verts) < 3:
            continue
        root_idx = entry.get("root_indices")
        if root_idx is not None and len(root_idx) >= 2:
            rpts = verts[np.asarray(root_idx, dtype=np.int32)]
        else:
            # Top 10% highest-Z vertices approximate the root ring when explicit ring indices are unavailable.
            z_cut = float(np.percentile(verts[:, 2], 90.0))
            rpts = verts[verts[:, 2] >= z_cut - 1e-6]
        if len(rpts) < 2:
            continue
        max_d2 = 0.0
        for c0 in range(0, len(rpts), 128):
            diff = rpts[c0:c0 + 128, None, :] - rpts[None, :, :]
            d2 = float(np.max(np.einsum("ijk,ijk->ij", diff, diff)))
            if d2 > max_d2:
                max_d2 = d2
        root_w_mm = round((max_d2 ** 0.5) * 1000.0, 3)
        rec = {
            "lock": name,
            "layer": layer,
            "object_uid": entry.get("object_uid"),
            "root_width_mm": root_w_mm,
            "pinched": root_w_mm < float(min_root_width_mm),
            "observation": "inferred" if entry.get("inferred") else "observed",
        }
        per_lock.append(rec)
        if rec["pinched"]:
            pinched.append(rec)
    return {
        "checked_locks": len(per_lock),
        "pinched_count": len(pinched),
        "min_root_width_mm": min((r["root_width_mm"] for r in per_lock), default=0.0),
        "pinched_locks": pinched,
        "per_lock": per_lock,
    }


def audit_hidden_underside_shells(lock_meshes, *, min_upward_normal_frac=0.15):
    """Inspect downward-facing underside triangles of hair locks for single-sided hollow gaps / inward backfaces."""
    findings = []
    for entry in lock_meshes:
        verts = np.asarray(entry["verts"], dtype=np.float64).reshape(-1, 3)
        tris = np.asarray(entry.get("tris", ()), dtype=np.int32).reshape(-1, 3)
        if len(verts) < 3 or len(tris) == 0:
            continue
        v0, v1, v2 = verts[tris[:, 0]], verts[tris[:, 1]], verts[tris[:, 2]]
        n = np.cross(v1 - v0, v2 - v0)
        nlen = np.linalg.norm(n, axis=1)
        valid = nlen > 1e-10
        if not np.any(valid):
            continue
        nz = n[valid, 2] / nlen[valid]
        # Vectorized boundary-edge count (edges appearing once across all triangles).
        e_raw = np.vstack([tris[:, [0, 1]], tris[:, [1, 2]], tris[:, [2, 0]]])
        e_sorted = np.sort(e_raw, axis=1)
        _uniq, counts = np.unique(e_sorted, axis=0, return_counts=True)
        open_edges = int(np.count_nonzero(counts == 1))
        down_frac = float(np.mean(nz < -0.25))
        up_frac = float(np.mean(nz > 0.25))
        hollow_underside = open_edges > 0 and down_frac < float(min_upward_normal_frac) and up_frac > 0.35
        if hollow_underside:
            findings.append({
                "lock": str(entry["name"]),
                "layer": str(entry.get("layer", "")),
                "object_uid": entry.get("object_uid"),
                "open_boundary_edges": int(open_edges),
                "downward_face_frac": round(down_frac, 3),
                "issue": "OPEN_HOLLOW_UNDERSIDE",
            })
    return {
        "ok": len(findings) == 0,
        "checked_locks": len(lock_meshes),
        "hollow_underside_count": len(findings),
        "findings": findings,
    }


def annotate_observed_and_viewport_links(audit, built_by_layer, *, inferred_views=("top",), inferred_locks=()):
    """Link every hair audit finding to its viewport Blender object/session_uid and tag observed vs inferred data."""
    obj_index = {}
    for layer, objs in (built_by_layer or {}).items():
        for o in objs:
            obj_index[o.name] = {
                "object_name": o.name,
                "session_uid": int(getattr(o, "session_uid", 0)),
                "layer": str(layer),
                "observation": "inferred" if o.name in inferred_locks else "observed",
            }
    inferred_v = set(inferred_views or ())
    struct = audit.get("map_structure_fidelity")
    if isinstance(struct, dict):
        for slab in struct.get("slab_merges") or ():
            link = obj_index.get(slab.get("built_lock"))
            if link:
                slab["viewport_link"] = link
            slab["observation"] = "inferred" if slab.get("view") in inferred_v else "observed"
        for vk, vinfo in (struct.get("per_view") or {}).items():
            vinfo["observation"] = "inferred" if vk in inferred_v else "observed"
    frag = audit.get("id_matte_fragments")
    if isinstance(frag, dict):
        for bucket in ("sliced_locks", "expected_crossings"):
            for item in frag.get(bucket) or ():
                link = obj_index.get(item.get("lock"))
                if link:
                    item["viewport_link"] = link
                item["observation"] = "inferred" if item.get("view") in inferred_v else "observed"
    audit["viewport_part_links"] = obj_index
    audit["inferred_views"] = sorted(inferred_v)
    return audit


def audit_built_hair_geometry(result, spec):
    """Run all-layer true root width, hidden underside checks, and viewport/inferred annotation on a Blender hair build."""
    built_by_layer = result.get("built_by_layer") or {}
    inferred_locks = {
        str(lk.get("id"))
        for lay in (spec or {}).get("layers", ())
        for lk in lay.get("locks", ())
        if lk.get("inferred") or lk.get("view") == "top"
    }
    lock_meshes = []
    for layer, objs in built_by_layer.items():
        for o in objs:
            if getattr(o, "type", None) != "MESH" or o.data is None:
                continue
            me = o.data
            me.calc_loop_triangles()
            nt = len(me.loop_triangles)
            if not len(me.vertices) or not nt:
                continue
            co = np.empty(len(me.vertices) * 3, dtype=np.float32)
            me.vertices.foreach_get("co", co)
            mw = np.asarray(o.matrix_world, dtype=np.float64)
            verts = co.reshape(-1, 3) @ mw[:3, :3].T + mw[:3, 3]
            t_buf = np.empty(nt * 3, dtype=np.int32)
            me.loop_triangles.foreach_get("vertices", t_buf)
            tris = t_buf.reshape(nt, 3)
            raw_root = o.get("angelo_sheet_root_verts") if hasattr(o, "get") else None
            root_idx = [int(i) for i in raw_root if 0 <= int(i) < len(verts)] if raw_root is not None else None
            lock_meshes.append({
                "name": o.name,
                "layer": str(layer),
                "object_uid": int(getattr(o, "session_uid", 0)),
                "verts": verts,
                "tris": tris,
                "root_indices": root_idx,
                "inferred": o.name in inferred_locks,
            })
    return {
        "all_layer_root_widths": audit_true_root_widths_all_layers(lock_meshes),
        "hidden_undersides": audit_hidden_underside_shells(lock_meshes),
        "inferred_locks": sorted(inferred_locks),
    }
