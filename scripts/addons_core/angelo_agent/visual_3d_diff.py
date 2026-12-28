# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Visual 3D Checkpoint Diffing across Vertices, Shaders & Animation Keyframes (v3.2.0).

Computes full-fidelity 3D checkpoint diffs:
- Per-vertex Euclidean displacement magnitudes + Blender viewport color heatmap overlay
- Shader / Principled BSDF & OpenPBR socket value and texture-link diffs
- Animation F-Curve / keyframe diffs (added, removed, retimed, and re-valued keys)
- Compact JSON export (``diff.json``) consumed by Angelo's web 3D review viewer & chat
"""

import time

import numpy as np

from .visual_3d_diff_match import match_materials, match_objects, normalize_version_name, strip_blender_suffix  # noqa: F401

try:
    import bpy
except ImportError:
    bpy = None


def _iter_action_fcurves(action, slot=None):
    """Yield F-Curves from a Blender 5.3 layered Action channelbag or legacy ``action.fcurves``."""
    if action is None:
        return
    layers = getattr(action, "layers", None)
    if layers is not None:
        for layer in layers:
            for strip in getattr(layer, "strips", ()):
                for bag in getattr(strip, "channelbags", ()):
                    if slot is not None and getattr(bag, "slot", None) not in (None, slot):
                        continue
                    for fc in getattr(bag, "fcurves", ()):
                        yield fc
        return
    for fc in getattr(action, "fcurves", ()):
        yield fc


def _snapshot_material(mat):
    """Extract Principled BSDF input scalars/colors and upstream linked node/image labels."""
    info = {"name": mat.name, "sockets": {}, "links": {}}
    if not getattr(mat, "use_nodes", False) or getattr(mat, "node_tree", None) is None:
        return info
    nt = mat.node_tree
    bsdf = next((n for n in nt.nodes if getattr(n, "type", "") == "BSDF_PRINCIPLED"), None)
    if bsdf is None:
        return info
    for sock in bsdf.inputs:
        if sock.is_linked and sock.links:
            src = sock.links[0].from_node
            img = getattr(src, "image", None)
            info["links"][sock.name] = f"{src.bl_idname}:{img.name if img else src.name}"
        elif hasattr(sock, "default_value"):
            val = sock.default_value
            if isinstance(val, (int, float, bool)):
                info["sockets"][sock.name] = round(float(val), 5)
            elif hasattr(val, "__len__"):
                try:
                    info["sockets"][sock.name] = [round(float(x), 5) for x in val]
                except (TypeError, ValueError):
                    pass
    return info


def _snapshot_fcurves(obj):
    """Extract ``{(data_path, array_index): [(frame, value), ...]}`` from an object's active action."""
    ad = getattr(obj, "animation_data", None)
    act = getattr(ad, "action", None) if ad is not None else None
    if act is None:
        return {}
    slot = getattr(ad, "action_slot", None)
    out = {}
    for fc in _iter_action_fcurves(act, slot=slot):
        key = f"{fc.data_path}[{int(fc.array_index)}]"
        pts = [(round(float(kp.co[0]), 3), round(float(kp.co[1]), 5)) for kp in fc.keyframe_points]
        pts.sort(key=lambda t: t[0])
        out[key] = pts
    return out


def _resolve_snapshot_objects(scene, *, objects=None, collection=None, name_prefix=None, version_label=None):
    if objects is not None:
        pool = list(objects)
    elif collection is not None:
        col = collection
        if isinstance(col, str):
            col = bpy.data.collections.get(col) if bpy is not None else None
        pool = list(getattr(col, "all_objects", getattr(col, "objects", ())) or ()) if col is not None else []
    else:
        pool = list(getattr(scene, "objects", ()) or ())
    out = []
    for obj in pool:
        if obj.name.startswith("__Angelo_"):
            continue
        if name_prefix and not obj.name.startswith(str(name_prefix)):
            continue
        if version_label is not None:
            vl = obj.get("angelo_version_label") if hasattr(obj, "get") else None
            if vl != version_label:
                continue
        out.append(obj)
    return out


