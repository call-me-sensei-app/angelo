# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live 3D viewport gizmo overlays for Universal Fields & Groups + STACK/PACKING cloner helpers."""

import json
import math
import random

import bpy
from mathutils import Vector
from . import mesh_buffers

_FIELD_DRAW_HANDLE = None
_LIVE_FRAME_HANDLER_INSTALLED = False
_GIZMO_DIRTY_GEN = 0
_GIZMO_CACHE = {}  # {scene_uid: (gen, frame, [(col, batch), ...])}
_LIVE_FIELD_UIDS_CACHE = {}  # {scene_uid: (gen, set_of_obj_names)}


def _mark_gizmos_dirty(_scene=None, _depsgraph=None):
    global _GIZMO_DIRTY_GEN
    _GIZMO_DIRTY_GEN += 1
    if _depsgraph is None:
        _GIZMO_CACHE.clear()
        _LIVE_FIELD_UIDS_CACHE.clear()


_persistent_dec = getattr(getattr(getattr(bpy, "app", None), "handlers", None), "persistent", None)
if callable(_persistent_dec):
    _mark_gizmos_dirty = _persistent_dec(_mark_gizmos_dirty)


def _install_dirty_hooks():
    handlers = getattr(getattr(bpy, "app", None), "handlers", None)
    if handlers is None:
        return
    for name in ("depsgraph_update_post", "load_post"):
        hlist = getattr(handlers, name, None)
        if hlist is not None and _mark_gizmos_dirty not in hlist:
            hlist.append(_mark_gizmos_dirty)


def _wire_circle(ctr, radius, axis="Z", segs=24):
    pts = []
    cx, cy, cz = float(ctr[0]), float(ctr[1]), float(ctr[2])
    for i in range(segs):
        a0 = 2.0 * math.pi * i / segs
        a1 = 2.0 * math.pi * (i + 1) / segs
        c0, s0, c1, s1 = math.cos(a0) * radius, math.sin(a0) * radius, math.cos(a1) * radius, math.sin(a1) * radius
        if axis == "Z":
            pts.extend([(cx + c0, cy + s0, cz), (cx + c1, cy + s1, cz)])
        elif axis == "Y":
            pts.extend([(cx + c0, cy, cz + s0), (cx + c1, cy, cz + s1)])
        else:
            pts.extend([(cx, cy + c0, cz + s0), (cx, cy + c1, cz + s1)])
    return pts


def _wire_box(ctr, half_ext):
    cx, cy, cz = float(ctr[0]), float(ctr[1]), float(ctr[2])
    hx, hy, hz = float(half_ext[0]), float(half_ext[1]), float(half_ext[2])
    v = [
        (cx - hx, cy - hy, cz - hz), (cx + hx, cy - hy, cz - hz),
        (cx + hx, cy + hy, cz - hz), (cx - hx, cy + hy, cz - hz),
        (cx - hx, cy - hy, cz + hz), (cx + hx, cy - hy, cz + hz),
        (cx + hx, cy + hy, cz + hz), (cx - hx, cy + hy, cz + hz),
    ]
    edges = [(0, 1), (1, 2), (2, 3), (3, 0), (4, 5), (5, 6), (6, 7), (7, 4), (0, 4), (1, 5), (2, 6), (3, 7)]
    out = []
    for a, b in edges:
        out.extend([v[a], v[b]])
    return out


