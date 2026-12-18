# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""3D Speed Ghost capture (Wireframe/Silhouette/Shaded Faces/Points) and 2D Rig Picker data persistence."""

import json

try:
    import bpy
    from mathutils import Vector
except ImportError:
    bpy = Vector = None

from . import animator_path_timing_math as ptm
from .animator_pack_spec import RIG_PICKER_PROP, filter_bones_by_mask, project_rig_picker_layout
from .animator_trails_fcurves import _restore_scene_frame, _scene_fps, _scene_unit_scale


def resolve_ghost_frame_list(scene, frame_start, frame_end, *, step=4, use_range=False, max_ghosts=24):
    """Build bounded sorted unique frame list for either ±step/±2*step around current or ``Every N`` across a range."""
    cur = int(scene.frame_current)
    st = max(1, int(step))
    cap = max(2, int(max_ghosts))
    if not use_range:
        return [cur - 2 * st, cur - st, cur + st, cur + 2 * st]
    fs, fe = int(min(frame_start, frame_end)), int(max(frame_start, frame_end))
    raw = [f for f in range(fs, fe + 1, st) if f != cur]
    if not raw:
        raw = [fs] if fs != cur else ([fe] if fe != cur else [cur])
    if len(raw) <= cap:
        return raw
    return [raw[int(round(i * (len(raw) - 1) / max(1, cap - 1)))] for i in range(cap)]


def _select_ghost_edges(eval_mesh, ghost_mode):
    if ghost_mode in ("WIREFRAME", "EDGES"):
        return list(eval_mesh.edges)
    adj = {}
    for poly in eval_mesh.polygons:
        nrm = poly.normal.copy()
        for ek in poly.edge_keys:
            adj.setdefault(ek, []).append(nrm)
    sil = []
    for e in eval_mesh.edges:
        ek = (e.vertices[0], e.vertices[1]) if e.vertices[0] < e.vertices[1] else (e.vertices[1], e.vertices[0])
        ns = adj.get(ek, ())
        if len(ns) == 1:
            sil.append(e)
        elif len(ns) >= 2:
            n0, n1 = ns[0], ns[1]
            if n0.dot(n1) < 0.88 or (n0.y <= 0.0) != (n1.y <= 0.0) or (n0.x <= 0.0) != (n1.x <= 0.0):
                sil.append(e)
    if ghost_mode in ("SILHOUETTE", "BOTH"):
        return sil if sil else list(eval_mesh.edges)
    return list(eval_mesh.edges)


def _ceil_stride(total, cap):
    c = max(1, int(cap))
    if total <= c:
        return 1
    return (total + c - 1) // c


