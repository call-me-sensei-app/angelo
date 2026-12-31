# SPDX-FileCopyrightText: 2026 Andreas Xirtus (xirtus/Matsynth)
# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: MPL-2.0
"""Blender shader graph builders for native Matsynth infinite-resolution PBR nodes.

Wires ``ShaderNodeTexAngelo{Solid,Earth,Snow,Cloth}`` into Principled BSDF with:
- Exact EEVEE Next + Cycles snow chromatic crystal glint rig:
  ``Mix Shader(Principled(snow), Glossy BSDF(Glint Color/Roughness/Normal), Fac=Glint Mask)``
- Live weathering linkage (``burn``, ``wet``, ``wear``, ``saturation``, ``water_film``)
- Automatic ``Finished`` exterior + ``Broken`` interior blending on fractured meshes via the
  ``angelo_fracture_interior`` face attribute.
"""

from .matsynth_pbr_spec import (
    MATSYNTH_NODE_BL_IDNAMES,
    MATSYNTH_PBR_PRESETS,
    resolve_matsynth_preset_spec,
)

FRACTURE_INTERIOR_ATTR = "angelo_fracture_interior"


def native_matsynth_nodes_available():
    """Probe live Blender RNA for all 4 compiled native Matsynth shader nodes."""
    try:
        import bpy
        types_ns = getattr(bpy, "types", None)
        if types_ns is None:
            return {"available": False, "nodes": {}, "missing": list(MATSYNTH_NODE_BL_IDNAMES)}
        found = {name: hasattr(types_ns, name) for name in MATSYNTH_NODE_BL_IDNAMES}
        missing = [name for name, ok in found.items() if not ok]
        return {"available": not missing, "nodes": found, "missing": missing}
    except Exception:  # noqa: BLE001
        return {"available": False, "nodes": {}, "missing": list(MATSYNTH_NODE_BL_IDNAMES)}


def _add_node(tree, bl_idname, name, loc):
    node = tree.nodes.new(bl_idname)
    node.name = name
    node.label = name
    node.location = loc
    return node


def _configure_tex_node(node, spec, params):
    """Apply enum properties and scalar/color socket overrides onto a Matsynth shader node."""
    node_id = node.bl_idname
    if node_id == "ShaderNodeTexAngeloSolid":
        node.matter = str(params.get("matter") or spec.get("matter") or "PINE").upper()
        node.face_mode = str(params.get("face_mode") or spec.get("face_mode") or "FINISHED").upper()
        if params.get("color") is not None and "Tint" in node.inputs:
            node.inputs["Tint"].default_value = tuple(float(c) for c in params["color"][:4])
        for src, sock in (("scale", "Scale"), ("seed", "Seed"), ("burn", "Burn"),
                          ("wet", "Wet"), ("wear", "Wear")):
            if params.get(src) is not None and sock in node.inputs:
                node.inputs[sock].default_value = float(params[src])
    elif node_id == "ShaderNodeTexAngeloEarth":
        node.earth_type = str(params.get("earth_type") or spec.get("earth_type") or "FOREST").upper()
        for src, sock in (("scale", "Scale"), ("depth", "Depth"), ("loose", "Loose"),
                          ("saturation", "Saturation"), ("water_film", "Water Film"),
                          ("wear", "Wear"), ("cover", "Cover")):
            if params.get(src) is not None and sock in node.inputs:
                node.inputs[sock].default_value = float(params[src])
    elif node_id == "ShaderNodeTexAngeloSnow":
        node.snow_preset = str(params.get("snow_preset") or spec.get("snow_preset") or "POWDER").upper()
        for src, sock in (("scale", "Scale"), ("density", "Density"), ("grain_size", "Grain Size"),
                          ("broken", "Broken"), ("groomed", "Groomed"), ("wind", "Wind"),
                          ("wind_angle", "Wind Angle"), ("wetness", "Wetness"),
                          ("thickness", "Thickness"), ("glint_scale", "Glint Scale")):
            if params.get(src) is not None and sock in node.inputs:
                node.inputs[sock].default_value = float(params[src])
    elif node_id == "ShaderNodeTexAngeloCloth":
        fam_raw = str(params.get("cloth_family") or spec.get("cloth_family") or "WOVEN_KNIT").upper()
        node.cloth_family = "WOVEN_KNIT" if fam_raw == "CLOTH" else fam_raw
        pre_raw = params.get("cloth_preset") if params.get("cloth_preset") is not None else spec.get("cloth_preset", 3)
        if isinstance(pre_raw, int):
            enum_items = node.bl_rna.properties["cloth_preset"].enum_items
            max_i = 4 if node.cloth_family == "PILE" else (3 if node.cloth_family == "HIDE" else len(enum_items) - 1)
            clamped = max(0, min(int(pre_raw), max_i))
            by_val = {it.value: it.identifier for it in enum_items}
            node.cloth_preset = by_val.get(clamped, enum_items[0].identifier)
        else:
            node.cloth_preset = str(pre_raw).upper()
        if params.get("color") is not None and "Tint" in node.inputs:
            node.inputs["Tint"].default_value = tuple(float(c) for c in params["color"][:4])
            if "Tint Strength" in node.inputs:
                node.inputs["Tint Strength"].default_value = float(params.get("tint_strength", 0.65))
        for src, sock in (("scale", "Scale"), ("seed", "Seed"), ("width", "Width"),
                          ("wear", "Wear"), ("rip", "Rip")):
            if params.get(src) is not None and sock in node.inputs:
                node.inputs[sock].default_value = float(params[src])