def _build_gizmo_batches(scene, shader, batch_for_shader):
    """Build GPU line batches once per depsgraph/frame change (O(N) single pass, zero per-frame JSON/VBO churn)."""
    parent_mesh_children = {}
    field_objs = []
    group_objs = []
    for obj in scene.objects:
        p = obj.parent
        if p is not None and obj.type == "MESH":
            parent_mesh_children.setdefault(p.as_pointer(), []).append(obj)
        raw_f = obj.get("angelo_mograph_fields_v1")
        if isinstance(raw_f, str) and raw_f.startswith("[") and obj.get("angelo_field_gizmo_visible", True):
            field_objs.append((obj, raw_f))
        raw_g = obj.get("angelo_group_v1")
        if isinstance(raw_g, str) and raw_g.startswith("{") and obj.get("angelo_group_bbox_visible", True):
            group_objs.append(obj)

    if not field_objs and not group_objs:
        return ()

    # Group line segments by color so we emit a minimal number of VBO batches.
    by_color = {}
    for _obj, raw_f in field_objs:
        try:
            fields = json.loads(raw_f)
        except Exception:
            fields = []
        for f in fields:
            ftype = str(f.get("field_type") or "SPHERICAL").upper()
            ctr = f.get("center", [0.0, 0.0, 0.0])
            r_in = float(f.get("inner_radius", 0.25))
            r_out = max(r_in + 0.01, float(f.get("outer_radius", 2.5)))
            if ftype == "BOX":
                pts_out = _wire_box(ctr, (r_out, r_out, r_out))
                pts_in = _wire_box(ctr, (r_in, r_in, r_in))
                col = (0.25, 0.85, 1.0, 0.75)
            elif ftype == "LINEAR":
                ax = Vector(f.get("axis", [0.0, 0.0, 1.0]))
                ax = ax.normalized() if ax.length > 1e-6 else Vector((0.0, 0.0, 1.0))
                cvec = Vector(ctr)
                p0, p1 = tuple(cvec - ax * r_out), tuple(cvec + ax * r_out)
                pts_out = [p0, p1] + _wire_circle(p0, 0.35, "Z", 16) + _wire_circle(p1, 0.35, "Z", 16)
                pts_in = []
                col = (1.0, 0.72, 0.2, 0.85)
            else:
                pts_out = _wire_circle(ctr, r_out, "Z") + _wire_circle(ctr, r_out, "Y") + _wire_circle(ctr, r_out, "X")
                pts_in = _wire_circle(ctr, r_in, "Z")
                col = (0.35, 0.95, 0.55, 0.75)
            if pts_out:
                by_color.setdefault(col, []).extend(pts_out)
            if pts_in:
                by_color.setdefault((col[0], col[1], col[2], 0.4), []).extend(pts_in)

    for obj in group_objs:
        children = parent_mesh_children.get(obj.as_pointer())
        if not children:
            continue
        corners = [o.matrix_world @ Vector(c) for o in children for c in o.bound_box]
        mn = Vector((min(v.x for v in corners), min(v.y for v in corners), min(v.z for v in corners)))
        mx = Vector((max(v.x for v in corners), max(v.y for v in corners), max(v.z for v in corners)))
        ctr_g = (mn + mx) * 0.5
        half_g = (mx - mn) * 0.5 + Vector((0.03, 0.03, 0.03))
        is_open = bool(obj.get("angelo_group_open", False))
        g_col = (1.0, 0.55, 0.15, 0.9) if is_open else (0.45, 0.78, 1.0, 0.65)
        by_color.setdefault(g_col, []).extend(_wire_box(ctr_g, half_g))

    return tuple((col, batch_for_shader(shader, "LINES", {"pos": pts})) for col, pts in by_color.items() if pts)


def _draw_field_and_group_gizmos():
    if bpy.app.background:
        return
    try:
        import gpu
        from gpu_extras.batch import batch_for_shader
    except Exception:
        return
    scene = getattr(bpy.context, "scene", None)
    if scene is None:
        return
    shader = gpu.shader.from_builtin("UNIFORM_COLOR")
    suid = getattr(scene, "session_uid", id(scene))
    frame = int(getattr(scene, "frame_current", 1))
    cached = _GIZMO_CACHE.get(suid)
    if cached is None or cached[0] != _GIZMO_DIRTY_GEN or cached[1] != frame:
        batches = _build_gizmo_batches(scene, shader, batch_for_shader)
        if len(_GIZMO_CACHE) > 8:
            _GIZMO_CACHE.clear()
        _GIZMO_CACHE[suid] = (_GIZMO_DIRTY_GEN, frame, batches)
    else:
        batches = cached[2]
    if not batches:
        return
    gpu.state.blend_set("ALPHA")
    gpu.state.line_width_set(1.5)
    shader.bind()
    for col, batch in batches:
        shader.uniform_float("color", col)
        batch.draw(shader)
    gpu.state.line_width_set(1.0)
    gpu.state.blend_set("NONE")