def capture_visual_snapshot(scene, *, objects=None, collection=None, name_prefix=None, version_label=None):
    """Capture vertices, transforms, shader parameters, version tags, and keyframes for visual 3D diffing."""
    from . import mesh_buffers
    out_objects = {}
    materials = {}
    for obj in _resolve_snapshot_objects(
        scene, objects=objects, collection=collection, name_prefix=name_prefix, version_label=version_label,
    ):
        entry = {
            "name": obj.name,
            "type": obj.type,
            "location": [round(float(x), 5) for x in obj.location],
            "rotation_euler": [round(float(x), 5) for x in obj.rotation_euler],
            "scale": [round(float(x), 5) for x in obj.scale],
            "materials": [],
            "keyframes": _snapshot_fcurves(obj),
        }
        if hasattr(obj, "get"):
            src_id = obj.get("angelo_source_id")
            if isinstance(src_id, str) and src_id.strip():
                entry["angelo_source_id"] = src_id.strip()
            ver_lbl = obj.get("angelo_version_label")
            if isinstance(ver_lbl, str) and ver_lbl.strip():
                entry["angelo_version_label"] = ver_lbl.strip()
        if obj.type == "MESH" and obj.data is not None:
            nv = len(obj.data.vertices)
            co = np.empty(nv * 3, dtype=np.float32)
            mesh_buffers.read_positions(obj.data, co)
            pts = co.reshape(-1, 3)
            mw = getattr(obj, "matrix_world", None)
            if mw is not None and nv > 0:
                m = np.array(mw, dtype=np.float32)
                pts = (pts @ m[:3, :3].T + m[:3, 3]).astype(np.float32, copy=False)
            else:
                pts = pts.copy()
            entry["verts_co"] = pts
            entry["poly_count"] = len(obj.data.polygons)
            for mat in getattr(obj.data, "materials", ()) or ():
                if mat is not None:
                    entry["materials"].append(mat.name)
                    if mat.name not in materials:
                        materials[mat.name] = _snapshot_material(mat)
        out_objects[obj.name] = entry
    return {"ts": time.time(), "frame": int(scene.frame_current), "objects": out_objects, "materials": materials}


def _diff_materials(mats_a, mats_b, tol=1e-4):
    """Compute added, removed, and socket/texture-modified shader diffs (matching ``.001`` copies cleanly)."""
    pairs, rem_a, rem_b = match_materials(mats_a, mats_b)
    modified = []
    for name_a, name_b in pairs:
        a, b = mats_a[name_a], mats_b[name_b]
        sock_diffs = {}
        sa, sb = a.get("sockets") or {}, b.get("sockets") or {}
        for sk in sorted(set(sa) | set(sb)):
            va, vb = sa.get(sk), sb.get(sk)
            if isinstance(va, list) and isinstance(vb, list) and len(va) == len(vb):
                if any(abs(float(x) - float(y)) > tol for x, y in zip(va, vb)):
                    sock_diffs[sk] = {"before": va, "after": vb}
            elif isinstance(va, (int, float)) and isinstance(vb, (int, float)):
                if abs(float(va) - float(vb)) > tol:
                    sock_diffs[sk] = {"before": va, "after": vb}
            elif va != vb:
                sock_diffs[sk] = {"before": va, "after": vb}
        link_diffs = {}
        la, lb = a.get("links") or {}, b.get("links") or {}
        for sk in sorted(set(la) | set(lb)):
            if la.get(sk) != lb.get(sk):
                link_diffs[sk] = {"before": la.get(sk), "after": lb.get(sk)}
        if sock_diffs or link_diffs:
            row = {"material": name_b, "sockets": sock_diffs, "links": link_diffs}
            if name_a != name_b:
                row["reference_material"] = name_a
            modified.append(row)
    return {"added": rem_b, "removed": rem_a, "modified": modified}


