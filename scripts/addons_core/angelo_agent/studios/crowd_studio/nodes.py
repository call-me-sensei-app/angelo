# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Compiled C++ Blender 5.3 Geometry Nodes Crowd Engine (zero Python per-frame handlers).

One shared GN graph drives all formations (STATIC, LINEAR, PATH, TRAJECTORY), Focus Look-At,
foot-contact stride-locked animation phase, motion-blur-safe rounded pose selection,
3-tier distance LOD, camera frustum/distance culling (reusing ``scatter_nodes_cull``),
stable-ID viewport thinning, and ``Instance on Points`` over a zero-padded pose bank.
"""

from __future__ import annotations

import math

try:
    import bpy
except ImportError:  # Host unit tests outside Blender.
    bpy = None

from ... import scatter_nodes_cull
from ...v330_live_gn_registry import stamp_verified_tree, verify_tree_manifest
from ...v400_crowd_gn_policy import CROWD_GN_SOURCE, assert_crowd_tree_valid
from .spec import (
    ATTR_BANK,
    ATTR_FACE,
    ATTR_HIDDEN,
    ATTR_LANE,
    ATTR_LANE_CYCLIC,
    ATTR_LATERAL,
    ATTR_PACE,
    ATTR_PHASE,
    ATTR_POSES,
    ATTR_RATE,
    ATTR_REST_BANK,
    ATTR_REST_POSES,
    ATTR_REST_RATE,
    ATTR_ROT,
    ATTR_SCALE,
    ATTR_SLOT,
    ATTR_STRIDE,
    ATTR_TDIST,
    ATTR_THIN,
    ATTR_TREST,
    ATTR_TYAW,
    ATTR_U0,
    ATTR_YAW,
    CROWD_MODIFIER_NAME,
    CROWD_NODE_GROUP_PREFIX,
)

# Canonical modifier interface specification (name -> (socket_type, default, min, max)).
# All external datablock pointers sit strictly on modifier inputs (never hardcoded in node defaults).
CROWD_GN_INPUTS = (
    ("Actor Bank", "NodeSocketCollection", None, None, None),
    ("Cull Camera", "NodeSocketObject", None, None, None),
    ("Trajectory", "NodeSocketObject", None, None, None),
    ("Path", "NodeSocketObject", None, None, None),
    ("Focus", "NodeSocketObject", None, None, None),
    ("Motion Mode", "NodeSocketInt", 0, 0, 3),
    ("Start Frame", "NodeSocketFloat", 1.0, -100000.0, 100000.0),
    ("FPS", "NodeSocketFloat", 24.0, 1.0, 240.0),
    ("Frame Step", "NodeSocketFloat", 1.0, 1.0, 60.0),
    ("Traj Frames", "NodeSocketInt", 1, 1, 1000000),
    ("Agent Count", "NodeSocketInt", 1, 1, 100000),
    ("Bank Stride", "NodeSocketInt", 1, 1, 4096),
    ("Path End Mode", "NodeSocketInt", 0, 0, 1),
    ("March Axis", "NodeSocketVector", (0.0, 1.0, 0.0), None, None),
    ("Cull Viewport", "NodeSocketBool", True, None, None),
    ("Cull Render", "NodeSocketBool", False, None, None),
    ("Cull Distance", "NodeSocketFloat", 0.0, 0.0, 100000.0),
    ("Cull Frame", "NodeSocketBool", True, None, None),
    ("LOD Near", "NodeSocketFloat", 25.0, 0.0, 100000.0),
    ("LOD Far", "NodeSocketFloat", 65.0, 0.0, 100000.0),
    ("Viewport Display", "NodeSocketFloat", 1.0, 0.01, 1.0),
    ("Reach Radius", "NodeSocketFloat", 1.8, 0.1, 100.0),
    ("Has Focus", "NodeSocketBool", False, None, None),
    ("Has Camera", "NodeSocketBool", False, None, None),
    ("Shutter Bias", "NodeSocketFloat", 0.0, -0.5, 0.5),
)


class _GNBuilder:
    """Minimal builder compatible with ``scatter_nodes_cull.culled``."""

    def __init__(self, tree):
        self.tree = tree
        self.column = 0
        self.row = 0

    def next_column(self):
        self.column += 1
        self.row = 0

    def node(self, idname, inputs=None, **props):
        n = self.tree.nodes.new(idname)
        for k, v in props.items():
            setattr(n, k, v)
        n.location = (self.column * 220.0, -self.row * 140.0)
        self.row += 1
        for k, v in (inputs or {}).items():
            self.set(n, k, v)
        return n

    def socket(self, node, key, outputs=False):
        socks = node.outputs if outputs else node.inputs
        if isinstance(key, int):
            enabled = [s for s in socks if getattr(s, "enabled", True)]
            return enabled[key]
        enabled = [s for s in socks if s.name == key and getattr(s, "enabled", True)]
        return enabled[0] if enabled else socks[key]

    def set(self, node, key, value):
        tgt = self.socket(node, key)
        if isinstance(value, bpy.types.NodeSocket):
            self.tree.links.new(value, tgt)
        else:
            tgt.default_value = value

    def out(self, node, key=0):
        return self.socket(node, key, outputs=True)

    def math(self, operation, a, b=0.0, c=0.0, use_clamp=False):
        n = self.node("ShaderNodeMath", operation=operation, use_clamp=bool(use_clamp))
        shown = sum(1 for s in n.inputs if getattr(s, "enabled", True))
        for idx, val in enumerate((a, b, c)[:shown]):
            self.set(n, idx, val)
        return self.out(n)

    def vmath(self, operation, a, b=None, scale=None, output="Vector"):
        n = self.node("ShaderNodeVectorMath", operation=operation)
        self.set(n, 0, a)
        if b is not None:
            self.set(n, 1, b)
        if scale is not None:
            self.set(n, "Scale", scale)
        return self.out(n, output)

    def compare(self, operation, a, b, data_type="FLOAT"):
        return self.out(
            self.node("FunctionNodeCompare", {"A": a, "B": b}, data_type=data_type, operation=operation)
        )

    def boolean(self, operation, a, b=False):
        n = self.node("FunctionNodeBooleanMath", operation=operation)
        self.set(n, 0, a)
        if operation != "NOT":
            self.set(n, 1, b)
        return self.out(n)

    def switch(self, cond, false_val, true_val, input_type="FLOAT"):
        return self.out(
            self.node(
                "GeometryNodeSwitch",
                {"Switch": cond, "False": false_val, "True": true_val},
                input_type=input_type,
            )
        )

    def mix(self, factor, a, b, data_type="FLOAT"):
        n = self.node("ShaderNodeMix", data_type=data_type)
        self.set(n, "Factor", factor)
        self.set(n, "A", a)
        self.set(n, "B", b)
        return self.out(n, "Result")

    def named_attr(self, name, data_type):
        return self.out(
            self.node("GeometryNodeInputNamedAttribute", {"Name": name}, data_type=data_type),
            "Attribute",
        )

    def sample_index(self, geom, val, idx, data_type="FLOAT", domain="POINT"):
        return self.out(
            self.node(
                "GeometryNodeSampleIndex",
                {"Geometry": geom, "Value": val, "Index": idx},
                data_type=data_type,
                domain=domain,
            ),
            "Value",
        )


def build_crowd_node_group(name=CROWD_NODE_GROUP_PREFIX):
    """Build and verify a compiled C++ Blender 5.3 Crowd Studio Geometry Nodes tree."""
    tree = bpy.data.node_groups.new(name, "GeometryNodeTree")
    tree.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    tree.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    for sname, stype, default, lo, hi in CROWD_GN_INPUTS:
        sock = tree.interface.new_socket(sname, in_out="INPUT", socket_type=stype)
        if default is not None and hasattr(sock, "default_value"):
            sock.default_value = default
        if lo is not None and hasattr(sock, "min_value"):
            sock.min_value = lo
        if hi is not None and hasattr(sock, "max_value"):
            sock.max_value = hi

    t = _GNBuilder(tree)
    gi = t.node("NodeGroupInput")
    go = t.node("NodeGroupOutput")
    t.next_column()

    # 1. Time signals: continuous fractional t (root motion blur) & shutter-centered frame_rnd (constant pose across shutter)
    st = t.node("GeometryNodeInputSceneTime")
    frame = t.out(st, "Frame")
    start_f = t.out(gi, "Start Frame")
    fps = t.math("MAXIMUM", t.out(gi, "FPS"), 1.0)
    t_cont = t.math("DIVIDE", t.math("MAXIMUM", t.math("SUBTRACT", frame, start_f), 0.0), fps)
    frame_rnd = t.math("ROUND", t.math("ADD", frame, t.out(gi, "Shutter Bias")))
    t_pose = t.math("DIVIDE", t.math("MAXIMUM", t.math("SUBTRACT", frame_rnd, start_f), 0.0), fps)

    # Read host point attributes once (pos_rest is strictly for pre-SetPosition geometry evaluation)
    pos_rest = t.out(t.node("GeometryNodeInputPosition"))
    slot_i = t.named_attr(ATTR_SLOT, "INT")
    lane_i = t.named_attr(ATTR_LANE, "INT")
    lane_cyclic = t.named_attr(ATTR_LANE_CYCLIC, "BOOLEAN")
    u0 = t.named_attr(ATTR_U0, "FLOAT")
    lateral = t.named_attr(ATTR_LATERAL, "FLOAT")
    pace = t.named_attr(ATTR_PACE, "FLOAT")
    yaw_rest = t.named_attr(ATTR_YAW, "FLOAT")
    face_w = t.named_attr(ATTR_FACE, "FLOAT")
    phase = t.named_attr(ATTR_PHASE, "FLOAT")
    rate = t.named_attr(ATTR_RATE, "FLOAT")
    rest_rate = t.named_attr(ATTR_REST_RATE, "FLOAT")
    stride = t.named_attr(ATTR_STRIDE, "FLOAT")
    bank_i = t.named_attr(ATTR_BANK, "INT")
    poses_i = t.named_attr(ATTR_POSES, "INT")
    rest_bank_i = t.named_attr(ATTR_REST_BANK, "INT")
    rest_poses_i = t.named_attr(ATTR_REST_POSES, "INT")
    rot_delta = t.named_attr(ATTR_ROT, "FLOAT_VECTOR")
    scale_f = t.named_attr(ATTR_SCALE, "FLOAT")
    hidden_b = t.named_attr(ATTR_HIDDEN, "BOOLEAN")
    thin_f = t.named_attr(ATTR_THIN, "FLOAT")
    t.next_column()

    # 2. Motion Mode 0 (STATIC) & Mode 1 (LINEAR march)
    march_axis = t.vmath("NORMALIZE", t.out(gi, "March Axis"))
    p_lin = t.vmath("ADD", pos_rest, t.vmath("SCALE", march_axis, scale=t.math("MULTIPLY", pace, t_cont)))
    d_lin = t.math("MULTIPLY", pace, t_pose)
    r_lin = t.compare("LESS_THAN", pace, 0.05)

    # 3. Motion Mode 2 (PATH / SIDEWALK) — RELATIVE space so user curve transforms map into host space
    path_info = t.node("GeometryNodeObjectInfo", {"Object": t.out(gi, "Path")}, transform_space="RELATIVE")
    path_geo = t.out(path_info, "Geometry")
    sp_len_raw = t.out(t.node("GeometryNodeSplineLength"), "Length")
    sp_len = t.math("MAXIMUM", t.sample_index(path_geo, sp_len_raw, lane_i, data_type="FLOAT", domain="CURVE"), 0.01)
    raw_u = t.math("ADD", u0, t.math("DIVIDE", t.math("MULTIPLY", pace, t_cont), sp_len))
    is_stop = t.compare("EQUAL", t.out(gi, "Path End Mode"), 1, data_type="INT")
    u_wrap = t.math("FRACT", raw_u)
    u_stop = t.math("MINIMUM", t.math("MAXIMUM", raw_u, 0.0), 1.0)
    u_eff = t.switch(is_stop, u_wrap, u_stop, input_type="FLOAT")

    # Open-curve WRAP motion-blur streak guard: hide an agent on the exact frame its u wraps across integer boundary.
    t_wrap_a = t.math("DIVIDE", t.math("MAXIMUM", t.math("SUBTRACT", t.math("SUBTRACT", frame_rnd, 0.5), start_f), 0.0), fps)
    t_wrap_b = t.math("DIVIDE", t.math("MAXIMUM", t.math("SUBTRACT", t.math("ADD", frame_rnd, 0.5), start_f), 0.0), fps)
    ru_a = t.math("FLOOR", t.math("ADD", u0, t.math("DIVIDE", t.math("MULTIPLY", pace, t_wrap_a), sp_len)))
    ru_b = t.math("FLOOR", t.math("ADD", u0, t.math("DIVIDE", t.math("MULTIPLY", pace, t_wrap_b), sp_len)))
    wrap_cross = t.compare("NOT_EQUAL", ru_a, ru_b)

    sc = t.node(
        "GeometryNodeSampleCurve",
        {"Curves": path_geo, "Factor": u_eff, "Curve Index": lane_i},
        mode="FACTOR",
    )
    sc_pos = t.out(sc, "Position")
    sc_tan = t.out(sc, "Tangent")
    tan_xyz = t.node("ShaderNodeSeparateXYZ", {"Vector": sc_tan})
    tx, ty = t.out(tan_xyz, "X"), t.out(tan_xyz, "Y")
    right_raw = t.out(t.node("ShaderNodeCombineXYZ", {"X": ty, "Y": t.math("MULTIPLY", tx, -1.0), "Z": 0.0}))
    right_n = t.vmath("NORMALIZE", right_raw)
    p_path = t.vmath("ADD", sc_pos, t.vmath("SCALE", right_n, scale=lateral))
    # +Y forward yaw from tangent (tx, ty): yaw = atan2(-tx, ty)
    y_path = t.math("ARCTAN2", t.math("MULTIPLY", tx, -1.0), ty)
    raw_u_pose = t.math("ADD", u0, t.math("DIVIDE", t.math("MULTIPLY", pace, t_pose), sp_len))
    d_path_eff = t.switch(
        is_stop,
        t.math("MULTIPLY", pace, t_pose),
        t.math("MULTIPLY", t.math("MINIMUM", t.math("MAXIMUM", raw_u_pose, 0.0), 1.0), sp_len),
        input_type="FLOAT",
    )
    r_path = t.boolean("OR", t.compare("LESS_THAN", pace, 0.05), t.boolean("AND", is_stop, t.compare("GREATER_EQUAL", raw_u_pose, 0.999)))
    t.next_column()

    # 4. Motion Mode 3 (TRAJECTORY) — ORIGINAL space flat mesh read via raw Sample Index
    traj_info = t.node("GeometryNodeObjectInfo", {"Object": t.out(gi, "Trajectory")}, transform_space="ORIGINAL")
    traj_geo = t.out(traj_info, "Geometry")
    f_step = t.math("MAXIMUM", t.out(gi, "Frame Step"), 1.0)
    max_fi = t.math("MAXIMUM", t.math("SUBTRACT", t.out(gi, "Traj Frames"), 1.0), 0.0)
    f_rel = t.math("DIVIDE", t.math("SUBTRACT", frame, start_f), f_step)
    f_clamped = t.math("MINIMUM", t.math("MAXIMUM", f_rel, 0.0), max_fi)
    f0 = t.math("FLOOR", f_clamped)
    f1 = t.math("MINIMUM", t.math("ADD", f0, 1.0), max_fi)
    f_frac = t.math("SUBTRACT", f_clamped, f0)

    # Shutter-stable trajectory time derived strictly from frame_rnd so poses never flip mid-shutter even for frame_step > 1.
    f_rel_r = t.math("DIVIDE", t.math("SUBTRACT", frame_rnd, start_f), f_step)
    f_clamped_r = t.math("MINIMUM", t.math("MAXIMUM", f_rel_r, 0.0), max_fi)
    f0_r = t.math("FLOOR", f_clamped_r)
    f1_r = t.math("MINIMUM", t.math("ADD", f0_r, 1.0), max_fi)
    f_frac_r = t.math("SUBTRACT", f_clamped_r, f0_r)

    n_ag = t.out(gi, "Agent Count")
    idx0 = t.math("ADD", t.math("MULTIPLY", f0, n_ag), slot_i)
    idx1 = t.math("ADD", t.math("MULTIPLY", f1, n_ag), slot_i)
    idx0_r = t.math("ADD", t.math("MULTIPLY", f0_r, n_ag), slot_i)
    idx1_r = t.math("ADD", t.math("MULTIPLY", f1_r, n_ag), slot_i)

    traj_pos_attr = t.out(t.node("GeometryNodeInputPosition"))
    traj_yaw_attr = t.named_attr(ATTR_TYAW, "FLOAT")
    traj_dist_attr = t.named_attr(ATTR_TDIST, "FLOAT")
    traj_rest_attr = t.named_attr(ATTR_TREST, "FLOAT")

    tp0 = t.sample_index(traj_geo, traj_pos_attr, idx0, data_type="FLOAT_VECTOR", domain="POINT")
    tp1 = t.sample_index(traj_geo, traj_pos_attr, idx1, data_type="FLOAT_VECTOR", domain="POINT")
    p_traj = t.mix(f_frac, tp0, tp1, data_type="VECTOR")

    ty0 = t.sample_index(traj_geo, traj_yaw_attr, idx0, data_type="FLOAT", domain="POINT")
    ty1 = t.sample_index(traj_geo, traj_yaw_attr, idx1, data_type="FLOAT", domain="POINT")
    y_traj = t.mix(f_frac, ty0, ty1, data_type="FLOAT")

    td0 = t.sample_index(traj_geo, traj_dist_attr, idx0_r, data_type="FLOAT", domain="POINT")
    td1 = t.sample_index(traj_geo, traj_dist_attr, idx1_r, data_type="FLOAT", domain="POINT")
    d_traj = t.mix(f_frac_r, td0, td1, data_type="FLOAT")
    tr0 = t.sample_index(traj_geo, traj_rest_attr, idx0_r, data_type="FLOAT", domain="POINT")
    r_traj = t.compare("GREATER_THAN", tr0, 0.5)
    t.next_column()

    # 5. Select active motion channel (0=STATIC, 1=LINEAR, 2=PATH, 3=TRAJECTORY)
    mm = t.out(gi, "Motion Mode")
    is_static = t.compare("EQUAL", mm, 0, data_type="INT")
    is_lin = t.compare("EQUAL", mm, 1, data_type="INT")
    is_path = t.compare("EQUAL", mm, 2, data_type="INT")
    is_traj = t.compare("EQUAL", mm, 3, data_type="INT")

    p_01 = t.switch(is_lin, pos_rest, p_lin, input_type="VECTOR")
    p_012 = t.switch(is_path, p_01, p_path, input_type="VECTOR")
    p_final = t.switch(is_traj, p_012, p_traj, input_type="VECTOR")

    y_012 = t.switch(is_path, yaw_rest, y_path, input_type="FLOAT")
    y_motion = t.switch(is_traj, y_012, y_traj, input_type="FLOAT")

    d_01 = t.switch(is_lin, 0.0, d_lin, input_type="FLOAT")
    d_012 = t.switch(is_path, d_01, d_path_eff, input_type="FLOAT")
    d_final = t.switch(is_traj, d_012, d_traj, input_type="FLOAT")

    # STATIC (mm==0) is NOT resting so it plays its assigned clip/accent_clip!
    r_01 = t.switch(is_lin, False, r_lin, input_type="BOOLEAN")
    r_012 = t.switch(is_path, r_01, r_path, input_type="BOOLEAN")
    is_resting = t.switch(is_traj, r_012, r_traj, input_type="BOOLEAN")
    t.next_column()

    # Set Position BEFORE Focus/LOD/culling so every post-move field reads the true moved position once!
    moved_pts = t.out(t.node("GeometryNodeSetPosition", {"Geometry": t.out(gi, "Geometry"), "Position": p_final}))
    pos_moved = t.out(t.node("GeometryNodeInputPosition"))

    # 6. Focus Look-At mixing (RELATIVE space + post-move Position so moved hosts & marches stay exact)
    focus_info = t.node("GeometryNodeObjectInfo", {"Object": t.out(gi, "Focus")}, transform_space="RELATIVE")
    to_foc = t.vmath("SUBTRACT", t.out(focus_info, "Location"), pos_moved)
    foc_xyz = t.node("ShaderNodeSeparateXYZ", {"Vector": to_foc})
    fx, fy = t.out(foc_xyz, "X"), t.out(foc_xyz, "Y")
    yaw_focus = t.math("ARCTAN2", t.math("MULTIPLY", fx, -1.0), fy)
    dyaw = t.math("SUBTRACT", yaw_focus, y_motion)
    dyaw_wrap = t.math("ARCTAN2", t.math("SINE", dyaw), t.math("COSINE", dyaw))
    eff_face = t.switch(t.out(gi, "Has Focus"), 0.0, face_w, input_type="FLOAT")
    yaw_final = t.math("ADD", y_motion, t.math("MULTIPLY", dyaw_wrap, eff_face))

    # Combine yaw with per-instance Euler rotation delta override
    base_euler = t.out(t.node("ShaderNodeCombineXYZ", {"X": 0.0, "Y": 0.0, "Z": yaw_final}))
    final_rot = t.vmath("ADD", base_euler, rot_delta)
    t.next_column()

    # 7. Foot-contact stride-locked pose index + 3-tier distance LOD
    has_stride = t.compare("GREATER_THAN", stride, 0.001)
    is_moving = t.boolean("AND", t.boolean("NOT", is_resting), t.boolean("NOT", is_static))
    use_stride = t.boolean("AND", is_moving, has_stride)
    eff_bank = t.switch(is_resting, bank_i, rest_bank_i, input_type="INT")
    eff_poses = t.math("MAXIMUM", t.switch(is_resting, poses_i, rest_poses_i, input_type="INT"), 1.0)
    eff_rate = t.switch(is_resting, rate, rest_rate, input_type="FLOAT")
    cyc_stride = t.math("DIVIDE", d_final, t.math("MAXIMUM", stride, 0.01))
    cyc_rate = t.math("MULTIPLY", eff_rate, t_pose)
    cycle = t.math("ADD", phase, t.switch(use_stride, cyc_rate, cyc_stride, input_type="FLOAT"))
    pose_raw = t.math("FLOOR", t.math("MULTIPLY", t.math("FRACT", cycle), eff_poses))
    pose_clamped = t.math("MINIMUM", t.math("MAXIMUM", pose_raw, 0.0), t.math("SUBTRACT", eff_poses, 1.0))

    # Distance-based LOD (0 near, 1 mid, 2 far); RELATIVE camera + post-move Position so moved hosts stay exact
    cam_dist_info = t.node("GeometryNodeObjectInfo", {"Object": t.out(gi, "Cull Camera")}, transform_space="RELATIVE")
    cam_d = t.vmath("DISTANCE", pos_moved, t.out(cam_dist_info, "Location"), output="Value")
    lod_near = t.out(gi, "LOD Near")
    lod_far = t.out(gi, "LOD Far")
    gt_near = t.boolean("AND", t.compare("GREATER_THAN", lod_near, 0.0), t.compare("GREATER_THAN", cam_d, lod_near))
    gt_far = t.boolean("AND", t.compare("GREATER_THAN", lod_far, 0.0), t.compare("GREATER_THAN", cam_d, lod_far))
    lod_raw = t.math("ADD", t.switch(gt_near, 0.0, 1.0, input_type="FLOAT"), t.switch(gt_far, 0.0, 1.0, input_type="FLOAT"))
    lod_eff = t.switch(t.out(gi, "Has Camera"), 0.0, lod_raw, input_type="FLOAT")
    lod_base = t.math("MULTIPLY", lod_eff, t.out(gi, "Bank Stride"))
    inst_index = t.math("ADD", t.math("ADD", lod_base, eff_bank), pose_clamped)
    t.next_column()

    # 8. Visibility selection: not hidden AND not wrap-streaking AND not camera-culled AND SplitMix viewport thinning
    is_culled = scatter_nodes_cull.culled(t, gi, t.out(gi, "Reach Radius"))
    is_vp = t.out(t.node("GeometryNodeIsViewport"))
    vp_keep = t.boolean("OR", t.boolean("NOT", is_vp), t.compare("LESS_EQUAL", thin_f, t.out(gi, "Viewport Display")))
    hide_wrap = t.boolean(
        "AND",
        t.boolean("AND", is_path, t.boolean("NOT", is_stop)),
        t.boolean("AND", t.boolean("NOT", lane_cyclic), wrap_cross),
    )
    not_hidden = t.boolean("AND", t.boolean("NOT", hidden_b), t.boolean("NOT", hide_wrap))
    sel_vis = t.boolean("AND", not_hidden, t.boolean("AND", t.boolean("NOT", is_culled), vp_keep))

    # 9. Collection Info (Separate + Reset Children) -> Instance on Points (Pick Instance=True)
    bank_info = t.node(
        "GeometryNodeCollectionInfo",
        {"Collection": t.out(gi, "Actor Bank"), "Separate Children": True, "Reset Children": True},
        transform_space="ORIGINAL",
    )
    scale_vec = t.out(t.node("ShaderNodeCombineXYZ", {"X": scale_f, "Y": scale_f, "Z": scale_f}))
    iop = t.node(
        "GeometryNodeInstanceOnPoints",
        {
            "Points": moved_pts,
            "Selection": sel_vis,
            "Instance": t.out(bank_info, "Instances"),
            "Pick Instance": True,
            "Instance Index": inst_index,
            "Rotation": final_rot,
            "Scale": scale_vec,
        },
    )
    tree.links.new(t.out(iop, "Instances"), t.socket(go, "Geometry"))

    try:
        stamp_verified_tree(tree, source_kind=CROWD_GN_SOURCE)
        assert_crowd_tree_valid(tree, verify_tree_manifest)
    except Exception:
        if tree.name in bpy.data.node_groups:
            bpy.data.node_groups.remove(tree)
        raise
    return tree


def _socket_id_map(tree):
    return {
        it.name: it.identifier
        for it in tree.interface.items_tree
        if getattr(it, "item_type", "SOCKET") == "SOCKET" and getattr(it, "in_out", "") == "INPUT"
    }


def set_crowd_modifier_inputs(modifier, values):
    """Set typed Blender 5.3 Geometry Nodes modifier inputs by socket display name."""
    tree = modifier.node_group
    smap = _socket_id_map(tree)
    mod_inputs = getattr(getattr(modifier, "properties", None), "inputs", None)
    for name, val in values.items():
        sid = smap.get(name)
        if sid is None:
            continue
        if mod_inputs is not None and hasattr(mod_inputs, sid):
            entry = getattr(mod_inputs, sid)
            if isinstance(val, (tuple, list)) and len(val) == 3:
                entry.value = tuple(float(c) for c in val)
            else:
                entry.value = val
        else:
            modifier[sid] = val


def ensure_crowd_modifier(host_obj, group_name=None):
    """Attach or refresh the verified ``ANGELO_CROWD_SYSTEM`` modifier on ``host_obj``."""
    mod = host_obj.modifiers.get(CROWD_MODIFIER_NAME)
    if mod is not None and mod.type == "NODES" and mod.node_group is not None:
        ok, manifest, _detail = verify_tree_manifest(mod.node_group)
        if ok and manifest and manifest.get("source") == CROWD_GN_SOURCE:
            return mod
        old_ng = mod.node_group
        mod.node_group = build_crowd_node_group(group_name or f"{CROWD_NODE_GROUP_PREFIX}_{host_obj.name}")
        if old_ng is not None and old_ng.users == 0:
            bpy.data.node_groups.remove(old_ng)
        return mod
    if mod is not None:
        host_obj.modifiers.remove(mod)
    mod = host_obj.modifiers.new(CROWD_MODIFIER_NAME, "NODES")
    mod.node_group = build_crowd_node_group(group_name or f"{CROWD_NODE_GROUP_PREFIX}_{host_obj.name}")
    return mod