def build_matsynth_preset_graph(context, material, params):
    """Build a native zero-binding Matsynth infinite-zoom Principled BSDF graph on ``material``.

    Returns ``(node_count, link_count, cfg_dict)`` compatible with ``action_pbr_ops.build_pbr_preset_graph``.
    """
    preset_key = str(params.get("preset") or "").upper()
    spec = resolve_matsynth_preset_spec(preset_key)
    if spec is None:
        return None
    avail = native_matsynth_nodes_available()
    node_id = spec["node"]
    if not avail["nodes"].get(node_id):
        return None

    if material.node_tree is None:
        material.use_nodes = True
    if context is not None and hasattr(context, "owned_ids"):
        context.owned_ids.add(material.node_tree)

    tree = material.node_tree
    tree.nodes.clear()

    tc = _add_node(tree, "ShaderNodeTexCoord", "Matsynth_TexCoord", (-760, 80))
    geom = _add_node(tree, "ShaderNodeNewGeometry", "Matsynth_Geom", (-760, -160))
    tex = _add_node(tree, node_id, f"Matsynth_{preset_key}", (-380, 80))
    _configure_tex_node(tex, spec, params)

    # Use Object coordinates for Solids/Earth/Snow (3D rest-space, scale-invariant) and UV for Cloth.
    coord_out = tc.outputs["UV"] if (node_id == "ShaderNodeTexAngeloCloth" and tex.cloth_family in ("WOVEN_KNIT", "CLOTH")) else tc.outputs["Object"]
    tree.links.new(coord_out, tex.inputs["Vector"])
    tree.links.new(geom.outputs["Normal"], tex.inputs["Normal"])

    bsdf = _add_node(tree, "ShaderNodeBsdfPrincipled", "Principled BSDF", (180, 120))
    out = _add_node(tree, "ShaderNodeOutputMaterial", "Material Output", (720, 120))

    tree.links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
    tree.links.new(tex.outputs["Roughness"], bsdf.inputs["Roughness"])
    tree.links.new(tex.outputs["Normal"], bsdf.inputs["Normal"])
    if "Metallic" in tex.outputs and "Metallic" in bsdf.inputs:
        tree.links.new(tex.outputs["Metallic"], bsdf.inputs["Metallic"])
    if "Alpha" in tex.outputs and "Alpha" in bsdf.inputs:
        tree.links.new(tex.outputs["Alpha"], bsdf.inputs["Alpha"])
    if "Tangent" in tex.outputs and "Tangent" in bsdf.inputs:
        tree.links.new(tex.outputs["Tangent"], bsdf.inputs["Tangent"])

    if spec.get("sheen_weight") and "Sheen Weight" in bsdf.inputs:
        bsdf.inputs["Sheen Weight"].default_value = float(spec["sheen_weight"])
    if spec.get("coat_weight") and "Coat Weight" in bsdf.inputs:
        bsdf.inputs["Coat Weight"].default_value = float(spec["coat_weight"])

    if node_id == "ShaderNodeTexAngeloSnow":
        # Radiative subsurface scattering + unified EEVEE/Cycles chromatic crystal glints via Glossy BSDF!
        if "Subsurface Weight" in bsdf.inputs:
            bsdf.inputs["Subsurface Weight"].default_value = float(params.get("sss_weight", spec.get("sss_weight", 0.6)))
        if "Subsurface Scale" in bsdf.inputs:
            bsdf.inputs["Subsurface Scale"].default_value = 0.08
        if "Subsurface Radius" in bsdf.inputs and "Subsurface Reach" in tex.outputs:
            tree.links.new(tex.outputs["Subsurface Reach"], bsdf.inputs["Subsurface Radius"])
        glossy = _add_node(tree, "ShaderNodeBsdfGlossy", "Snow_Glint_BSDF", (180, -220))
        mix_sh = _add_node(tree, "ShaderNodeMixShader", "Snow_Glint_Mix", (480, 120))
        tree.links.new(tex.outputs["Glint Color"], glossy.inputs["Color"])
        tree.links.new(tex.outputs["Glint Roughness"], glossy.inputs["Roughness"])
        tree.links.new(tex.outputs["Glint Normal"], glossy.inputs["Normal"])
        tree.links.new(tex.outputs["Glint Mask"], mix_sh.inputs["Fac"])
        tree.links.new(bsdf.outputs["BSDF"], mix_sh.inputs[1])
        tree.links.new(glossy.outputs["BSDF"], mix_sh.inputs[2])
        tree.links.new(mix_sh.outputs["Shader"], out.inputs["Surface"])
    else:
        tree.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])

    # Wire real displacement from Height output (subtle physical micro-displacement when enabled).
    if "Height" in tex.outputs and "Displacement" in out.inputs:
        disp = _add_node(tree, "ShaderNodeDisplacement", "Matsynth_Disp", (440, -240))
        disp.inputs["Midlevel"].default_value = 0.0
        disp.inputs["Scale"].default_value = float(params.get("displacement_scale", 1.0))
        tree.links.new(tex.outputs["Height"], disp.inputs["Height"])
        tree.links.new(disp.outputs["Displacement"], out.inputs["Displacement"])

    from . import node_graph_auto_layout
    node_graph_auto_layout.finalize_generated_tree(tree)
    cfg = {
        "preset": preset_key,
        "node_id": node_id,
        "color": tuple(params.get("color") or spec["color"]),
        "roughness": float(params.get("roughness") if params.get("roughness") is not None else spec["roughness"]),
        "metallic": float(params.get("metallic") if params.get("metallic") is not None else spec["metallic"]),
        "transmissive": False,
        "matsynth_native": True,
    }
    return len(tree.nodes), len(tree.links), cfg