def _diff_keyframes(kf_a, kf_b, tol=1e-4):
    """Compare two ``{channel: [(frame, value)]}`` animation maps."""
    ka, kb = set(kf_a or {}), set(kf_b or {})
    channels = []
    for ch in sorted(ka | kb):
        pa = {round(f, 3): v for f, v in (kf_a or {}).get(ch, ())}
        pb = {round(f, 3): v for f, v in (kf_b or {}).get(ch, ())}
        added_f = sorted(set(pb) - set(pa))
        removed_f = sorted(set(pa) - set(pb))
        changed_f = []
        for f in sorted(set(pa) & set(pb)):
            if abs(float(pa[f]) - float(pb[f])) > tol:
                changed_f.append({"frame": f, "before": pa[f], "after": pb[f], "delta": round(pb[f] - pa[f], 5)})
        if added_f or removed_f or changed_f:
            channels.append({
                "channel": ch,
                "added_frames": added_f,
                "removed_frames": removed_f,
                "changed_keys": changed_f,
            })
    return channels


def compute_visual_3d_diff(
    snap_a, snap_b, *, disp_tol=1e-4, shader_tol=1e-4, key_tol=1e-4, max_sample_verts=512, ignore_translation=False,
):
    """Compute a complete 3D diff across vertices, transforms, shaders, and animation keyframes.

    Matches objects first by ``angelo_source_id``, then exact name, then stripped version prefix /
    ``.001`` suffix, then shared non-anatomical prefix. Returns a JSON-serializable summary dict
    plus ``vertex_displacements`` (``{target_obj_name: ndarray}``) for viewport heatmap painting.
    """
    oa, ob = snap_a.get("objects") or {}, snap_b.get("objects") or {}
    pairs, unmatched_a, unmatched_b = match_objects(oa, ob)
    geometry_diffs = []
    keyframe_diffs = []
    vertex_displacements = {}

    for na, nb, match_by in pairs:
        a, b = oa[na], ob[nb]
        entry = {"object": nb, "type": b.get("type", "MESH")}
        base_fields = 2
        if na != nb:
            entry["reference_object"] = na
            entry["match_by"] = match_by
            base_fields = 4
        t_diff = {}
        for fld in (("rotation_euler", "scale") if ignore_translation else ("location", "rotation_euler", "scale")):
            va, vb = a.get(fld), b.get(fld)
            if va and vb and any(abs(float(va[i]) - float(vb[i])) > disp_tol for i in range(3)):
                t_diff[fld] = {"before": list(va), "after": list(vb)}
        if t_diff:
            entry["transform"] = t_diff

        ca, cb = a.get("verts_co"), b.get("verts_co")
        if ca is not None and cb is not None:
            pa = np.asarray(ca, dtype=np.float32).reshape(-1, 3)
            pb = np.asarray(cb, dtype=np.float32).reshape(-1, 3)
            if len(pa) != len(pb) or a.get("poly_count") != b.get("poly_count"):
                entry["topology_changed"] = {
                    "verts_before": len(pa), "verts_after": len(pb),
                    "polys_before": a.get("poly_count", 0), "polys_after": b.get("poly_count", 0),
                }
            elif len(pa) > 0:
                if ignore_translation and a.get("location") and b.get("location"):
                    shift = np.asarray(b["location"], dtype=np.float32) - np.asarray(a["location"], dtype=np.float32)
                    delta = (pb - shift) - pa
                else:
                    delta = pb - pa
                mags = np.linalg.norm(delta, axis=1)
                moved_mask = mags > disp_tol
                moved_cnt = int(moved_mask.sum())
                if moved_cnt > 0:
                    vertex_displacements[nb] = mags
                    moved_idx = np.flatnonzero(moved_mask)
                    stride = max(1, len(moved_idx) // max(1, int(max_sample_verts)))
                    samp_idx = moved_idx[::stride][:max_sample_verts]
                    entry["vertices"] = {
                        "total": len(pa),
                        "moved": moved_cnt,
                        "max_disp_m": round(float(mags.max()), 5),
                        "mean_disp_m": round(float(mags[moved_mask].mean()), 5),
                        "p95_disp_m": round(float(np.percentile(mags[moved_mask], 95)), 5),
                        "samples": [
                            {"index": int(i), "pos": [round(float(x), 4) for x in pb[i]], "disp_m": round(float(mags[i]), 5)}
                            for i in samp_idx
                        ],
                    }

        if len(entry) > base_fields:
            geometry_diffs.append(entry)

        ch_diffs = _diff_keyframes(a.get("keyframes"), b.get("keyframes"), tol=key_tol)
        if ch_diffs:
            kf_row = {"object": nb, "channels": ch_diffs}
            if na != nb:
                kf_row["reference_object"] = na
            keyframe_diffs.append(kf_row)

    shader_diffs = _diff_materials(snap_a.get("materials") or {}, snap_b.get("materials") or {}, tol=shader_tol)
    has_changes = bool(
        unmatched_b or unmatched_a or geometry_diffs or keyframe_diffs
        or shader_diffs["added"] or shader_diffs["removed"] or shader_diffs["modified"]
    )
    summary = {
        "has_changes": has_changes,
        "added_objects": unmatched_b,
        "removed_objects": unmatched_a,
        "matched_objects": [{"before": na, "after": nb, "match_by": mb} for na, nb, mb in pairs],
        "geometry": geometry_diffs,
        "shaders": shader_diffs,
        "keyframes": keyframe_diffs,
        "frame_before": snap_a.get("frame", 1),
        "frame_after": snap_b.get("frame", 1),
    }
    return summary, vertex_displacements


def diff_scene_versions(
    scene, *, ref_collection=None, target_collection=None, ref_prefix=None, target_prefix=None,
    ref_label=None, target_label=None, align_translation=False, **kwargs,
):
    """Compare two side-by-side model versions living in the same scene (by collection, prefix, or label)."""
    snap_a = capture_visual_snapshot(scene, collection=ref_collection, name_prefix=ref_prefix, version_label=ref_label)
    snap_b = capture_visual_snapshot(scene, collection=target_collection, name_prefix=target_prefix, version_label=target_label)
    return compute_visual_3d_diff(snap_a, snap_b, ignore_translation=align_translation, **kwargs)


def _heatmap_rgba(norm_vals):
    """Map normalized [0, 1] displacements into an unmistakable Turbo/Viridis-style RGBA ramp."""
    t = np.clip(np.asarray(norm_vals, dtype=np.float32), 0.0, 1.0)
    r = np.clip(1.8 * t - 0.35, 0.08, 1.0)
    g = np.clip(1.0 - 2.0 * np.abs(t - 0.5), 0.12, 0.95)
    b = np.clip(1.0 - 1.7 * t, 0.06, 0.92)
    # Zero displacement stays calm slate gray-blue so changes pop immediately
    zero = t <= 1e-6
    r[zero], g[zero], b[zero] = 0.22, 0.26, 0.32
    a = np.ones_like(t)
    return np.column_stack([r, g, b, a]).astype(np.float32)


def apply_diff_heatmap_to_mesh(obj, disp_magnitudes, *, attr_name="angelo_diff_heatmap", max_disp=None):
    """Paint per-vertex 3D diff displacement heatmap directly onto ``obj.data`` color attributes."""
    if bpy is None or obj is None or obj.type != "MESH":
        return False
    mesh = obj.data
    mags = np.asarray(disp_magnitudes, dtype=np.float32).ravel()
    if len(mags) != len(mesh.vertices) or len(mags) == 0:
        return False
    scale = float(max_disp) if (max_disp is not None and max_disp > 1e-7) else float(max(mags.max(), 1e-6))
    rgba = _heatmap_rgba(mags / scale)

    col_attr = mesh.color_attributes.get(attr_name)
    if col_attr is None:
        col_attr = mesh.color_attributes.new(attr_name, "FLOAT_COLOR", "POINT")
    col_attr.data.foreach_set("color", rgba.ravel())
    mesh.color_attributes.active_color = col_attr

    disp_attr = mesh.attributes.get("angelo_diff_disp_m")
    if disp_attr is None:
        disp_attr = mesh.attributes.new("angelo_diff_disp_m", "FLOAT", "POINT")
    disp_attr.data.foreach_set("value", mags)
    mesh.update()
    return True


_BASELINE_SNAP = None
_NAMED_SNAPSHOTS = {}
_MAX_NAMED_SNAPSHOTS = 16
_MAX_NAMED_SNAPSHOT_BYTES = 256 * 1024 * 1024


def _snapshot_bytes(snap):
    return sum(
        int(e["verts_co"].nbytes)
        for e in snap.get("objects", {}).values()
        if isinstance(e.get("verts_co"), np.ndarray)
    )


def clear_baseline():
    """Release cached visual diff snapshots (called on scene reload or preview shutdown)."""
    global _BASELINE_SNAP
    _BASELINE_SNAP = None
    _NAMED_SNAPSHOTS.clear()


def capture_named_checkpoint_snapshot(scene, checkpoint_name):
    """Store a visual 3D diff snapshot keyed by a named checkpoint for A/B comparison."""
    key = str(checkpoint_name or "").strip()
    if not key:
        raise ValueError("checkpoint_name cannot be empty")
    snap = capture_visual_snapshot(scene)
    _NAMED_SNAPSHOTS.pop(key, None)
    _NAMED_SNAPSHOTS[key] = snap
    total_b = sum(_snapshot_bytes(s) for s in _NAMED_SNAPSHOTS.values())
    while len(_NAMED_SNAPSHOTS) > 1 and (len(_NAMED_SNAPSHOTS) > _MAX_NAMED_SNAPSHOTS or total_b > _MAX_NAMED_SNAPSHOT_BYTES):
        evicted_k = next(iter(_NAMED_SNAPSHOTS))
        evicted = _NAMED_SNAPSHOTS.pop(evicted_k)
        total_b -= _snapshot_bytes(evicted)
    return snap


def diff_named_checkpoints(name_a, name_b, **kwargs):
    """Compare two previously captured named checkpoint snapshots."""
    sa = _NAMED_SNAPSHOTS.get(str(name_a))
    sb = _NAMED_SNAPSHOTS.get(str(name_b))
    if sa is None or sb is None:
        raise KeyError("Both named checkpoints must be captured before diffing")
    return compute_visual_3d_diff(sa, sb, **kwargs)


if bpy is not None:
    class ANGELO_OT_visual_3d_diff(bpy.types.Operator):
        bl_idname = "angelo.visual_3d_diff"
        bl_label = "Visual 3D Checkpoint Diff"
        bl_description = "Capture a 3D diff baseline or compare current vertices, shaders & keyframes with heatmap"
        bl_options = {"REGISTER", "UNDO"}
        capture_baseline: bpy.props.BoolProperty(name="Capture Baseline", default=False)

        def execute(self, context):
            from .ui_text import rpt_
            global _BASELINE_SNAP
            cur = capture_visual_snapshot(context.scene)
            if self.capture_baseline or _BASELINE_SNAP is None:
                _BASELINE_SNAP = cur
                self.report({"INFO"}, rpt_("Captured 3D diff baseline ({count} objects).", count=len(cur["objects"])))
                return {"FINISHED"}
            summary, disps = compute_visual_3d_diff(_BASELINE_SNAP, cur)
            painted = 0
            for nm, mags in disps.items():
                obj = context.scene.objects.get(nm)
                if obj is not None and apply_diff_heatmap_to_mesh(obj, mags):
                    painted += 1
            self.report(
                {"INFO"},
                rpt_(
                    "3D Diff: {geom} geom, {shader} shader, {anim} anim changes ({painted} heatmaps painted).",
                    geom=len(summary["geometry"]),
                    shader=len(summary["shaders"]["modified"]),
                    anim=len(summary["keyframes"]),
                    painted=painted,
                ),
            )
            return {"FINISHED"}

    DIFF_CLASSES = (ANGELO_OT_visual_3d_diff,)
else:
    DIFF_CLASSES = ()
