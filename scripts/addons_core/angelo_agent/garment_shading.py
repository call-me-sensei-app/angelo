# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Proxy-blended smooth garment normals, stylized tailored fabric shaders, and clamped ink outlines.

Calibrated for EEVEE Next and Cycles under both AgX and Standard view transforms, reusing Angelo's
sRGB-to-linear transfer and display sync helpers.
"""

import bpy
from mathutils import Vector

from . import material_display_sync
from .action_anime_shaders import _ensure_node_tree
from .anime_char_shaders import default_anime_shadow_srgb, srgb_to_linear_rgba
from .anime_npr_shader_group import (
    NPR_GROUP_NAME,
    default_terminator_linear,
    hl_threshold_from_toon_size,
    instantiate_npr_group,
    wire_dual_outputs,
)
from .cloth_fabric_library import FABRIC_LIBRARY
from .cloth_refit_pipeline import _mesh_world_arrays
from .garment_quad_transfer import compute_proxy_blended_normals
from .garment_studio_spec import ATTR_SEAM_AO, OUTLINE_WEIGHT_GROUP

# Fabric-family stylized sheen & specular roughness calibration (physically inspired, cel-readable).
_FABRIC_SHADE_PROFILE = {
    "COTTON_JERSEY": (0.86, 0.08, 0.06, 0.56),
    "COTTON_FLEECE": (0.94, 0.14, 0.08, 0.54),
    "COTTON_POPLIN": (0.72, 0.10, 0.04, 0.60),
    "PLEATED_POLY_TWILL": (0.64, 0.16, 0.04, 0.60),
    "HEAVY_DENIM": (0.88, 0.09, 0.05, 0.58),
    "WOOL_GABARDINE": (0.80, 0.12, 0.05, 0.58),
    "TECHNICAL_NYLON": (0.44, 0.24, 0.03, 0.62),
    "SILK_CHIFFON": (0.36, 0.30, 0.03, 0.62),
    "FAUX_LEATHER": (0.30, 0.34, 0.025, 0.62),
    "LEATHER_SOFT": (0.46, 0.24, 0.045, 0.52),
    "JACKET_LEATHER": (0.36, 0.20, 0.035, 0.60),
    "LEATHER_HEAVY": (0.40, 0.14, 0.032, 0.56),
}


def apply_proxy_blended_normals(garment_obj, body_frame=None, *, blend=0.45):
    """Apply smooth proxy-blended custom split normals onto ``garment_obj`` for clean cel shadow curves."""
    import numpy as np

    mesh = garment_obj.data
    if len(mesh.vertices) == 0 or len(mesh.polygons) == 0:
        return False
    mesh.polygons.foreach_set("use_smooth", [True] * len(mesh.polygons))
    verts_w, _edges, tris = _mesh_world_arrays(garment_obj)
    blended_w = compute_proxy_blended_normals(verts_w, tris, body_frame=body_frame, blend=blend)
    inv_rot = np.array(garment_obj.matrix_world.to_3x3().inverted().transposed(), dtype=np.float64)
    blended_l = blended_w @ inv_rot.T
    lens = np.linalg.norm(blended_l, axis=1, keepdims=True)
    ok = lens[:, 0] > 1e-8
    blended_l[ok] /= lens[ok]
    blended_l[~ok] = np.array([0.0, -1.0, 0.0])

    vert_norms = [tuple(float(c) for c in row) for row in blended_l]
    mesh.normals_split_custom_set_from_vertices(vert_norms)
    mesh.update()
    return True


def build_stylized_fabric_material(
    garment_obj,
    *,
    fabric_preset="COTTON_POPLIN",
    base_color=(0.22, 0.28, 0.42, 1.0),
    shadow_color=None,
    rim_strength=0.18,
    material_name=None,
    context=None,
):
    """Build an energy-conserving EEVEE Next + Cycles stylized fabric shader with live Seam AO darkening."""
    preset_u = str(fabric_preset or "COTTON_POPLIN").upper()
    if preset_u not in FABRIC_LIBRARY:
        preset_u = "COTTON_POPLIN"
    _rough, sheen_w, sh_smooth, sh_size = _FABRIC_SHADE_PROFILE.get(preset_u, (0.76, 0.12, 0.04, 0.58))

    mat_name = material_name or ("%s_%s_Mat" % (garment_obj.name[:32], preset_u.lower()))
    mat = bpy.data.materials.new(mat_name)
    if context is not None and hasattr(context, "track_id"):
        context.track_id(mat)
    tree = _ensure_node_tree(context, mat)
    tree.nodes.clear()

    base_lin = srgb_to_linear_rgba(base_color)
    sh_srgb = list(shadow_color) if shadow_color is not None else default_anime_shadow_srgb(base_color)
    sh_lin = srgb_to_linear_rgba(sh_srgb)

    # Read per-vertex Seam AO attribute so panel seams and pleat crevices carry crisp tailored depth.
    ao_node = tree.nodes.new("ShaderNodeAttribute")
    ao_node.attribute_name = ATTR_SEAM_AO

    base_rgb = tree.nodes.new("ShaderNodeRGB")
    base_rgb.outputs["Color"].default_value = base_lin
    sh_rgb = tree.nodes.new("ShaderNodeRGB")
    sh_rgb.outputs["Color"].default_value = sh_lin

    mix_ao_lit = tree.nodes.new("ShaderNodeMix")
    mix_ao_lit.data_type = "RGBA"
    mix_ao_lit.blend_type = "MULTIPLY"
    mix_ao_lit.inputs["Factor"].default_value = 0.85
    tree.links.new(base_rgb.outputs["Color"], mix_ao_lit.inputs["A"])
    tree.links.new(ao_node.outputs["Color"], mix_ao_lit.inputs["B"])

    # Delta-lit Toon BSDF + cool-shifted shadow emission floor (zero #FFFFFF AgX/Standard blowout).
    sh_emit = 0.62
    delta_col = (
        max(0.015, min(1.0, (base_lin[0] * 0.90 - sh_lin[0] * sh_emit) * 1.05)),
        max(0.015, min(1.0, (base_lin[1] * 0.90 - sh_lin[1] * sh_emit) * 1.05)),
        max(0.015, min(1.0, (base_lin[2] * 0.90 - sh_lin[2] * sh_emit) * 1.05)),
        1.0,
    )
    delta_rgb = tree.nodes.new("ShaderNodeRGB")
    delta_rgb.outputs["Color"].default_value = delta_col
    mix_ao_delta = tree.nodes.new("ShaderNodeMix")
    mix_ao_delta.data_type = "RGBA"
    mix_ao_delta.blend_type = "MULTIPLY"
    mix_ao_delta.inputs["Factor"].default_value = 0.75
    tree.links.new(delta_rgb.outputs["Color"], mix_ao_delta.inputs["A"])
    tree.links.new(ao_node.outputs["Color"], mix_ao_delta.inputs["B"])

    toon = tree.nodes.new("ShaderNodeBsdfToon")
    toon.component = "DIFFUSE"
    toon.inputs["Size"].default_value = float(sh_size)
    toon.inputs["Smooth"].default_value = float(sh_smooth)
    tree.links.new(mix_ao_delta.outputs["Result"], toon.inputs["Color"])

    mix_ao_sh = tree.nodes.new("ShaderNodeMix")
    mix_ao_sh.data_type = "RGBA"
    mix_ao_sh.blend_type = "MULTIPLY"
    mix_ao_sh.inputs["Factor"].default_value = 0.55
    tree.links.new(sh_rgb.outputs["Color"], mix_ao_sh.inputs["A"])
    tree.links.new(ao_node.outputs["Color"], mix_ao_sh.inputs["B"])

    fill = tree.nodes.new("ShaderNodeEmission")
    fill.inputs["Strength"].default_value = sh_emit
    tree.links.new(mix_ao_sh.outputs["Result"], fill.inputs["Color"])

    add_sh = tree.nodes.new("ShaderNodeAddShader")
    tree.links.new(toon.outputs["BSDF"], add_sh.inputs[0])
    tree.links.new(fill.outputs["Emission"], add_sh.inputs[1])
    cur = add_sh.outputs["Shader"]

    # Fabric grazing sheen / rim accent calibrated to fabric family.
    eff_rim = max(0.0, float(rim_strength)) + sheen_w * 0.35
    if eff_rim > 1e-4:
        lw = tree.nodes.new("ShaderNodeLayerWeight")
        lw.inputs["Blend"].default_value = 0.38
        mr = tree.nodes.new("ShaderNodeMapRange")
        mr.clamp = True
        mr.interpolation_type = "SMOOTHSTEP"
        mr.inputs["From Min"].default_value = 0.66
        mr.inputs["From Max"].default_value = 0.92
        mr.inputs["To Min"].default_value = 0.0
        mr.inputs["To Max"].default_value = min(0.32, eff_rim * 0.42)
        tree.links.new(lw.outputs["Facing"], mr.inputs["Value"])
        rim_e = tree.nodes.new("ShaderNodeEmission")
        rim_col = (min(1.0, base_lin[0] * 0.75 + 0.25), min(1.0, base_lin[1] * 0.75 + 0.25), min(1.0, base_lin[2] * 0.75 + 0.25), 1.0)
        rim_e.inputs["Color"].default_value = rim_col
        tree.links.new(mr.outputs["Result"], rim_e.inputs["Strength"])
        add_r = tree.nodes.new("ShaderNodeAddShader")
        tree.links.new(cur, add_r.inputs[0])
        tree.links.new(rim_e.outputs["Emission"], add_r.inputs[1])
        cur = add_r.outputs["Shader"]

    # EEVEE output: Blender 5.3 per-light AngeloNPRStylized with live Seam AO & fabric-calibrated specular/rim.
    hl_thr = hl_threshold_from_toon_size(sh_size)
    rim_col = (
        min(1.0, base_lin[0] * 0.75 + 0.25),
        min(1.0, base_lin[1] * 0.75 + 0.25),
        min(1.0, base_lin[2] * 0.75 + 0.25),
        1.0,
    )
    ao_blend = tree.nodes.new("ShaderNodeMapRange")
    ao_blend.clamp = True
    ao_blend.inputs["From Min"].default_value = 0.0
    ao_blend.inputs["From Max"].default_value = 1.0
    ao_blend.inputs["To Min"].default_value = 0.22
    ao_blend.inputs["To Max"].default_value = 1.0
    tree.links.new(ao_node.outputs["Fac"], ao_blend.inputs["Value"])

    npr = instantiate_npr_group(
        tree, context,
        values={
            "Base Color": base_lin,
            "Shadow Color": sh_lin,
            "Shadow Floor": sh_emit,
            "Shadow Threshold": hl_thr,
            "Shadow Softness": max(0.02, float(sh_smooth) * 0.80),
            "Midtone Threshold": min(0.92, hl_thr + 0.14),
            "Midtone Strength": 0.26,
            "Terminator Color": default_terminator_linear(base_lin, sh_lin),
            "Terminator Width": 0.06,
            "Terminator Strength": 0.30,
            "Cast Shadow Softness": 0.04,
            "Cast Shadow Threshold": 0.45,
            "Cast Shadow Crispness": 0.85,
            "Specular Color": rim_col,
            "Specular Strength": min(0.55, max(0.04, sheen_w * 1.25)),
            "Specular Roughness": max(0.16, min(0.85, float(_rough) * 0.62)),
            "Specular Threshold": 0.60,
            "Specular Softness": 0.06,
            "Rim Color": rim_col,
            "Rim Strength": min(0.65, max(0.0, eff_rim * 1.35)),
            "Rim Threshold": 0.66,
            "Rim Softness": 0.05,
            "Rim Light Gating": 0.88,
        },
        links={"AO Factor": ao_blend.outputs["Result"]},
        location=(260, 280),
        name=NPR_GROUP_NAME,
    )
    wire_dual_outputs(tree, npr.outputs["Shader"], cur, x=640, y=40)
    material_display_sync.sync(mat, material_display_sync.CREATED)

    if len(garment_obj.data.materials) == 0:
        garment_obj.data.materials.append(mat)
    else:
        garment_obj.data.materials[0] = mat
    if len(garment_obj.data.polygons):
        garment_obj.data.polygons.foreach_set("material_index", [0] * len(garment_obj.data.polygons))
    return mat


def install_clamped_garment_outline(garment_obj, outline_mm=1.2, *, context=None):
    """Install a clamped vertex-weight-driven inverted-hull outline that never spikes at sharp hems/collars."""
    thick_m = max(0.0, float(outline_mm) * 0.001)
    if thick_m <= 1e-5:
        return None
    mesh = garment_obj.data
    n = len(mesh.vertices)
    if n == 0:
        return None

    # Weight group tapers outline slightly at hems/collars/cuffs to keep fine corners razor clean.
    vg = garment_obj.vertex_groups.get(OUTLINE_WEIGHT_GROUP) or garment_obj.vertex_groups.new(name=OUTLINE_WEIGHT_GROUP)
    fine_v = set()
    for gname in ("angelo_collar", "angelo_cuff"):
        g = garment_obj.vertex_groups.get(gname)
        if g is not None:
            fine_v.update(v.index for v in mesh.vertices if any(gr.group == g.index and gr.weight > 0.2 for gr in v.groups))
    full_v = [i for i in range(n) if i not in fine_v]
    if full_v:
        vg.add(full_v, 1.0, "REPLACE")
    if fine_v:
        vg.add(sorted(fine_v), 0.55, "REPLACE")

    mat_name = "%s_Outline" % garment_obj.name[:42]
    out_mat = bpy.data.materials.get(mat_name) or bpy.data.materials.new(mat_name)
    if context is not None and hasattr(context, "track_id"):
        context.track_id(out_mat)
    out_mat.use_backface_culling = True
    tree = _ensure_node_tree(context, out_mat)
    tree.nodes.clear()
    geom = tree.nodes.new("ShaderNodeNewGeometry")
    lp = tree.nodes.new("ShaderNodeLightPath")
    mask_n = tree.nodes.new("ShaderNodeMath")
    mask_n.operation = "MAXIMUM"
    transp = tree.nodes.new("ShaderNodeBsdfTransparent")
    emit = tree.nodes.new("ShaderNodeEmission")
    emit.inputs["Color"].default_value = (0.015, 0.012, 0.022, 1.0)
    emit.inputs["Strength"].default_value = 0.85
    mix_bf = tree.nodes.new("ShaderNodeMixShader")
    tree.links.new(lp.outputs["Is Shadow Ray"], mask_n.inputs[0])
    tree.links.new(geom.outputs["Backfacing"], mask_n.inputs[1])
    tree.links.new(mask_n.outputs["Value"], mix_bf.inputs["Fac"])
    # Flipped-normal Solidify shell: transparent on camera front-wall & shadow rays, ink only on silhouette rim.
    tree.links.new(emit.outputs["Emission"], mix_bf.inputs[1])
    tree.links.new(transp.outputs["BSDF"], mix_bf.inputs[2])
    out_node = tree.nodes.new("ShaderNodeOutputMaterial")
    tree.links.new(mix_bf.outputs["Shader"], out_node.inputs["Surface"])
    material_display_sync.sync(out_mat, material_display_sync.CREATED)

    slot_idx = next((i for i, m in enumerate(mesh.materials) if m == out_mat), None)
    if slot_idx is None:
        mesh.materials.append(out_mat)
        slot_idx = len(mesh.materials) - 1
    for p in mesh.polygons:
        if p.material_index >= slot_idx:
            p.material_index = 0
    # Ensure open garment faces point outward radially so Solidify outline offsets outward.
    if len(mesh.polygons):
        cx = sum(v.co.x for v in mesh.vertices) / max(1, len(mesh.vertices))
        cy = sum(v.co.y for v in mesh.vertices) / max(1, len(mesh.vertices))
        outward = sum(
            1 if ((p.center.x - cx) * p.normal.x + (p.center.y - cy) * p.normal.y) >= 0.0 else -1
            for p in mesh.polygons
        )
        if outward < 0:
            mesh.flip_normals()
            mesh.update()

    mod = garment_obj.modifiers.get("Angelo_Garment_Outline") or garment_obj.modifiers.new("Angelo_Garment_Outline", "SOLIDIFY")
    mod.thickness = thick_m
    mod.offset = 1.0
    mod.use_flip_normals = True
    mod.use_rim = False
    mod.material_offset = slot_idx
    mod.vertex_group = OUTLINE_WEIGHT_GROUP
    mod.thickness_vertex_group = 0.45
    if hasattr(mod, "thickness_clamp"):
        mod.thickness_clamp = 0.65
    return mod.name