def ensure_field_gizmo_handler():
    """Register the live 3D viewport gizmo draw handler once in interactive sessions."""
    global _FIELD_DRAW_HANDLE
    _install_dirty_hooks()
    if bpy.app.background or _FIELD_DRAW_HANDLE is not None:
        return False
    try:
        _FIELD_DRAW_HANDLE = bpy.types.SpaceView3D.draw_handler_add(
            _draw_field_and_group_gizmos, (), "WINDOW", "POST_VIEW",
        )
        return True
    except Exception:
        return False


def _on_live_field_frame_change(scene, _depsgraph=None):
    from . import edit_tool_hold
    if not bpy.app.background and edit_tool_hold.running():
        return
    suid = getattr(scene, "session_uid", id(scene))
    cached = _LIVE_FIELD_UIDS_CACHE.get(suid)
    if cached is None or cached[0] != _GIZMO_DIRTY_GEN:
        live_names = [
            o.name for o in getattr(scene, "objects", ())
            if o.type == "MESH" and o.get("angelo_field_live_update")
        ]
        _LIVE_FIELD_UIDS_CACHE[suid] = (_GIZMO_DIRTY_GEN, live_names)
    else:
        live_names = cached[1]
    if not live_names:
        return
    import numpy as np
    from .mograph_fields_ops import FIELDS_PROP, evaluate_field_stack
    frame = int(getattr(scene, "frame_current", 1))
    sc_objs = getattr(scene, "objects", None)
    for oname in live_names:
        obj = sc_objs.get(oname) if sc_objs is not None else None
        if obj is None or obj.type != "MESH" or not obj.get("angelo_field_live_update"):
            continue
        raw = obj.get(FIELDS_PROP) or obj.data.get(FIELDS_PROP)
        if not isinstance(raw, str) or not raw.startswith("["):
            continue
        try:
            fields = json.loads(raw)
        except Exception:
            continue
        n_v = len(obj.data.vertices)
        if not n_v:
            continue
        local_co = np.empty(n_v * 3, dtype=np.float32)
        mesh_buffers.read_positions(obj.data, local_co)
        mw = np.array(obj.matrix_world, dtype=np.float32)
        world_co = local_co.reshape((n_v, 3)) @ mw[:3, :3].T + mw[:3, 3]
        weights = evaluate_field_stack(world_co, fields, frame=frame, context=None, scene=scene)
        aname = str(obj.get("angelo_field_attr") or "angelo_field_weight")
        attr = obj.data.attributes.get(aname) or obj.data.attributes.new(name=aname, type="FLOAT", domain="POINT")
        attr.data.foreach_set("value", weights)


def ensure_live_field_frame_handler():
    global _LIVE_FRAME_HANDLER_INSTALLED
    _install_dirty_hooks()
    if _LIVE_FRAME_HANDLER_INSTALLED:
        return True
    if _on_live_field_frame_change not in bpy.app.handlers.frame_change_post:
        bpy.app.handlers.frame_change_post.append(_on_live_field_frame_change)
    _LIVE_FRAME_HANDLER_INSTALLED = True
    return True