def capture_mesh_ghosts(
    scene,
    mesh_obj,
    frames=None,
    max_edges_per_frame=4000,
    view_layer=None,
    ghost_mode="WIREFRAME",
    *,
    color_by_speed=False,
    max_tris_per_frame=3000,
    max_points_per_frame=2500,
    max_ghosts=24,
):
    """Capture evaluated world-space onion-skin / Speed Ghosts (Edges, Silhouette, Shaded Faces, Points, or Both)."""
    if mesh_obj is None or mesh_obj.type != "MESH":
        raise ValueError("3D mesh ghosting requires a MESH object")
    vl = view_layer or scene.view_layers[0]
    cur_frame = int(scene.frame_current)
    orig_subframe = float(getattr(scene, "frame_subframe", 0.0))
    raw_frames = sorted({int(f) for f in (frames if frames else (cur_frame - 6, cur_frame - 3, cur_frame + 3, cur_frame + 6))})
    cap = max(1, int(max_ghosts))
    if len(raw_frames) > cap:
        frame_list = [raw_frames[int(round(i * (len(raw_frames) - 1) / max(1, cap - 1)))] for i in range(cap)]
    else:
        frame_list = list(raw_frames)

    mode_u = str(ghost_mode or "WIREFRAME").upper()
    if mode_u == "EDGES":
        mode_u = "WIREFRAME"
    want_edges = mode_u in ("WIREFRAME", "SILHOUETTE", "BOTH")
    want_faces = mode_u in ("FACES", "BOTH")
    want_points = mode_u == "POINTS"

    past_lines, future_lines, edge_counts = [], [], {}
    tri_counts, point_counts = {}, {}
    per_frame_data = []
    centers = []
    light_dir = Vector((0.36, -0.52, 0.77)).normalized() if Vector is not None else None

    try:
        for f in frame_list:
            scene.frame_set(int(f))
            vl.update()
            depsgraph = getattr(vl, "depsgraph", None) or bpy.context.evaluated_depsgraph_get()
            eval_obj = mesh_obj.evaluated_get(depsgraph)
            eval_mesh = eval_obj.to_mesh()
            try:
                mw = eval_obj.matrix_world
                n_mat = mw.to_3x3().inverted_safe().transposed()
                verts = [mw @ v.co for v in eval_mesh.vertices]
                if verts:
                    inv_n = 1.0 / len(verts)
                    cx = sum(v.x for v in verts) * inv_n
                    cy = sum(v.y for v in verts) * inv_n
                    cz = sum(v.z for v in verts) * inv_n
                    top_z = max(v.z for v in verts)
                    center = (float(cx), float(cy), float(cz))
                    label_pos = (float(cx), float(cy), float(top_z))
                else:
                    t = mw.translation
                    center = (float(t.x), float(t.y), float(t.z))
                    label_pos = center
                centers.append((int(f), center))

                f_edges = []
                if want_edges:
                    edges = _select_ghost_edges(eval_mesh, mode_u)
                    step = _ceil_stride(len(edges), max_edges_per_frame)
                    for idx in range(0, len(edges), step):
                        e = edges[idx]
                        v0, v1 = verts[e.vertices[0]], verts[e.vertices[1]]
                        f_edges.append((float(v0.x), float(v0.y), float(v0.z)))
                        f_edges.append((float(v1.x), float(v1.y), float(v1.z)))
                    edge_counts[int(f)] = len(f_edges) // 2
                else:
                    edge_counts[int(f)] = 0

                f_tris = []
                f_tri_shades = []
                if want_faces:
                    eval_mesh.calc_loop_triangles()
                    ltris = eval_mesh.loop_triangles
                    t_step = _ceil_stride(len(ltris), max_tris_per_frame)
                    for idx in range(0, len(ltris), t_step):
                        lt = ltris[idx]
                        n_w = (n_mat @ lt.normal)
                        n_len = n_w.length
                        shade = 0.78
                        if n_len > 1e-6 and light_dir is not None:
                            n_w /= n_len
                            # Hemisphere diffuse shading gives crisp 3D volume readability to translucent ghosts.
                            shade = 0.56 + 0.44 * abs(float(n_w.dot(light_dir)))
                        for vi in lt.vertices:
                            v = verts[vi]
                            f_tris.append((float(v.x), float(v.y), float(v.z)))
                            f_tri_shades.append(shade)
                    tri_counts[int(f)] = len(f_tris) // 3
                else:
                    tri_counts[int(f)] = 0

                f_pts = []
                if want_points and verts:
                    p_step = _ceil_stride(len(verts), max_points_per_frame)
                    for idx in range(0, len(verts), p_step):
                        v = verts[idx]
                        f_pts.append((float(v.x), float(v.y), float(v.z)))
                    point_counts[int(f)] = len(f_pts)
                else:
                    point_counts[int(f)] = 0

                per_frame_data.append((int(f), label_pos, f_edges, f_tris, f_tri_shades, f_pts))
            finally:
                eval_obj.to_mesh_clear()
    finally:
        _restore_scene_frame(scene, cur_frame, orig_subframe, vl)

    fps = _scene_fps(scene)
    unit_scale = _scene_unit_scale(scene)
    speed_info = ptm.compute_frame_speeds_mps(centers, fps=fps, unit_scale=unit_scale)
    spd_by_frame = dict(speed_info["speeds_mps"])
    s_min, s_max, s_avg = speed_info["min_mps"], speed_info["max_mps"], speed_info["avg_mps"]

    past_rgba = (0.18, 0.80, 0.78, 0.45)
    future_rgba = (0.96, 0.72, 0.22, 0.45)
    ghost_colored_lines, ghost_line_colors = [], []
    ghost_tris, ghost_tri_colors = [], []
    ghost_points, ghost_point_colors = [], []
    speed_labels = []

    max_dist_f = max((abs(f - cur_frame) for f in frame_list), default=1) or 1
    for f, label_pos, f_edges, f_tris, f_tri_shades, f_pts in per_frame_data:
        spd = float(spd_by_frame.get(f, 0.0))
        is_past = f <= cur_frame
        # Subtle temporal distance fade keeps ghosts nearest the playhead clearest.
        fade = 1.0 - 0.35 * min(1.0, abs(f - cur_frame) / max(1.0, float(max_dist_f)))
        if color_by_speed:
            line_col = ptm.velocity_rgba(spd, s_min, s_max, alpha=0.68 * fade, s_avg=s_avg)
            tri_base = ptm.velocity_rgba(spd, s_min, s_max, alpha=0.30 * fade, s_avg=s_avg)
            pt_col = ptm.velocity_rgba(spd, s_min, s_max, alpha=0.90 * fade, s_avg=s_avg)
            badge_col = ptm.velocity_rgba(spd, s_min, s_max, alpha=0.95, s_avg=s_avg)
        else:
            base = past_rgba if is_past else future_rgba
            line_col = (base[0], base[1], base[2], base[3] * fade)
            tri_base = (base[0], base[1], base[2], 0.28 * fade)
            pt_col = (base[0], base[1], base[2], 0.88 * fade)
            badge_col = (base[0], base[1], base[2], 0.95)

        if f_edges:
            if is_past:
                past_lines.extend(f_edges)
            else:
                future_lines.extend(f_edges)
            if color_by_speed:
                ghost_colored_lines.extend(f_edges)
                ghost_line_colors.extend([line_col] * len(f_edges))
        if f_tris:
            ghost_tris.extend(f_tris)
            tr, tg_c, tb, ta = tri_base
            ghost_tri_colors.extend(
                (min(1.0, tr * sh), min(1.0, tg_c * sh), min(1.0, tb * sh), ta)
                for sh in f_tri_shades
            )
        if f_pts:
            ghost_points.extend(f_pts)
            ghost_point_colors.extend([pt_col] * len(f_pts))
        speed_labels.append({
            "frame": int(f),
            "pos": label_pos,
            "speed_mps": round(spd, 4),
            "is_knot": False,
            "color": badge_col,
        })

    return {
        "mesh": mesh_obj.name,
        "frames": [int(f) for f in frame_list],
        "ghost_mode": mode_u,
        "color_by_speed": bool(color_by_speed),
        "edge_counts": edge_counts,
        "tri_counts": tri_counts,
        "point_counts": point_counts,
        "past_lines": past_lines,
        "future_lines": future_lines,
        "ghost_colored_lines": ghost_colored_lines,
        "ghost_line_colors": ghost_line_colors,
        "ghost_tris": ghost_tris,
        "ghost_tri_colors": ghost_tri_colors,
        "ghost_points": ghost_points,
        "ghost_point_colors": ghost_point_colors,
        "frame_speeds_mps": speed_info["speeds_mps"],
        "speed_stats": {
            "min_mps": speed_info["min_mps"],
            "max_mps": speed_info["max_mps"],
            "avg_mps": speed_info["avg_mps"],
            "peak_frame": speed_info["peak_frame"],
            "fps": speed_info["fps"],
            "unit_scale": speed_info["unit_scale"],
        },
        "speed_labels": speed_labels,
    }