def apply_matsynth_weathering_inputs(material, *, burn=None, wet=None, wear=None, saturation=None, water_film=None):
    """Push live weathering parameters directly onto any native Matsynth nodes on ``material``."""
    if material is None or not getattr(material, "use_nodes", False) or material.node_tree is None:
        return 0
    updated = 0
    for node in material.node_tree.nodes:
        nid = getattr(node, "bl_idname", "")
        if nid == "ShaderNodeTexAngeloSolid":
            if burn is not None and "Burn" in node.inputs:
                node.inputs["Burn"].default_value = max(0.0, min(1.0, float(burn)))
            if wet is not None and "Wet" in node.inputs:
                node.inputs["Wet"].default_value = max(0.0, min(1.0, float(wet)))
            if wear is not None and "Wear" in node.inputs:
                node.inputs["Wear"].default_value = max(0.0, min(1.0, float(wear)))
            updated += 1
        elif nid == "ShaderNodeTexAngeloEarth":
            if saturation is not None and "Saturation" in node.inputs:
                node.inputs["Saturation"].default_value = max(0.0, min(1.0, float(saturation)))
            if water_film is not None and "Water Film" in node.inputs:
                node.inputs["Water Film"].default_value = max(0.0, min(0.2, float(water_film)))
            if wear is not None and "Wear" in node.inputs:
                node.inputs["Wear"].default_value = max(0.0, min(1.0, float(wear)))
            updated += 1
        elif nid == "ShaderNodeTexAngeloSnow":
            if wet is not None and "Wetness" in node.inputs:
                node.inputs["Wetness"].default_value = max(0.0, min(1.0, float(wet)))
            if wear is not None and "Broken" in node.inputs:
                node.inputs["Broken"].default_value = max(0.0, min(1.0, float(wear)))
            updated += 1
        elif nid == "ShaderNodeTexAngeloCloth":
            if wear is not None and "Wear" in node.inputs:
                node.inputs["Wear"].default_value = max(0.0, min(1.0, float(wear)))
            updated += 1
    return updated