def compute_stack_or_pack_points(mode, src_obj, count, spacing, stack_axis, pack_bounds, pack_padding, seed):
    """Compute exact non-overlapping STACK or PACKING clone positions in local space."""
    if src_obj is not None and src_obj.type == "MESH" and src_obj.bound_box:
        bb = [Vector(c) for c in src_obj.bound_box]
        ext = Vector((
            max(v.x for v in bb) - min(v.x for v in bb),
            max(v.y for v in bb) - min(v.y for v in bb),
            max(v.z for v in bb) - min(v.z for v in bb),
        ))
    else:
        ext = Vector((max(0.1, spacing[0]), max(0.1, spacing[1]), max(0.1, spacing[2])))
    ext = Vector((max(0.05, ext.x), max(0.05, ext.y), max(0.05, ext.z)))
    pad = max(0.0, float(pack_padding))
    pts = []
    if mode == "STACK":
        ax = {"X": 0, "Y": 1, "Z": 2}.get(str(stack_axis or "Z").upper(), 2)
        step = ext[ax] + pad
        for i in range(max(1, int(count))):
            co = [0.0, 0.0, 0.0]
            co[ax] = i * step
            pts.append(tuple(co))
        return pts

    # PACKING: deterministic non-overlapping circle/sphere packing inside pack_bounds
    rng = random.Random(int(seed))
    bx = max(ext.x + pad, float(pack_bounds[0]) if len(pack_bounds) >= 1 else 4.0)
    by = max(ext.y + pad, float(pack_bounds[1]) if len(pack_bounds) >= 2 else 4.0)
    bz = max(0.0, float(pack_bounds[2]) if len(pack_bounds) >= 3 else 0.0)
    rad = 0.5 * math.hypot(ext.x, ext.y) + pad
    min_dist_sq = (2.0 * rad) ** 2
    target_n = max(1, int(count))
    for _ in range(target_n * 80):
        if len(pts) >= target_n:
            break
        cand = (
            rng.uniform(-0.5 * bx + rad, 0.5 * bx - rad) if bx > 2.0 * rad else 0.0,
            rng.uniform(-0.5 * by + rad, 0.5 * by - rad) if by > 2.0 * rad else 0.0,
            rng.uniform(0.0, bz) if bz > 1e-4 else 0.0,
        )
        if all((cand[0] - q[0]) ** 2 + (cand[1] - q[1]) ** 2 + (cand[2] - q[2]) ** 2 >= min_dist_sq for q in pts):
            pts.append(cand)
    # Deterministic tight grid fallback for remaining items if bounds were smaller than count*area
    cols = max(1, int(math.ceil(math.sqrt(target_n))))
    pitch_x, pitch_y = ext.x + pad, ext.y + pad
    idx = 0
    while len(pts) < target_n:
        r, c = divmod(idx, cols)
        cand = ((c - 0.5 * (cols - 1)) * pitch_x, r * pitch_y, 0.0)
        idx += 1
        if all((cand[0] - q[0]) ** 2 + (cand[1] - q[1]) ** 2 + (cand[2] - q[2]) ** 2 >= (0.9 * min(pitch_x, pitch_y)) ** 2 for q in pts):
            pts.append(cand)
        elif idx > target_n * 8:
            pts.append((cand[0], cand[1], (idx // max(1, target_n)) * (ext.z + pad)))
    return pts


def apply_effector_chain(ng, inst_socket, weight_socket, effectors, total_target, spl_obj, field_center, seed):
    """Apply 1..N ordered effectors sequentially onto a Geometry Nodes Instances stream."""
    cur_inst = inst_socket
    n_pos = ng.nodes.new("GeometryNodeInputPosition")
    for e_idx, eff_cfg in enumerate(effectors):
        etype = str(eff_cfg.get("effector") or "PLAIN").upper()
        ew = weight_socket
        strength = float(eff_cfg.get("strength", 1.0))
        if abs(strength - 1.0) > 1e-5:
            ms = ng.nodes.new("ShaderNodeMath")
            ms.operation = "MULTIPLY"
            ng.links.new(ew, ms.inputs[0])
            ms.inputs[1].default_value = strength
            ew = ms.outputs["Value"]
        if etype == "RANDOM":
            rnd = ng.nodes.new("FunctionNodeRandomValue")
            rnd.data_type = "FLOAT"
            rnd.inputs["Min"].default_value = 0.1
            rnd.inputs["Max"].default_value = 1.0
            rnd.inputs["Seed"].default_value = int(eff_cfg.get("seed", seed + e_idx * 17))
            mul = ng.nodes.new("ShaderNodeMath")
            mul.operation = "MULTIPLY"
            ng.links.new(ew, mul.inputs[0])
            ng.links.new(rnd.outputs["Value"], mul.inputs[1])
            ew = mul.outputs["Value"]
        elif etype == "STEP":
            idx_n = ng.nodes.new("GeometryNodeInputIndex")
            div_n = ng.nodes.new("ShaderNodeMath")
            div_n.operation = "DIVIDE"
            ng.links.new(idx_n.outputs["Index"], div_n.inputs[0])
            div_n.inputs[1].default_value = float(max(1, total_target - 1))
            mul = ng.nodes.new("ShaderNodeMath")
            mul.operation = "MULTIPLY"
            ng.links.new(ew, mul.inputs[0])
            ng.links.new(div_n.outputs["Value"], mul.inputs[1])
            ew = mul.outputs["Value"]
        elif etype == "DELAY_SPRING":
            idx_n = ng.nodes.new("GeometryNodeInputIndex")
            ph = ng.nodes.new("ShaderNodeMath")
            ph.operation = "MULTIPLY"
            ng.links.new(idx_n.outputs["Index"], ph.inputs[0])
            ph.inputs[1].default_value = 0.7
            cs = ng.nodes.new("ShaderNodeMath")
            cs.operation = "COSINE"
            ng.links.new(ph.outputs["Value"], cs.inputs[0])
            sh = ng.nodes.new("ShaderNodeMath")
            sh.operation = "MULTIPLY_ADD"
            ng.links.new(cs.outputs["Value"], sh.inputs[0])
            sh.inputs[1].default_value, sh.inputs[2].default_value = 0.45, 0.55
            mul = ng.nodes.new("ShaderNodeMath")
            mul.operation = "MULTIPLY"
            ng.links.new(ew, mul.inputs[0])
            ng.links.new(sh.outputs["Value"], mul.inputs[1])
            ew = mul.outputs["Value"]
        elif etype == "SHADER":
            tex = ng.nodes.new("ShaderNodeTexNoise")
            tex.inputs["Scale"].default_value = float(eff_cfg.get("scale", [2.5, 2.5, 2.5])[0]) if isinstance(eff_cfg.get("scale"), (list, tuple)) else 2.5
            ng.links.new(n_pos.outputs["Position"], tex.inputs["Vector"])
            mul = ng.nodes.new("ShaderNodeMath")
            mul.operation = "MULTIPLY"
            ng.links.new(ew, mul.inputs[0])
            ng.links.new(tex.outputs["Fac"], mul.inputs[1])
            ew = mul.outputs["Value"]
        elif etype == "FORMULA":
            idx_n = ng.nodes.new("GeometryNodeInputIndex")
            freq = float(eff_cfg.get("formula_freq", 1.5))
            ph = ng.nodes.new("ShaderNodeMath")
            ph.operation = "MULTIPLY"
            ng.links.new(idx_n.outputs["Index"], ph.inputs[0])
            ph.inputs[1].default_value = freq * 0.25
            sn = ng.nodes.new("ShaderNodeMath")
            sn.operation = "SINE"
            ng.links.new(ph.outputs["Value"], sn.inputs[0])
            rem = ng.nodes.new("ShaderNodeMath")
            rem.operation = "MULTIPLY_ADD"
            ng.links.new(sn.outputs["Value"], rem.inputs[0])
            rem.inputs[1].default_value, rem.inputs[2].default_value = 0.5, 0.5
            mul = ng.nodes.new("ShaderNodeMath")
            mul.operation = "MULTIPLY"
            ng.links.new(ew, mul.inputs[0])
            ng.links.new(rem.outputs["Value"], mul.inputs[1])
            ew = mul.outputs["Value"]

        tr = ng.nodes.new("GeometryNodeTranslateInstances")
        ng.links.new(cur_inst, tr.inputs["Instances"])
        if etype == "PUSH_APART":
            v_rad = ng.nodes.new("ShaderNodeVectorMath")
            v_rad.operation = "SUBTRACT"
            ng.links.new(n_pos.outputs["Position"], v_rad.inputs[0])
            v_rad.inputs[1].default_value = tuple(float(v) for v in field_center)
            v_nrm = ng.nodes.new("ShaderNodeVectorMath")
            v_nrm.operation = "NORMALIZE"
            ng.links.new(v_rad.outputs["Vector"], v_nrm.inputs[0])
            v_push = ng.nodes.new("ShaderNodeVectorMath")
            v_push.operation = "SCALE"
            ng.links.new(v_nrm.outputs["Vector"], v_push.inputs[0])
            m_rad = ng.nodes.new("ShaderNodeMath")
            m_rad.operation = "MULTIPLY"
            ng.links.new(ew, m_rad.inputs[0])
            m_rad.inputs[1].default_value = max(0.05, float(eff_cfg.get("push_apart_radius", 0.5)))
            ng.links.new(m_rad.outputs["Value"], v_push.inputs["Scale"])
            ng.links.new(v_push.outputs["Vector"], tr.inputs["Translation"])
        else:
            v_off = ng.nodes.new("ShaderNodeVectorMath")
            v_off.operation = "SCALE"
            v_off.inputs[0].default_value = tuple(float(v) for v in eff_cfg.get("offset", [0.0, 0.0, 0.0]))
            ng.links.new(ew, v_off.inputs["Scale"])
            ng.links.new(v_off.outputs["Vector"], tr.inputs["Translation"])

        rt = ng.nodes.new("GeometryNodeRotateInstances")
        ng.links.new(tr.outputs["Instances"], rt.inputs["Instances"])
        if etype == "TARGET_LOOKAT":
            v_sub = ng.nodes.new("ShaderNodeVectorMath")
            v_sub.operation = "SUBTRACT"
            v_sub.inputs[0].default_value = tuple(float(v) for v in field_center)
            ng.links.new(n_pos.outputs["Position"], v_sub.inputs[1])
            aln = ng.nodes.new("FunctionNodeAlignEulerToVector")
            aln.axis = "Z"
            ng.links.new(v_sub.outputs["Vector"], aln.inputs["Vector"])
            ng.links.new(aln.outputs["Rotation"], rt.inputs["Rotation"])
        elif etype == "SPLINE_FOLLOW" and spl_obj is not None:
            s_inf = ng.nodes.new("GeometryNodeObjectInfo")
            s_inf.inputs["Object"].default_value = spl_obj
            scv = ng.nodes.new("GeometryNodeSampleCurve")
            scv.mode = "FACTOR"
            ng.links.new(s_inf.outputs["Geometry"], scv.inputs["Curves"])
            idx_n = ng.nodes.new("GeometryNodeInputIndex")
            div_f = ng.nodes.new("ShaderNodeMath")
            div_f.operation = "DIVIDE"
            ng.links.new(idx_n.outputs["Index"], div_f.inputs[0])
            div_f.inputs[1].default_value = float(max(1, total_target - 1))
            ng.links.new(div_f.outputs["Value"], scv.inputs["Factor"])
            aln = ng.nodes.new("FunctionNodeAlignEulerToVector")
            aln.axis = "Y"
            ng.links.new(scv.outputs["Tangent"], aln.inputs["Vector"])
            ng.links.new(aln.outputs["Rotation"], rt.inputs["Rotation"])
        else:
            v_rot = ng.nodes.new("ShaderNodeVectorMath")
            v_rot.operation = "SCALE"
            v_rot.inputs[0].default_value = tuple(math.radians(float(v)) for v in eff_cfg.get("rotation_deg", [0.0, 0.0, 0.0]))
            ng.links.new(ew, v_rot.inputs["Scale"])
            ng.links.new(v_rot.outputs["Vector"], rt.inputs["Rotation"])

        mx_sc = ng.nodes.new("ShaderNodeMix")
        mx_sc.data_type = "VECTOR"
        ng.links.new(ew, mx_sc.inputs["Factor"])
        mx_sc.inputs["A"].default_value = (1.0, 1.0, 1.0)
        mx_sc.inputs["B"].default_value = tuple(float(v) for v in eff_cfg.get("scale", [1.0, 1.0, 1.0]))
        sc = ng.nodes.new("GeometryNodeScaleInstances")
        ng.links.new(rt.outputs["Instances"], sc.inputs["Instances"])
        ng.links.new(mx_sc.outputs["Result"], sc.inputs["Scale"])
        cur_inst = sc.outputs["Instances"]
    return cur_inst