def _inactive_ik_bones(armature):
    """Return Angelo IK effector/pole bone names whose limb currently has FK active (IK influence <= 0)."""
    from . import ik_controls

    inactive = set()
    for limb in ik_controls.limbs(armature):
        active_ik = any(c.influence > 1e-4 for c in ik_controls.switches(armature, limb))
        if not active_ik:
            for name in (limb.get("effector"), limb.get("pole")):
                if name:
                    inactive.add(name)
    return inactive


def _picker_bone_roles(armature, scene=None):
    """Canonical role hints for picker and bone-mask classification (handles Japanese/MMD/arbitrary skeletons)."""
    roles = {}
    for b in armature.data.bones:
        en = b.get("pmx_name_en")
        if en:
            roles[b.name] = str(en)
    try:
        from . import skeleton_facts, skeleton_roles
        scn = scene or getattr(bpy.context, "scene", None)
        if scn is not None:
            rig = skeleton_facts.gather(scn, armature)["rig"]
            mp = skeleton_roles.map_roles(rig)
            for role, idx in mp.roles.items():
                roles.setdefault(rig.names[idx], role)
    except Exception:
        pass
    try:
        from .vrm_mapping import auto_map_humanoid_bones

        bnames = [b.name for b in armature.data.bones]
        pmap = {b.name: (b.parent.name if b.parent else None) for b in armature.data.bones}
        hb = auto_map_humanoid_bones(bnames, pmap, {}, {})
        for role, bname in hb.items():
            roles.setdefault(bname, role)
    except Exception:
        pass
    return roles


