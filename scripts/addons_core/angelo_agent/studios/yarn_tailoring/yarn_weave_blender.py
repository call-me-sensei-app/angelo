# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native Blender 5.3 Render-Time 3D Yarn Weave Geometry Nodes binder, material & operators.

Attaches a non-destructive owned companion yarn object (``{garment}_AngeloYarnWeave``) driven by
``GeometryNodeSampleUVSurface`` on the live simulated cloth mesh (zero Python frame handlers):
- Early viewport LOD culling BEFORE expensive ``SampleUVSurface`` evaluation;
- Normalized sampled surface normals + 3D tangent-frame micro-fuzz displacement (zero UV gutter jumps);
- True physical world-meter diameter in BOTH ``CURVES`` (``SetCurveRadius``) and Blender 5.3
  ``TUBE_MESH`` (``CurveToMesh.inputs["Scale"]``), invariant to non-unit / non-uniform / mirrored host scale;
- Backlit translucent micro-fuzz + Principled sheen shader identical across EEVEE Next and Cycles;
- Persistent per-garment ownership UIDs (never mutating or deleting unrelated or duplicated artwork),
  stamped ``v330_live_gn_registry`` manifests, and full atomic ``undo_journal`` rollback safety.
"""

import json
import uuid

import bpy
from mathutils import Matrix

from ... import card_scene, v330_live_gn_registry
from ...cloth_refit_ops import check_writable_targets
from ...display_text import Text, error_message
from ...ui_text import n_, rpt_
from .spec import (
    DEFAULT_YARN_MAX_POINTS,
    DEFAULT_YARN_SEED,
    YARN_ATTR_COLOR,
    YARN_ATTR_CRIMP,
    YARN_ATTR_FUZZ_OFF,
    YARN_ATTR_KIND,
    YARN_ATTR_LOD_KEEP,
    YARN_ATTR_RADIUS,
    YARN_ATTR_UV,
    YARN_COVERAGE_MODES,
    YARN_OWNER_ID_PROP,
    YARN_RENDER_MODES,
    YARN_WEAVE_MAT_PREFIX,
    YARN_WEAVE_META_PROP,
    YARN_WEAVE_MOD_NAME,
    YARN_WEAVE_NG_PREFIX,
    YARN_WEAVE_OBJ_SUFFIX,
    YARN_WEAVE_PATTERNS,
    YARN_WEAVE_PENDING_PROP,
    YARN_WEAVE_PRESETS,
)
from .yarn_weave import build_yarn_weave_geometry


def _resolve_uv_layer_name(mesh, requested=""):
    """Resolve UV map; reject explicitly requested missing UV layer rather than silently falling back."""
    if not mesh.uv_layers:
        return None
    req = str(requested or "").strip()
    if req:
        if req in mesh.uv_layers:
            return req
        avail = ", ".join(l.name for l in mesh.uv_layers)
        raise ValueError(f"Requested UV map {req!r} not found (available: {avail})")
    if "UVMap" in mesh.uv_layers:
        return "UVMap"
    if mesh.uv_layers.active is not None:
        return mesh.uv_layers.active.name
    return mesh.uv_layers[0].name


def _extract_mesh_uv_triangles(obj, uv_name):
    """Extract world-space vertices, triangle vertex indices, per-corner UVs & optional hem V coords."""
    import numpy as np

    mesh = obj.data
    mesh.calc_loop_triangles()
    n_v = len(mesh.vertices)
    n_t = len(mesh.loop_triangles)
    if n_v < 3 or n_t == 0:
        raise ValueError(f"Mesh {obj.name!r} has no triangles for 3D yarn weave")
    verts_local = np.empty(n_v * 3, dtype=np.float64)
    mesh.vertices.foreach_get("co", verts_local)
    verts_local = verts_local.reshape(n_v, 3)
    mw = np.asarray(obj.matrix_world, dtype=np.float64)
    verts_world = verts_local @ mw[:3, :3].T + mw[:3, 3]

    uv_layer = mesh.uv_layers.get(uv_name)
    if uv_layer is None:
        raise ValueError(f"UV map {uv_name!r} not found on {obj.name!r}")

    n_loops = len(mesh.loops)
    loop_uv = np.empty(n_loops * 2, dtype=np.float64)
    uv_layer.data.foreach_get("uv", loop_uv)
    loop_uv = loop_uv.reshape(n_loops, 2)

    tri_v = np.empty(n_t * 3, dtype=np.int32)
    tri_l = np.empty(n_t * 3, dtype=np.int32)
    mesh.loop_triangles.foreach_get("vertices", tri_v)
    mesh.loop_triangles.foreach_get("loops", tri_l)
    tri_v = tri_v.reshape(n_t, 3)
    tri_l = tri_l.reshape(n_t, 3)
    tri_uv = loop_uv[tri_l]

    # Infer hem UV V coordinates from angelo_hem vertex group when available.
    hem_v_coords = None
    hem_vg = obj.vertex_groups.get("angelo_hem")
    if hem_vg is not None:
        gid = hem_vg.index
        hem_set = {
            v.index for v in mesh.vertices
            if any(gr.group == gid and float(gr.weight) > 0.1 for gr in v.groups)
        }
        if hem_set:
            hv = [float(loop_uv[l_idx, 1]) for l_idx, lp in enumerate(mesh.loops) if lp.vertex_index in hem_set]
            if hv:
                hem_v_coords = np.asarray(hv, dtype=np.float64)

    return verts_world, tri_v, tri_uv, hem_v_coords


def _ensure_yarn_material(mat_name, owner_uid, pattern="TWILL_2_2", *, track_id=None):
    """Build or update an owned EEVEE Next = Cycles yarn shader with backlit micro-fuzz halo."""
    preset = YARN_WEAVE_PRESETS.get(str(pattern).upper(), YARN_WEAVE_PRESETS["TWILL_2_2"])
    mat = bpy.data.materials.get(mat_name)
    if mat is not None and (mat.library is not None or mat.get(YARN_OWNER_ID_PROP) != owner_uid):
        mat = None
    if mat is None:
        mat = bpy.data.materials.new(mat_name)
        mat[YARN_OWNER_ID_PROP] = owner_uid
        if track_id is not None:
            track_id(mat)
    mat.use_nodes = True
    nt = mat.node_tree
    if track_id is not None and nt is not None:
        track_id(nt)
    nt.nodes.clear()

    out = nt.nodes.new("ShaderNodeOutputMaterial")
    out.location = (920, 120)

    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.location = (220, 220)

    attr_col = nt.nodes.new("ShaderNodeAttribute")
    attr_col.attribute_name = YARN_ATTR_COLOR
    attr_col.location = (-360, 260)
    nt.links.new(attr_col.outputs["Color"], bsdf.inputs["Base Color"])

    if "Roughness" in bsdf.inputs:
        bsdf.inputs["Roughness"].default_value = float(preset["roughness"])
    if "Sheen Weight" in bsdf.inputs:
        bsdf.inputs["Sheen Weight"].default_value = float(preset["sheen"])
    if "Sheen Roughness" in bsdf.inputs:
        bsdf.inputs["Sheen Roughness"].default_value = 0.50
    if "Specular IOR Level" in bsdf.inputs:
        bsdf.inputs["Specular IOR Level"].default_value = 0.34 if str(pattern).upper() == "SATIN_4" else 0.22
    if "Subsurface Weight" in bsdf.inputs:
        bsdf.inputs["Subsurface Weight"].default_value = 0.08
    if "Subsurface Scale" in bsdf.inputs:
        bsdf.inputs["Subsurface Scale"].default_value = 0.002

    # Distinct backlit translucent rim halo on micro-fuzz fibers (angelo_yarn_kind == 2).
    attr_kind = nt.nodes.new("ShaderNodeAttribute")
    attr_kind.attribute_name = YARN_ATTR_KIND
    attr_kind.location = (-360, -140)

    n_is_fuzz = nt.nodes.new("ShaderNodeMath")
    n_is_fuzz.operation = "GREATER_THAN"
    n_is_fuzz.location = (-120, -140)
    n_is_fuzz.inputs[1].default_value = 1.5
    nt.links.new(attr_kind.outputs["Fac"], n_is_fuzz.inputs[0])

    n_lw = nt.nodes.new("ShaderNodeLayerWeight")
    n_lw.location = (-360, -320)
    n_lw.inputs["Blend"].default_value = 0.35

    n_rim = nt.nodes.new("ShaderNodeMath")
    n_rim.operation = "MULTIPLY"
    n_rim.use_clamp = True
    n_rim.location = (120, -200)
    nt.links.new(n_is_fuzz.outputs["Value"], n_rim.inputs[0])

    n_rim_boost = nt.nodes.new("ShaderNodeMath")
    n_rim_boost.operation = "ADD"
    n_rim_boost.use_clamp = True
    n_rim_boost.location = (-120, -320)
    n_rim_boost.inputs[1].default_value = 0.38
    nt.links.new(n_lw.outputs["Facing"], n_rim_boost.inputs[0])
    nt.links.new(n_rim_boost.outputs["Value"], n_rim.inputs[1])

    n_trans = nt.nodes.new("ShaderNodeBsdfTranslucent")
    n_trans.location = (220, -120)
    nt.links.new(attr_col.outputs["Color"], n_trans.inputs["Color"])

    n_mix = nt.nodes.new("ShaderNodeMixShader")
    n_mix.location = (620, 120)
    nt.links.new(n_rim.outputs["Value"], n_mix.inputs["Fac"])
    nt.links.new(bsdf.outputs["BSDF"], n_mix.inputs[1])
    nt.links.new(n_trans.outputs["BSDF"], n_mix.inputs[2])
    nt.links.new(n_mix.outputs["Shader"], out.inputs["Surface"])

    return mat


def _sock(sockets, name, stype=None):
    """Return the active/enabled socket matching ``name`` (and optional ``type``) on polymorphic GN nodes."""
    for s in sockets:
        if s.name == name and getattr(s, "enabled", True) and (stype is None or s.type == stype):
            return s
    for s in sockets:
        if s.name == name and (stype is None or s.type == stype):
            return s
    return sockets[name]


def _build_yarn_bind_node_group(
    ng_name,
    owner_uid,
    host_obj,
    uv_name,
    mat,
    *,
    render_mode="CURVES",
    tube_sides=6,
    surface_offset_m=0.00015,
    viewport_lod=True,
    track_id=None,
):
    """Build verified Blender 5.3 Geometry Nodes tree binding UV yarn polylines onto ``host_obj``."""
    ng = bpy.data.node_groups.new(ng_name, "GeometryNodeTree")
    ng[YARN_OWNER_ID_PROP] = owner_uid
    if track_id is not None:
        track_id(ng)

    ng.interface.new_socket(name="Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    ng.interface.new_socket(name="Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")

    n_in = ng.nodes.new("NodeGroupInput")
    n_in.location = (-1320, 140)
    n_out = ng.nodes.new("NodeGroupOutput")
    n_out.location = (1380, 140)

    geom_src = n_in.outputs["Geometry"]

    # 1. Early viewport-LOD decimation BEFORE expensive SampleUVSurface evaluation!
    if viewport_lod:
        n_is_vp = ng.nodes.new("GeometryNodeIsViewport")
        n_is_vp.location = (-1320, 380)
        n_lod_attr = ng.nodes.new("GeometryNodeInputNamedAttribute")
        n_lod_attr.location = (-1320, 260)
        n_lod_attr.data_type = "BOOLEAN"
        n_lod_attr.inputs["Name"].default_value = YARN_ATTR_LOD_KEEP

        n_not_keep = ng.nodes.new("FunctionNodeBooleanMath")
        n_not_keep.operation = "NOT"
        n_not_keep.location = (-1100, 260)
        ng.links.new(_sock(n_lod_attr.outputs, "Attribute", "BOOLEAN"), n_not_keep.inputs[0])

        n_vp_drop = ng.nodes.new("FunctionNodeBooleanMath")
        n_vp_drop.operation = "AND"
        n_vp_drop.location = (-920, 320)
        ng.links.new(n_is_vp.outputs["Is Viewport"], n_vp_drop.inputs[0])
        ng.links.new(n_not_keep.outputs["Boolean"], n_vp_drop.inputs[1])

        n_vp_del = ng.nodes.new("GeometryNodeDeleteGeometry")
        n_vp_del.domain = "POINT"
        n_vp_del.location = (-920, 140)
        ng.links.new(geom_src, n_vp_del.inputs["Geometry"])
        ng.links.new(n_vp_drop.outputs["Boolean"], n_vp_del.inputs["Selection"])
        geom_src = n_vp_del.outputs["Geometry"]

    # 2. Convert polyline mesh to native Blender CURVES (preserving all POINT attributes).
    n_m2c = ng.nodes.new("GeometryNodeMeshToCurve")
    n_m2c.location = (-720, 140)
    ng.links.new(geom_src, n_m2c.inputs["Mesh"])

    # 3. Read evaluated animated cloth mesh in yarn_obj's unit-scale metric space.
    n_info = ng.nodes.new("GeometryNodeObjectInfo")
    n_info.location = (-720, -240)
    n_info.transform_space = "RELATIVE"
    n_info.inputs["Object"].default_value = host_obj

    n_uv_map = ng.nodes.new("GeometryNodeInputNamedAttribute")
    n_uv_map.location = (-720, -440)
    n_uv_map.data_type = "FLOAT_VECTOR"
    n_uv_map.inputs["Name"].default_value = str(uv_name)

    n_yarn_uv = ng.nodes.new("GeometryNodeInputNamedAttribute")
    n_yarn_uv.location = (-720, -580)
    n_yarn_uv.data_type = "FLOAT_VECTOR"
    n_yarn_uv.inputs["Name"].default_value = YARN_ATTR_UV

    n_pos_in = ng.nodes.new("GeometryNodeInputPosition")
    n_pos_in.location = (-720, -60)
    n_nrm_in = ng.nodes.new("GeometryNodeInputNormal")
    n_nrm_in.location = (-720, -140)

    n_samp_pos = ng.nodes.new("GeometryNodeSampleUVSurface")
    n_samp_pos.location = (-440, -140)
    n_samp_pos.data_type = "FLOAT_VECTOR"
    ng.links.new(n_info.outputs["Geometry"], n_samp_pos.inputs["Mesh"])
    ng.links.new(n_pos_in.outputs["Position"], _sock(n_samp_pos.inputs, "Value", "VECTOR"))
    ng.links.new(_sock(n_uv_map.outputs, "Attribute", "VECTOR"), n_samp_pos.inputs["UV Map"])
    ng.links.new(_sock(n_yarn_uv.outputs, "Attribute", "VECTOR"), n_samp_pos.inputs["Sample UV"])

    n_samp_nrm = ng.nodes.new("GeometryNodeSampleUVSurface")
    n_samp_nrm.location = (-440, -420)
    n_samp_nrm.data_type = "FLOAT_VECTOR"
    ng.links.new(n_info.outputs["Geometry"], n_samp_nrm.inputs["Mesh"])
    ng.links.new(n_nrm_in.outputs["Normal"], _sock(n_samp_nrm.inputs, "Value", "VECTOR"))
    ng.links.new(_sock(n_uv_map.outputs, "Attribute", "VECTOR"), n_samp_nrm.inputs["UV Map"])
    ng.links.new(_sock(n_yarn_uv.outputs, "Attribute", "VECTOR"), n_samp_nrm.inputs["Sample UV"])

    # Normalize sampled normal so opposing normals along hairpin pleat creases never shrink crimp!
    n_nrm_norm = ng.nodes.new("ShaderNodeVectorMath")
    n_nrm_norm.operation = "NORMALIZE"
    n_nrm_norm.location = (-240, -420)
    ng.links.new(_sock(n_samp_nrm.outputs, "Value", "VECTOR"), n_nrm_norm.inputs[0])

    # 4. Offset along normalized surface normal by (angelo_yarn_crimp + surface_offset_m).
    n_crimp = ng.nodes.new("GeometryNodeInputNamedAttribute")
    n_crimp.location = (-440, -680)
    n_crimp.data_type = "FLOAT"
    n_crimp.inputs["Name"].default_value = YARN_ATTR_CRIMP

    n_fuzz_attr = ng.nodes.new("GeometryNodeInputNamedAttribute")
    n_fuzz_attr.location = (-440, -840)
    n_fuzz_attr.data_type = "FLOAT_VECTOR"
    n_fuzz_attr.inputs["Name"].default_value = YARN_ATTR_FUZZ_OFF

    n_fuzz_sep = ng.nodes.new("ShaderNodeSeparateXYZ")
    n_fuzz_sep.location = (-220, -840)
    ng.links.new(_sock(n_fuzz_attr.outputs, "Attribute", "VECTOR"), n_fuzz_sep.inputs["Vector"])

    n_add_off = ng.nodes.new("ShaderNodeMath")
    n_add_off.operation = "ADD"
    n_add_off.location = (-220, -640)
    n_add_off.inputs[1].default_value = float(surface_offset_m)
    ng.links.new(_sock(n_crimp.outputs, "Attribute", "VALUE"), n_add_off.inputs[0])

    n_tot_nrm_off = ng.nodes.new("ShaderNodeMath")
    n_tot_nrm_off.operation = "ADD"
    n_tot_nrm_off.location = (-40, -640)
    ng.links.new(n_add_off.outputs["Value"], n_tot_nrm_off.inputs[0])
    ng.links.new(n_fuzz_sep.outputs["Z"], n_tot_nrm_off.inputs[1])

    n_scale_nrm = ng.nodes.new("ShaderNodeVectorMath")
    n_scale_nrm.operation = "SCALE"
    n_scale_nrm.location = (140, -420)
    ng.links.new(n_nrm_norm.outputs["Vector"], n_scale_nrm.inputs[0])
    ng.links.new(n_tot_nrm_off.outputs["Value"], n_scale_nrm.inputs["Scale"])

    # Orthonormal surface tangent frame (T, B) for 3D micro-fuzz displacement (zero UV gutter jump).
    n_sep_n = ng.nodes.new("ShaderNodeSeparateXYZ")
    n_sep_n.location = (-220, -980)
    ng.links.new(n_nrm_norm.outputs["Vector"], n_sep_n.inputs["Vector"])

    n_abs_nz = ng.nodes.new("ShaderNodeMath")
    n_abs_nz.operation = "ABSOLUTE"
    n_abs_nz.location = (-40, -980)
    ng.links.new(n_sep_n.outputs["Z"], n_abs_nz.inputs[0])

    n_is_pole = ng.nodes.new("ShaderNodeMath")
    n_is_pole.operation = "GREATER_THAN"
    n_is_pole.location = (120, -980)
    n_is_pole.inputs[1].default_value = 0.96
    ng.links.new(n_abs_nz.outputs["Value"], n_is_pole.inputs[0])

    n_up_sw = ng.nodes.new("GeometryNodeSwitch")
    n_up_sw.input_type = "VECTOR"
    n_up_sw.location = (280, -980)
    n_up_sw.inputs["False"].default_value = (0.0, 0.0, 1.0)
    n_up_sw.inputs["True"].default_value = (1.0, 0.0, 0.0)
    ng.links.new(n_is_pole.outputs["Value"], n_up_sw.inputs["Switch"])

    n_cross_t = ng.nodes.new("ShaderNodeVectorMath")
    n_cross_t.operation = "CROSS_PRODUCT"
    n_cross_t.location = (440, -880)
    ng.links.new(n_nrm_norm.outputs["Vector"], n_cross_t.inputs[0])
    ng.links.new(n_up_sw.outputs["Output"], n_cross_t.inputs[1])

    n_tan_t = ng.nodes.new("ShaderNodeVectorMath")
    n_tan_t.operation = "NORMALIZE"
    n_tan_t.location = (600, -880)
    ng.links.new(n_cross_t.outputs["Vector"], n_tan_t.inputs[0])

    n_bitan_b = ng.nodes.new("ShaderNodeVectorMath")
    n_bitan_b.operation = "CROSS_PRODUCT"
    n_bitan_b.location = (600, -1040)
    ng.links.new(n_nrm_norm.outputs["Vector"], n_bitan_b.inputs[0])
    ng.links.new(n_tan_t.outputs["Vector"], n_bitan_b.inputs[1])

    n_scale_t = ng.nodes.new("ShaderNodeVectorMath")
    n_scale_t.operation = "SCALE"
    n_scale_t.location = (760, -820)
    ng.links.new(n_tan_t.outputs["Vector"], n_scale_t.inputs[0])
    ng.links.new(n_fuzz_sep.outputs["X"], n_scale_t.inputs["Scale"])

    n_scale_b = ng.nodes.new("ShaderNodeVectorMath")
    n_scale_b.operation = "SCALE"
    n_scale_b.location = (760, -980)
    ng.links.new(n_bitan_b.outputs["Vector"], n_scale_b.inputs[0])
    ng.links.new(n_fuzz_sep.outputs["Y"], n_scale_b.inputs["Scale"])

    n_tan_sum = ng.nodes.new("ShaderNodeVectorMath")
    n_tan_sum.operation = "ADD"
    n_tan_sum.location = (920, -880)
    ng.links.new(n_scale_t.outputs["Vector"], n_tan_sum.inputs[0])
    ng.links.new(n_scale_b.outputs["Vector"], n_tan_sum.inputs[1])

    n_pos_nrm = ng.nodes.new("ShaderNodeVectorMath")
    n_pos_nrm.operation = "ADD"
    n_pos_nrm.location = (320, -240)
    ng.links.new(_sock(n_samp_pos.outputs, "Value", "VECTOR"), n_pos_nrm.inputs[0])
    ng.links.new(n_scale_nrm.outputs["Vector"], n_pos_nrm.inputs[1])

    n_final_pos = ng.nodes.new("ShaderNodeVectorMath")
    n_final_pos.operation = "ADD"
    n_final_pos.location = (520, -240)
    ng.links.new(n_pos_nrm.outputs["Vector"], n_final_pos.inputs[0])
    ng.links.new(n_tan_sum.outputs["Vector"], n_final_pos.inputs[1])

    # 5. Trim out-of-UV points (NOT Is Valid) after SetPosition.
    n_not_valid = ng.nodes.new("FunctionNodeBooleanMath")
    n_not_valid.operation = "NOT"
    n_not_valid.location = (180, -40)
    ng.links.new(n_samp_pos.outputs["Is Valid"], n_not_valid.inputs[0])

    n_set_pos = ng.nodes.new("GeometryNodeSetPosition")
    n_set_pos.location = (400, 140)
    ng.links.new(n_m2c.outputs["Curve"], n_set_pos.inputs["Geometry"])
    ng.links.new(n_final_pos.outputs["Vector"], n_set_pos.inputs["Position"])

    n_del = ng.nodes.new("GeometryNodeDeleteGeometry")
    n_del.domain = "POINT"
    n_del.location = (580, 140)
    ng.links.new(n_set_pos.outputs["Geometry"], n_del.inputs["Geometry"])
    ng.links.new(n_not_valid.outputs["Boolean"], n_del.inputs["Selection"])

    # 6. Apply physically calibrated per-point yarn radius (both CURVES radius AND Blender 5.3 CurveToMesh Scale!).
    n_rad_attr = ng.nodes.new("GeometryNodeInputNamedAttribute")
    n_rad_attr.location = (580, -140)
    n_rad_attr.data_type = "FLOAT"
    n_rad_attr.inputs["Name"].default_value = YARN_ATTR_RADIUS
    rad_out = _sock(n_rad_attr.outputs, "Attribute", "VALUE")

    n_set_rad = ng.nodes.new("GeometryNodeSetCurveRadius")
    n_set_rad.location = (780, 140)
    ng.links.new(n_del.outputs["Geometry"], n_set_rad.inputs["Curve"])
    ng.links.new(rad_out, n_set_rad.inputs["Radius"])

    rmode = str(render_mode or "CURVES").strip().upper()
    tsides = max(3, min(12, int(tube_sides or 6)))
    geom_out = n_set_rad.outputs["Curve"]
    if rmode == "TUBE_MESH":
        n_prof = ng.nodes.new("GeometryNodeCurvePrimitiveCircle")
        n_prof.location = (780, -140)
        n_prof.inputs["Resolution"].default_value = tsides
        n_prof.inputs["Radius"].default_value = 1.0
        n_c2m = ng.nodes.new("GeometryNodeCurveToMesh")
        n_c2m.location = (980, 140)
        n_c2m.inputs["Fill Caps"].default_value = False
        ng.links.new(geom_out, n_c2m.inputs["Curve"])
        ng.links.new(n_prof.outputs["Curve"], n_c2m.inputs["Profile Curve"])
        # CRITICAL Blender 5.3 fix: CurveToMesh sweeps using its Scale field (default 1.0), NOT SetCurveRadius!
        if "Scale" in n_c2m.inputs:
            ng.links.new(rad_out, _sock(n_c2m.inputs, "Scale", "VALUE"))
        geom_out = n_c2m.outputs["Mesh"]

    n_set_mat = ng.nodes.new("GeometryNodeSetMaterial")
    n_set_mat.location = (1180, 140)
    n_set_mat.inputs["Material"].default_value = mat
    ng.links.new(geom_out, n_set_mat.inputs["Geometry"])
    ng.links.new(n_set_mat.outputs["Geometry"], n_out.inputs["Geometry"])

    # Stamp structural manifest so downstream staged programs pass v330_live_gn_registry verification.
    ng["angelo_yarn_bound_mult"] = tsides if rmode == "TUBE_MESH" else 1
    v330_live_gn_registry.stamp_verified_tree(ng, source_kind="yarn_weave")
    return ng


def _companion_targets_host(cand, host_obj):
    """True when ``cand`` is a local writable Angelo yarn companion bound specifically to ``host_obj``."""
    if cand is None or host_obj is None or cand.library is not None or cand.type != "MESH":
        return False
    mod = cand.modifiers.get(YARN_WEAVE_MOD_NAME)
    if mod is None or mod.type != "NODES" or mod.node_group is None:
        return False
    for node in mod.node_group.nodes:
        if node.bl_idname == "GeometryNodeObjectInfo":
            sock = node.inputs.get("Object")
            if sock is not None and sock.default_value == host_obj:
                return True
    return False


def _find_owned_companion_yarn_object(host_obj, scene=None):
    """Locate ONLY a verified owned ``{host}_AngeloYarnWeave`` companion bound to ``host_obj`` in ``scene``."""
    if host_obj is None or getattr(host_obj, "data", None) is None:
        return None
    owner_uid = str(host_obj.data.get(YARN_OWNER_ID_PROP) or "").strip()
    if not owner_uid:
        return None

    pool = list(scene.objects) if scene is not None else list(bpy.data.objects)
    # 1. Exact owner_uid + host ObjectInfo binding match in target scene.
    for cand in pool:
        if cand is None or cand == host_obj:
            continue
        if str(cand.get(YARN_OWNER_ID_PROP) or "") != owner_uid:
            continue
        if _companion_targets_host(cand, host_obj):
            return cand
    return None


def _ensure_host_owner_uid(host_obj, scene=None):
    """Return a unique owner_uid for ``host_obj``, regenerating on duplicated meshes so siblings never collide."""
    existing = str(host_obj.data.get(YARN_OWNER_ID_PROP) or "").strip()
    if existing:
        # Check if any OTHER object in bpy.data owns a companion with this UID pointing elsewhere (e.g. Shift+D copy).
        conflict = False
        for cand in bpy.data.objects:
            if cand != host_obj and str(cand.get(YARN_OWNER_ID_PROP) or "") == existing:
                if not _companion_targets_host(cand, host_obj):
                    conflict = True
                    break
        if not conflict:
            return existing
    fresh = uuid.uuid4().hex[:12]
    host_obj.data[YARN_OWNER_ID_PROP] = fresh
    return fresh


def _remove_owned_datablocks(mesh=None, ng=None, mats=(), owner_uid=""):
    if mesh is not None and mesh.library is None and mesh.users == 0:
        if not owner_uid or str(mesh.get(YARN_OWNER_ID_PROP) or "") == owner_uid:
            bpy.data.meshes.remove(mesh)
    if ng is not None and ng.library is None and ng.name.startswith(YARN_WEAVE_NG_PREFIX) and ng.users == 0:
        if not owner_uid or str(ng.get(YARN_OWNER_ID_PROP) or "") == owner_uid:
            bpy.data.node_groups.remove(ng)
    for mat in mats:
        if mat is not None and mat.library is None and mat.name.startswith(YARN_WEAVE_MAT_PREFIX) and mat.users == 0:
            if not owner_uid or str(mat.get(YARN_OWNER_ID_PROP) or "") == owner_uid:
                bpy.data.materials.remove(mat)


def _read_saved_weave_config(host_obj):
    raw = host_obj.data.get(YARN_WEAVE_META_PROP) if (host_obj is not None and getattr(host_obj, "data", None) is not None) else None
    if not raw:
        return None
    try:
        meta = json.loads(str(raw))
        cfg = meta.get("config")
        return dict(cfg) if isinstance(cfg, dict) else None
    except (ValueError, TypeError):
        return None


def remove_yarn_weave_from_object(host_obj, scene=None):
    """Losslessly remove ONLY the verified owned companion 3D yarn weave object & owned datablocks."""
    removed_obj = ""
    owner_uid = str(host_obj.data.get(YARN_OWNER_ID_PROP) or "").strip() if (host_obj is not None and getattr(host_obj, "data", None) is not None) else ""
    yarn_obj = _find_owned_companion_yarn_object(host_obj, scene=scene)
    if yarn_obj is not None:
        check_writable_targets([yarn_obj])
        removed_obj = yarn_obj.name
        m = yarn_obj.modifiers.get(YARN_WEAVE_MOD_NAME)
        ng = getattr(m, "node_group", None) if (m is not None and m.type == "NODES") else None
        if m is not None and m.type == "NODES":
            m.node_group = None
        mesh = yarn_obj.data
        mats = list(mesh.materials) if (mesh is not None and hasattr(mesh, "materials")) else []
        if scene is not None and yarn_obj.users > 1:
            # Shared across multiple scenes: unlink only from this scene, never destroy globally!
            for col in list(yarn_obj.users_collection):
                if col == scene.collection or col.name in scene.collection.children_recursive:
                    col.objects.unlink(yarn_obj)
        else:
            bpy.data.objects.remove(yarn_obj, do_unlink=True)
            _remove_owned_datablocks(mesh=mesh, ng=ng, mats=mats, owner_uid=owner_uid)

    if host_obj is not None and getattr(host_obj, "data", None) is not None:
        for key in (YARN_WEAVE_META_PROP, YARN_WEAVE_PENDING_PROP):
            if key in host_obj.data:
                del host_obj.data[key]
    return {"host_object": host_obj.name if host_obj else "", "removed": bool(removed_obj), "removed_object": removed_obj}


def inspect_yarn_weave(host_obj, scene=None):
    """Read-only inspection of installed or staged-pending 3D yarn weave state and cloth UV readiness."""
    if host_obj is None or getattr(host_obj, "type", "") != "MESH" or host_obj.data is None:
        return {"installed": False, "uv_ready": False}
    uv_name = _resolve_uv_layer_name(host_obj.data)
    yarn_obj = _find_owned_companion_yarn_object(host_obj, scene=scene)
    meta = {}
    raw = host_obj.data.get(YARN_WEAVE_META_PROP)
    if raw:
        try:
            meta = json.loads(str(raw))
        except (ValueError, TypeError):
            meta = {}
    pending_raw = host_obj.data.get(YARN_WEAVE_PENDING_PROP)
    pending_state = None
    if pending_raw:
        try:
            pcfg = json.loads(str(pending_raw))
            pending_state = "REMOVE" if pcfg.get("_remove") else "INSTALL"
        except (ValueError, TypeError):
            pending_state = "INVALID"
    installed = bool(yarn_obj is not None and YARN_WEAVE_MOD_NAME in yarn_obj.modifiers)
    if pending_state == "REMOVE":
        installed = False
    hair_type = ""
    if scene is not None and getattr(scene, "render", None) is not None:
        hair_type = str(getattr(scene.render, "hair_type", "") or "")
    return {
        "host_object": host_obj.name,
        "installed": installed,
        "pending_commit": pending_state,
        "yarn_object": yarn_obj.name if yarn_obj is not None else meta.get("yarn_object", ""),
        "uv_ready": bool(uv_name),
        "uv_map": uv_name or "",
        "scene_hair_type": hair_type,
        "available_patterns": list(YARN_WEAVE_PATTERNS),
        "coverage_modes": list(YARN_COVERAGE_MODES),
        "render_modes": list(YARN_RENDER_MODES),
        "meta": meta,
    }


def _populate_yarn_polyline_mesh(mesh, built):
    """Write compiled UV yarn polylines and point attributes into ``mesh`` via fast ``foreach_set``."""
    import numpy as np

    uv_pts = built["uv_points"]
    edges = built["edges"]
    n_p = len(uv_pts)
    n_e = len(edges)

    mesh.clear_geometry()
    mesh.vertices.add(n_p)
    co3 = np.zeros((n_p, 3), dtype=np.float32)
    co3[:, 0] = uv_pts[:, 0]
    co3[:, 1] = uv_pts[:, 1]
    mesh.vertices.foreach_set("co", co3.ravel())

    mesh.edges.add(n_e)
    mesh.edges.foreach_set("vertices", edges.astype(np.int32).ravel())
    mesh.update()

    for aname in (
        YARN_ATTR_UV, YARN_ATTR_CRIMP, YARN_ATTR_RADIUS, YARN_ATTR_COLOR,
        YARN_ATTR_LOD_KEEP, YARN_ATTR_KIND, YARN_ATTR_FUZZ_OFF,
    ):
        ex = mesh.attributes.get(aname)
        if ex is not None:
            mesh.attributes.remove(ex)

    a_uv = mesh.attributes.new(name=YARN_ATTR_UV, type="FLOAT_VECTOR", domain="POINT")
    a_uv.data.foreach_set("vector", co3.ravel())

    a_cr = mesh.attributes.new(name=YARN_ATTR_CRIMP, type="FLOAT", domain="POINT")
    a_cr.data.foreach_set("value", built["crimp_m"].astype(np.float32).ravel())

    a_rad = mesh.attributes.new(name=YARN_ATTR_RADIUS, type="FLOAT", domain="POINT")
    a_rad.data.foreach_set("value", built["radius_m"].astype(np.float32).ravel())

    a_col = mesh.attributes.new(name=YARN_ATTR_COLOR, type="FLOAT_COLOR", domain="POINT")
    a_col.data.foreach_set("color", built["color_rgba"].astype(np.float32).ravel())

    a_lod = mesh.attributes.new(name=YARN_ATTR_LOD_KEEP, type="BOOLEAN", domain="POINT")
    a_lod.data.foreach_set("value", built["lod_keep"].astype(bool).ravel())

    a_kind = mesh.attributes.new(name=YARN_ATTR_KIND, type="INT", domain="POINT")
    a_kind.data.foreach_set("value", built["yarn_kind"].astype(np.int32).ravel())

    a_foff = mesh.attributes.new(name=YARN_ATTR_FUZZ_OFF, type="FLOAT_VECTOR", domain="POINT")
    a_foff.data.foreach_set("vector", built["fuzz_off_m"].astype(np.float32).ravel())


def _bind_companion_rigid_metric_parent(yarn_obj, host_obj):
    """Parent ``yarn_obj`` to ``host_obj`` with rigid unit-scale world matrix (immune to host scale/shear)."""
    loc, rot, _scale = host_obj.matrix_world.decompose()
    rigid_world = Matrix.Translation(loc) @ rot.to_matrix().to_4x4()
    yarn_obj.parent = host_obj
    yarn_obj.matrix_parent_inverse = host_obj.matrix_world.inverted_safe() @ rigid_world
    yarn_obj.location = (0.0, 0.0, 0.0)
    yarn_obj.rotation_euler = (0.0, 0.0, 0.0)
    yarn_obj.scale = (1.0, 1.0, 1.0)


def attach_yarn_weave_to_object(
    host_obj,
    scene,
    *,
    weave_pattern="TWILL_2_2",
    warp_spacing_mm=None,
    weft_spacing_mm=None,
    yarn_radius_mm=None,
    crimp_mm=None,
    ply_twist=0.25,
    slub_variation=0.12,
    coverage="FULL",
    roi_uv_center=None,
    roi_size_mm=80.0,
    warp_color=(0.07, 0.10, 0.22, 1.0),
    weft_color=(0.09, 0.12, 0.26, 1.0),
    hem_stripes=0,
    stripe_width_mm=8.0,
    stripe_offset_mm=18.0,
    stripe_color=(0.94, 0.94, 0.96, 1.0),
    plaid_pitch_mm=0.0,
    fuzz_density=0.0,
    fuzz_length_mm=1.2,
    render_mode="CURVES",
    tube_sides=6,
    viewport_preview_stride=2,
    max_points=DEFAULT_YARN_MAX_POINTS,
    uv_map="",
    seed=DEFAULT_YARN_SEED,
    track_id=None,
    defer_to_commit=False,
    public_host_name="",
):
    """Build or update an owned render-time live-bound 3D Yarn Weave companion object for ``host_obj``."""
    if host_obj is None or host_obj.type != "MESH" or host_obj.data is None:
        raise ValueError("3D Yarn Weave requires a valid MESH garment object")
    uv_name = _resolve_uv_layer_name(host_obj.data, requested=uv_map)
    if not uv_name:
        raise ValueError(f"Mesh {host_obj.name!r} has no UV map; create metric UVs first")

    rmode = str(render_mode or "CURVES").strip().upper()
    if rmode not in YARN_RENDER_MODES:
        raise ValueError(f"Unknown render_mode {render_mode!r}; expected one of {', '.join(YARN_RENDER_MODES)}")

    verts_w, tri_v, tri_uv, hem_v_coords = _extract_mesh_uv_triangles(host_obj, uv_name)
    built = build_yarn_weave_geometry(
        verts_w, tri_v, tri_uv,
        weave_pattern=weave_pattern,
        warp_spacing_mm=warp_spacing_mm,
        weft_spacing_mm=weft_spacing_mm,
        yarn_radius_mm=yarn_radius_mm,
        crimp_mm=crimp_mm,
        ply_twist=ply_twist,
        slub_variation=slub_variation,
        coverage=coverage,
        roi_uv_center=roi_uv_center,
        roi_size_mm=roi_size_mm,
        warp_color=warp_color,
        weft_color=weft_color,
        hem_stripes=hem_stripes,
        stripe_width_mm=stripe_width_mm,
        stripe_offset_mm=stripe_offset_mm,
        stripe_color=stripe_color,
        hem_v_coords=hem_v_coords,
        plaid_pitch_mm=plaid_pitch_mm,
        fuzz_density=fuzz_density,
        fuzz_length_mm=fuzz_length_mm,
        render_mode=rmode,
        tube_sides=tube_sides,
        viewport_preview_stride=viewport_preview_stride,
        max_points=max_points,
        seed=seed,
    )

    cfg = {
        "weave_pattern": built["stats"]["weave_pattern"],
        "warp_spacing_mm": warp_spacing_mm,
        "weft_spacing_mm": weft_spacing_mm,
        "yarn_radius_mm": yarn_radius_mm,
        "crimp_mm": crimp_mm,
        "ply_twist": float(ply_twist),
        "slub_variation": float(slub_variation),
        "coverage": built["stats"]["coverage"],
        "roi_uv_center": list(roi_uv_center) if roi_uv_center is not None else None,
        "roi_size_mm": float(roi_size_mm),
        "warp_color": [float(c) for c in warp_color[:4]],
        "weft_color": [float(c) for c in weft_color[:4]],
        "hem_stripes": int(hem_stripes or 0),
        "stripe_width_mm": float(stripe_width_mm),
        "stripe_offset_mm": float(stripe_offset_mm),
        "stripe_color": [float(c) for c in stripe_color[:4]],
        "plaid_pitch_mm": float(plaid_pitch_mm or 0.0),
        "fuzz_density": float(fuzz_density),
        "fuzz_length_mm": float(fuzz_length_mm),
        "render_mode": rmode,
        "tube_sides": int(tube_sides),
        "viewport_preview_stride": int(viewport_preview_stride),
        "max_points": int(max_points),
        "uv_map": uv_name,
        "seed": int(seed),
    }

    pub_name = str(public_host_name or host_obj.name)
    if defer_to_commit:
        host_obj.data[YARN_WEAVE_PENDING_PROP] = json.dumps(cfg)
        meta = {
            "yarn_object": f"{pub_name}{YARN_WEAVE_OBJ_SUFFIX}",
            "uv_map": uv_name,
            "render_mode": rmode,
            "config": cfg,
            **built["stats"],
        }
        host_obj.data[YARN_WEAVE_META_PROP] = json.dumps(meta)
        return {
            "host_object": pub_name,
            "deferred": True,
            "preview_note": "Companion 3D yarn Geometry Nodes object materializes on commit (APPLY mode).",
            **meta,
        }

    owner_uid = _ensure_host_owner_uid(host_obj, scene=scene)
    uid_tag = owner_uid[:8]
    yarn_name = f"{host_obj.name}{YARN_WEAVE_OBJ_SUFFIX}"
    yarn_obj = _find_owned_companion_yarn_object(host_obj, scene=scene)
    old_mesh = None
    old_ng = None
    old_mats = ()

    if yarn_obj is not None:
        check_writable_targets([yarn_obj])
        old_mesh = yarn_obj.data
        old_mats = tuple(old_mesh.materials) if (old_mesh is not None and hasattr(old_mesh, "materials")) else ()
        mod_ex = yarn_obj.modifiers.get(YARN_WEAVE_MOD_NAME)
        if mod_ex is not None and mod_ex.type == "NODES":
            old_ng = mod_ex.node_group

    # Build private replacement datablocks first so any exception leaves existing scene state untouched!
    new_mesh = bpy.data.meshes.new(f"{yarn_name[:40]}_{uid_tag}_Mesh")
    new_mesh[YARN_OWNER_ID_PROP] = owner_uid
    if track_id is not None:
        track_id(new_mesh)
    _populate_yarn_polyline_mesh(new_mesh, built)

    mat_name = f"{YARN_WEAVE_MAT_PREFIX}_{host_obj.name[:16]}_{uid_tag}"
    mat = _ensure_yarn_material(mat_name, owner_uid, pattern=built["stats"]["weave_pattern"], track_id=track_id)
    new_mesh.materials.append(mat)

    ng_name = f"{YARN_WEAVE_NG_PREFIX}_{host_obj.name[:16]}_{uid_tag}"
    new_ng = _build_yarn_bind_node_group(
        ng_name, owner_uid, host_obj, uv_name, mat,
        render_mode=rmode,
        tube_sides=tube_sides,
        surface_offset_m=max(0.00008, built["stats"]["effective_yarn_radius_mm"] * 0.00035),
        viewport_lod=(int(viewport_preview_stride) > 1),
        track_id=track_id,
    )

    # Atomic swap onto existing owned companion (or create new owned companion).
    if yarn_obj is None:
        yarn_obj = bpy.data.objects.new(yarn_name, new_mesh)
        yarn_obj[YARN_OWNER_ID_PROP] = owner_uid
        if track_id is not None:
            track_id(yarn_obj)
        linked = False
        for col in getattr(host_obj, "users_collection", ()):
            if yarn_obj.name not in col.objects:
                col.objects.link(yarn_obj)
                linked = True
        if not linked and scene is not None:
            scene.collection.objects.link(yarn_obj)
    else:
        yarn_obj.data = new_mesh
        yarn_obj[YARN_OWNER_ID_PROP] = owner_uid

    _bind_companion_rigid_metric_parent(yarn_obj, host_obj)

    mod = yarn_obj.modifiers.get(YARN_WEAVE_MOD_NAME)
    if mod is None:
        mod = yarn_obj.modifiers.new(YARN_WEAVE_MOD_NAME, "NODES")
    mod.node_group = new_ng

    # Cleanly retire superseded zero-user owned datablocks AFTER atomic swap (zero .001/.002 orphan leaks!).
    _remove_owned_datablocks(
        mesh=(old_mesh if old_mesh != new_mesh else None),
        ng=(old_ng if old_ng != new_ng else None),
        mats=tuple(m for m in old_mats if m != mat),
        owner_uid=owner_uid,
    )

    meta = {
        "yarn_object": yarn_obj.name,
        "owner_uid": owner_uid,
        "uv_map": uv_name,
        "render_mode": rmode,
        "material": mat.name,
        "node_group": new_ng.name,
        "config": cfg,
        **built["stats"],
    }
    host_obj.data[YARN_WEAVE_META_PROP] = json.dumps(meta)
    if YARN_WEAVE_PENDING_PROP in host_obj.data:
        del host_obj.data[YARN_WEAVE_PENDING_PROP]
    return {"host_object": host_obj.name, "deferred": False, **meta}


def install_pending_yarn_weave_modifiers(live_scene, undo_journal=None, target_objects=None):
    """Post-commit hook: materialize deferred 3D yarn weave companions with full atomic rollback."""
    installed = []
    if live_scene is None:
        return installed
    pool = list(target_objects) if target_objects is not None else list(live_scene.objects)
    for obj in pool:
        if obj is None or obj.type != "MESH" or obj.data is None or YARN_WEAVE_PENDING_PROP not in obj.data:
            continue
        raw = obj.data[YARN_WEAVE_PENDING_PROP]
        try:
            cfg = json.loads(str(raw))
        except (ValueError, TypeError) as err:
            raise ValueError(f"Malformed pending yarn weave config on {obj.name!r}: {err}") from err
        if not isinstance(cfg, dict):
            raise ValueError(f"Invalid pending yarn weave payload on {obj.name!r}")

        # Snapshot pre-existing owned weave BEFORE mutating so rollback restores prior state cleanly.
        had_companion = _find_owned_companion_yarn_object(obj, scene=live_scene) is not None
        prev_cfg = _read_saved_weave_config(obj) if had_companion else None
        prev_meta_raw = obj.data.get(YARN_WEAVE_META_PROP)

        if undo_journal is not None:
            def _rollback(target=obj, sc=live_scene, had=had_companion, old_cfg=prev_cfg, old_meta=prev_meta_raw):
                if target is None or getattr(target, "data", None) is None:
                    return
                if had and old_cfg is not None:
                    attach_yarn_weave_to_object(target, sc, defer_to_commit=False, **old_cfg)
                else:
                    remove_yarn_weave_from_object(target, scene=sc)
                    if old_meta is not None:
                        target.data[YARN_WEAVE_META_PROP] = old_meta
            undo_journal.append(_rollback)

        del obj.data[YARN_WEAVE_PENDING_PROP]
        if cfg.get("_remove"):
            remove_yarn_weave_from_object(obj, scene=live_scene)
            installed.append(obj.name)
            continue
        res = attach_yarn_weave_to_object(obj, live_scene, defer_to_commit=False, **cfg)
        installed.append(res.get("yarn_object", obj.name))
    return installed


class ANGELO_OT_garment_yarn_weave(bpy.types.Operator):
    """Attach render-time non-destructive 3D woven/knitted yarn geometry bound to a simulated garment"""

    bl_idname = "angelo.garment_yarn_weave"
    bl_label = "3D Yarn Weave (Render-Time)"
    bl_description = "Bind live 3D warp/weft or knit yarn curves onto the garment UV surface via Geometry Nodes"
    bl_options = {"REGISTER", "UNDO"}

    target_name: bpy.props.StringProperty(name="Garment", default="")
    weave_pattern: bpy.props.EnumProperty(
        name="Weave Pattern",
        items=[(p, p.replace("_", " ").title(), "") for p in YARN_WEAVE_PATTERNS],
        default="TWILL_2_2",
    )
    coverage: bpy.props.EnumProperty(
        name="Coverage",
        items=[(c, c.replace("_", " ").title(), "") for c in YARN_COVERAGE_MODES],
        default="FULL",
    )
    render_mode: bpy.props.EnumProperty(
        name="Render Mode",
        items=[(r, r.replace("_", " ").title(), "") for r in YARN_RENDER_MODES],
        default="CURVES",
    )
    warp_spacing_mm: bpy.props.FloatProperty(
        name="Warp Spacing (mm)", description="0 = Preset Auto", default=0.0, min=0.0, max=25.0,
    )
    weft_spacing_mm: bpy.props.FloatProperty(
        name="Weft Spacing (mm)", description="0 = Preset Auto", default=0.0, min=0.0, max=25.0,
    )
    roi_size_mm: bpy.props.FloatProperty(name="ROI Patch Size (mm)", default=80.0, min=10.0, max=600.0)
    hem_stripes: bpy.props.IntProperty(name="Hem Stripes", default=0, min=0, max=6)
    fuzz_density: bpy.props.FloatProperty(name="Micro-Fuzz", default=0.0, min=0.0, max=1.0)
    viewport_preview_stride: bpy.props.IntProperty(name="Viewport LOD Stride", default=2, min=1, max=8)
    remove: bpy.props.BoolProperty(name="Remove Yarn Weave", default=False)

    def execute(self, context):
        try:
            scope = card_scene.resolve(context)
            scene, layer = scope.scene, scope.view_layer()
            obj = scene.objects.get(self.target_name) if self.target_name else scope.active()
            if obj is None or obj.type != "MESH":
                raise ValueError(Text(n_("Select a garment mesh first")))
            scope.take([obj])
            check_writable_targets([obj])
            if self.remove:
                res = remove_yarn_weave_from_object(obj, scene=scene)
                if layer is not None:
                    layer.update()
                self.report({"INFO"}, rpt_("Removed 3D Yarn Weave from '{name}'", name=obj.name))
                return {"FINISHED"}
            res = attach_yarn_weave_to_object(
                obj, scene,
                weave_pattern=self.weave_pattern,
                warp_spacing_mm=(self.warp_spacing_mm if self.warp_spacing_mm > 0.0 else None),
                weft_spacing_mm=(self.weft_spacing_mm if self.weft_spacing_mm > 0.0 else None),
                coverage=self.coverage,
                roi_size_mm=self.roi_size_mm,
                render_mode=self.render_mode,
                hem_stripes=self.hem_stripes,
                fuzz_density=self.fuzz_density,
                viewport_preview_stride=self.viewport_preview_stride,
            )
            if layer is not None:
                layer.update()
        except (ValueError, RuntimeError, card_scene.Refused) as err:
            self.report({"ERROR"}, error_message(err))
            return {"CANCELLED"}
        clamp_note = " (pitch clamped — use ROI Patch for sub-mm macro)" if res.get("pitch_clamped") else ""
        self.report(
            {"INFO"},
            rpt_(
                "3D Yarn Weave ({pattern}): {strands} strands ({pts} pts, {dx}×{dy} mm){note}",
                pattern=res["weave_pattern"],
                strands=res["total_strands"],
                pts=res["total_points"],
                dx=res["effective_warp_spacing_mm"],
                dy=res["effective_weft_spacing_mm"],
                note=clamp_note,
            ),
        )
        return {"FINISHED"}


CLASSES = (ANGELO_OT_garment_yarn_weave,)
