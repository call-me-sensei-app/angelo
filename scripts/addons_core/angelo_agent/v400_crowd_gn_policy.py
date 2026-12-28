# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live Geometry Nodes structural policy and static vertex bound for Crowd Studio (v4.0.0)."""

from . import node_generic
from .refusal_codes import RefusalError

CROWD_GN_SOURCE = "crowd_studio"

# Only modifier-exposed sockets may feed Object Info / Collection Info nodes inside crowd trees.
CROWD_ALLOWED_OBJ_SOCKETS = frozenset({"Cull Camera", "Trajectory", "Path", "Focus"})
CROWD_ALLOWED_COL_SOCKETS = frozenset({"Actor Bank"})
MAX_CROWD_OBJ_INFO = 6
MAX_CROWD_COL_INFO = 1

# Strict node-type allowlist matching ONLY the nodes emitted by crowd_studio/nodes.py + scatter_nodes_cull.py.
# Any geometry generator (grids, primitives, duplicate elements, realize instances, repeat zones, groups) is refused.
CROWD_ALLOWED_NODES = frozenset({
    "NodeGroupInput",
    "NodeGroupOutput",
    "GeometryNodeInputSceneTime",
    "GeometryNodeInputPosition",
    "GeometryNodeInputID",
    "GeometryNodeInputNamedAttribute",
    "GeometryNodeIsViewport",
    "GeometryNodeCameraInfo",
    "GeometryNodeSplineLength",
    "GeometryNodeObjectInfo",
    "GeometryNodeCollectionInfo",
    "GeometryNodeSampleIndex",
    "GeometryNodeSampleCurve",
    "GeometryNodeSetPosition",
    "GeometryNodeSwitch",
    "GeometryNodeInstanceOnPoints",
    "ShaderNodeMath",
    "ShaderNodeVectorMath",
    "ShaderNodeMix",
    "ShaderNodeSeparateXYZ",
    "ShaderNodeCombineXYZ",
    "FunctionNodeCompare",
    "FunctionNodeBooleanMath",
    "FunctionNodeSeparateMatrix",
    "FunctionNodeCombineMatrix",
    "FunctionNodeMatrixMultiply",
    "FunctionNodeInvertMatrix",
    "FunctionNodeTransposeMatrix",
    "FunctionNodeTransformPoint",
    "FunctionNodeTransformDirection",
})


def _ptr(obj):
    return obj.as_pointer() if hasattr(obj, "as_pointer") else id(obj)


def _socket_links(sock, tree=None):
    sp = _ptr(sock)
    src = getattr(sock, "links", None) or [
        lk for lk in (getattr(tree, "links", ()) or ()) if _ptr(lk.to_socket) == sp
    ]
    return [lk for lk in src if getattr(lk, "is_valid", True) and not getattr(lk, "is_muted", False)]


def is_denied_crowd_node(node, tree):
    """Return True when ``node`` violates Crowd Studio's strict allowlist live-GN policy."""
    kind = str(getattr(node, "bl_idname", "") or "")
    if getattr(node, "node_tree", None) is not None or kind.startswith(node_generic.DENIED_PREFIXES):
        return True
    if kind not in CROWD_ALLOWED_NODES:
        return True
    if kind == "GeometryNodeObjectInfo":
        obj_sock = node_generic.find_socket(getattr(node, "inputs", ()), "Object")
        lks = _socket_links(obj_sock, tree) if obj_sock is not None else []
        return not (
            len(lks) == 1
            and getattr(lks[0].from_node, "bl_idname", "") == "NodeGroupInput"
            and getattr(lks[0].from_socket, "name", "") in CROWD_ALLOWED_OBJ_SOCKETS
        )
    if kind == "GeometryNodeCollectionInfo":
        col_sock = node_generic.find_socket(getattr(node, "inputs", ()), "Collection")
        lks = _socket_links(col_sock, tree) if col_sock is not None else []
        return not (
            len(lks) == 1
            and getattr(lks[0].from_node, "bl_idname", "") == "NodeGroupInput"
            and getattr(lks[0].from_socket, "name", "") in CROWD_ALLOWED_COL_SOCKETS
        )
    return False


def verify_crowd_tree_policy(tree, manifest):
    """Verify strict node allowlist, single Instance-on-Points output, and external-ref ceilings."""
    if not manifest or manifest.get("source") != CROWD_GN_SOURCE:
        return False, "wrong_source"
    obj_info_count = 0
    col_info_count = 0
    iop_nodes = []
    out_nodes = []
    for node in getattr(tree, "nodes", ()) or ():
        kind = str(getattr(node, "bl_idname", "") or "")
        if kind == "GeometryNodeObjectInfo":
            obj_info_count += 1
        elif kind == "GeometryNodeCollectionInfo":
            col_info_count += 1
        elif kind == "GeometryNodeInstanceOnPoints":
            iop_nodes.append(node)
        elif kind == "NodeGroupOutput":
            out_nodes.append(node)
        if is_denied_crowd_node(node, tree):
            return False, f"denied_node:{kind}"
    if obj_info_count > MAX_CROWD_OBJ_INFO:
        return False, "denied_node:GeometryNodeObjectInfo"
    if col_info_count > MAX_CROWD_COL_INFO:
        return False, "denied_node:GeometryNodeCollectionInfo"
    if len(iop_nodes) != 1:
        return False, f"invalid_instance_node_count:{len(iop_nodes)}"
    # Verify Group Output Geometry is driven directly by the single Instance on Points node.
    if out_nodes:
        geom_in = node_generic.find_socket(getattr(out_nodes[0], "inputs", ()), "Geometry")
        lks = _socket_links(geom_in, tree) if geom_in is not None else []
        if not (len(lks) == 1 and getattr(lks[0].from_node, "bl_idname", "") == "GeometryNodeInstanceOnPoints"):
            return False, "output_not_from_instance_on_points"
    return True, "ok"


def _has_enabled_downstream_modifier(obj, modifier):
    """Fail-closed check: returns True if any enabled modifier follows ``modifier`` or if ``modifier`` is not found."""
    mods = list(getattr(obj, "modifiers", ()) or ())
    target_name = str(getattr(modifier, "name", "") or "")
    seen = False
    for m in mods:
        if m == modifier or (target_name and getattr(m, "name", "") == target_name):
            seen = True
            continue
        if seen and (getattr(m, "show_viewport", True) or getattr(m, "show_render", True)):
            return True
    return not seen


def bound_crowd_live_gn(obj, modifier, input_count):
    """Static vertex bound for a verified ``crowd_studio`` modifier.

    Unrealized instances keep memory O(N) when the crowd modifier is last; any enabled
    downstream modifier may implicitly realize instances, so scale conservatively by
    the bank's largest pose vertex count and let ``MAX_EVALUATED_VERTICES`` refuse if unsafe.
    """
    n_agents = max(0, int(input_count))
    if not _has_enabled_downstream_modifier(obj, modifier):
        return n_agents
    max_pose_verts = int(obj.get("angelo_crowd_max_pose_verts", 0) or 0) if hasattr(obj, "get") else 0
    if max_pose_verts <= 0:
        max_pose_verts = 1024
    return n_agents * max_pose_verts


def assert_crowd_tree_valid(tree, verify_fn):
    """Raise RefusalError if a freshly built crowd GN tree fails manifest verification."""
    ok, _manifest, detail = verify_fn(tree)
    if not ok:
        raise RefusalError(
            f"CROWD_GN_VERIFICATION_FAILED ({detail}): Crowd Geometry Nodes tree failed structural verification",
            code="UNSUPPORTED",
        )