def build_rig_picker_data(armature, include_deform_only=False, mask_preset="ALL", hide_inactive_ik=True):
    """Build and store normalized 2D front-body Rig Picker button layout on ``armature.data``."""
    from . import ik_controls

    if armature is None or armature.type != "ARMATURE" or armature.data is None:
        raise ValueError("Rig Picker requires an ARMATURE object")
    inactive_ik = _inactive_ik_bones(armature) if hide_inactive_ik else set()
    bones = [
        b for b in armature.data.bones
        if (not include_deform_only or b.use_deform)
        and not b.get("angelo_ik_mechanism")
        and b.name not in inactive_ik
        and not (hide_inactive_ik and b.get("angelo_ik_control") and ik_controls.is_bone_hidden(armature, b.name))
        and not ik_controls.is_bone_hidden(armature, b.name)
    ]
    bone_roles = _picker_bone_roles(armature)
    admitted = set(filter_bones_by_mask([b.name for b in bones], preset=mask_preset, bone_roles=bone_roles))
    rest_heads = [(b.name, (float(b.head_local.x), float(b.head_local.y), float(b.head_local.z))) for b in bones if b.name in admitted]
    buttons = project_rig_picker_layout(rest_heads, bone_roles=bone_roles)
    payload = json.dumps(
        {"version": 1, "mask_preset": str(mask_preset or "ALL"), "buttons": list(buttons)},
        sort_keys=True, separators=(",", ":"),
    )
    armature.data[RIG_PICKER_PROP] = payload
    return {"armature": armature.name, "button_count": len(buttons), "buttons": buttons, "mask_preset": mask_preset}


def read_rig_picker_mask(armature):
    if armature is None or armature.type != "ARMATURE" or armature.data is None:
        return "ALL"
    raw = armature.data.get(RIG_PICKER_PROP)
    if not raw:
        return "ALL"
    try:
        data = json.loads(str(raw))
        return str(data.get("mask_preset") or "ALL")
    except (ValueError, TypeError):
        return "ALL"


def read_rig_picker_data(armature):
    if armature is None or armature.type != "ARMATURE" or armature.data is None:
        return []
    raw = armature.data.get(RIG_PICKER_PROP)
    if not raw:
        return []
    try:
        data = json.loads(str(raw))
        buttons = list(data.get("buttons") or ())
    except (ValueError, TypeError):
        return []
    from . import ik_controls
    return [b for b in buttons if b.get("bone") in armature.data.bones and not ik_controls.is_bone_hidden(armature, b["bone"])]


def select_picker_bone(armature, bone_name):
    """Select and activate ``bone_name`` on ``armature`` from the 2D Rig Picker."""
    if armature is None or armature.type != "ARMATURE" or armature.data is None:
        return False
    bone = armature.data.bones.get(bone_name)
    if bone is None:
        return False
    if armature.pose is not None:
        for pb in armature.pose.bones:
            if hasattr(pb, "select"):
                pb.select = (pb.name == bone_name)
    for b in armature.data.bones:
        if hasattr(b, "select"):
            b.select = (b.name == bone_name)
    armature.data.bones.active = bone
    return True