def wire_fracture_broken_interior(material, *, attr_name=FRACTURE_INTERIOR_ATTR, interior_mode="BROKEN"):
    """Duplicate any ``ShaderNodeTexAngeloSolid`` into exterior+interior pair blended by ``attr_name``."""
    if material is None or not getattr(material, "use_nodes", False) or material.node_tree is None:
        return False
    tree = material.node_tree
    if any(n.name == "Matsynth_Fracture_Attr" for n in tree.nodes):
        return True
    solid = next((n for n in tree.nodes if getattr(n, "bl_idname", "") == "ShaderNodeTexAngeloSolid"), None)
    bsdf = next((n for n in tree.nodes if getattr(n, "bl_idname", "") == "ShaderNodeBsdfPrincipled"), None)
    if solid is None or bsdf is None:
        return False

    broken = _add_node(tree, "ShaderNodeTexAngeloSolid", "Matsynth_Fracture_Interior",
                       (solid.location.x, solid.location.y - 340))
    broken.matter = solid.matter
    broken.face_mode = str(interior_mode).upper()
    for inp in solid.inputs:
        if inp.name not in broken.inputs:
            continue
        dst = broken.inputs[inp.name]
        if inp.is_linked:
            tree.links.new(inp.links[0].from_socket, dst)
        else:
            try:
                dst.default_value = inp.default_value
            except Exception:  # noqa: BLE001
                pass

    attr = _add_node(tree, "ShaderNodeAttribute", "Matsynth_Fracture_Attr", (solid.location.x, solid.location.y + 240))
    attr.attribute_name = attr_name

    # Mix Base Color, Roughness & Normal between Finished exterior and Broken/Sawn interior!
    c_mix = _add_node(tree, "ShaderNodeMix", "Matsynth_Fracture_Color", (solid.location.x + 280, solid.location.y + 80))
    c_mix.data_type = "RGBA"
    tree.links.new(attr.outputs["Fac"], c_mix.inputs[0])
    tree.links.new(solid.outputs["Color"], c_mix.inputs[6])
    tree.links.new(broken.outputs["Color"], c_mix.inputs[7])
    tree.links.new(c_mix.outputs[2], bsdf.inputs["Base Color"])

    r_mix = _add_node(tree, "ShaderNodeMix", "Matsynth_Fracture_Rough", (solid.location.x + 280, solid.location.y - 120))
    r_mix.data_type = "FLOAT"
    tree.links.new(attr.outputs["Fac"], r_mix.inputs[0])
    tree.links.new(solid.outputs["Roughness"], r_mix.inputs[2])
    tree.links.new(broken.outputs["Roughness"], r_mix.inputs[3])
    tree.links.new(r_mix.outputs[0], bsdf.inputs["Roughness"])

    n_mix = _add_node(tree, "ShaderNodeMix", "Matsynth_Fracture_Normal", (solid.location.x + 280, solid.location.y - 300))
    n_mix.data_type = "VECTOR"
    tree.links.new(attr.outputs["Fac"], n_mix.inputs[0])
    tree.links.new(solid.outputs["Normal"], n_mix.inputs[4])
    tree.links.new(broken.outputs["Normal"], n_mix.inputs[5])
    tree.links.new(n_mix.outputs[1], bsdf.inputs["Normal"])
    from . import node_graph_auto_layout
    node_graph_auto_layout.finalize_generated_tree(tree)
    return True


__all__ = [
    "FRACTURE_INTERIOR_ATTR",
    "MATSYNTH_PBR_PRESETS",
    "apply_matsynth_weathering_inputs",
    "build_matsynth_preset_graph",
    "native_matsynth_nodes_available",
    "wire_fracture_broken_interior",
]
