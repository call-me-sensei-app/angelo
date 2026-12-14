# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Physics-driven tangent-space wrinkle normal map baker, live shader wiring, and game-engine export pack."""

import json
import math
from pathlib import Path

import bmesh
import bpy

from . import material_display_sync
from .action_anime_shaders import _ensure_node_tree
from .garment_studio_spec import UV_PACKED_NAME
from .wrinkle_maps_spec import (
    ATTR_TENSION_COMPRESS, ATTR_TENSION_STRETCH, ATTR_WRINKLE_REGIONS,
    WRINKLE_MAP_OPERATIONS, WRINKLE_MOD_NAME, WRINKLE_PACK_PROP,
    WRINKLE_SHADER_FRAME_NAME, WRINKLE_TARGET_MODES, build_wrinkle_pack_manifest,
)
from .wrinkle_tension_engine import (
    compute_regional_wrinkle_mask, compute_vertex_tangent_basis, compute_wrinkle_crease_ao,
    encode_tangent_space_normals, install_tension_geonodes_modifier,
    rasterize_uv_attribute, solve_physics_wrinkle_states,
)


def _ensure_uv_map(obj):
    """Return active packed/primary UV layer name, creating a clean cylindrical unwrap if missing."""
    mesh = obj.data
    if UV_PACKED_NAME in mesh.uv_layers:
        return UV_PACKED_NAME
    if mesh.uv_layers.active is not None:
        return mesh.uv_layers.active.name
    if len(mesh.uv_layers) > 0:
        return mesh.uv_layers[0].name

    bm = bmesh.new()
    bm.from_mesh(mesh)
    uv_layer = bm.loops.layers.uv.new("UVMap")
    zs = [v.co.z for v in bm.verts]
    z_lo = min(zs) if zs else 0.0
    z_span = max((max(zs) - z_lo) if zs else 1.0, 1e-4)
    cx = sum(v.co.x for v in bm.verts) / max(1, len(bm.verts))
    cy = sum(v.co.y for v in bm.verts) / max(1, len(bm.verts))
    for f in bm.faces:
        for loop in f.loops:
            v = loop.vert.co
            u = 0.02 + 0.96 * ((math.atan2(v.y - cy, v.x - cx) + math.pi) / (2.0 * math.pi))
            w = 0.02 + 0.96 * ((v.z - z_lo) / z_span)
            loop[uv_layer].uv = (u, w)
    uv_name = uv_layer.name
    bm.to_mesh(mesh)
    bm.free()
    mesh.update()
    return uv_name


def _extract_mesh_and_uv_arrays(obj, uv_name):
    import numpy as np

    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bm.verts.ensure_lookup_table()
    bm.edges.ensure_lookup_table()
    uv_layer = bm.loops.layers.uv.get(uv_name) or bm.loops.layers.uv.active
    n_v = len(bm.verts)
    verts = np.array([tuple(v.co) for v in bm.verts], dtype=np.float64) if n_v else np.zeros((0, 3), dtype=np.float64)
    edges = np.array([(e.verts[0].index, e.verts[1].index) for e in bm.edges], dtype=np.int32)
    uvs = np.zeros((n_v, 2), dtype=np.float64)
    uv_seen = np.zeros(n_v, dtype=bool)
    tris = []
    for f in bm.faces:
        fv = [v.index for v in f.verts]
        if uv_layer is not None:
            for loop in f.loops:
                vi = loop.vert.index
                if not uv_seen[vi]:
                    uvs[vi] = (float(loop[uv_layer].uv.x), float(loop[uv_layer].uv.y))
                    uv_seen[vi] = True
        for k in range(1, len(fv) - 1):
            tris.append((fv[0], fv[k], fv[k + 1]))
    bm.free()
    return verts, edges, (np.asarray(tris, dtype=np.int32).reshape(-1, 3) if tris else np.zeros((0, 3), dtype=np.int32)), uvs


def _write_rgba_to_blender_image(name, rgba_hw4, *, non_color=True, pack_image=True, track_id=None):
    import numpy as np

    h, w = int(rgba_hw4.shape[0]), int(rgba_hw4.shape[1])
    img = bpy.data.images.new(name=name, width=w, height=h, alpha=True, float_buffer=False)
    if track_id is not None:
        track_id(img)
    if non_color:
        from . import color_spaces
        try:
            color_spaces.mark_stored(img.colorspace_settings)
        except (AttributeError, TypeError):
            pass
    img.pixels.foreach_set(np.clip(rgba_hw4, 0.0, 1.0).astype(np.float32).ravel())
    img.update()
    if pack_image:
        try:
            img.pack()
        except RuntimeError:
            pass
    return img


def _write_region_color_attribute(obj, region_rgba):
    mesh = obj.data
    n_v = len(mesh.vertices)
    if n_v == 0 or len(region_rgba) != n_v:
        return
    attr = mesh.color_attributes.get(ATTR_WRINKLE_REGIONS)
    if attr is not None and (attr.domain != "POINT" or attr.data_type != "BYTE_COLOR"):
        mesh.color_attributes.remove(attr)
        attr = None
    if attr is None:
        attr = mesh.color_attributes.new(name=ATTR_WRINKLE_REGIONS, type="BYTE_COLOR", domain="POINT")
    for i in range(n_v):
        row = region_rgba[i]
        attr.data[i].color = (float(row[0]), float(row[1]), float(row[2]), float(row[3]))
    mesh.update()


def _shape_key_coords(obj, key_name):
    import numpy as np

    sk = getattr(obj.data, "shape_keys", None)
    kb = sk.key_blocks.get(str(key_name)) if (sk is not None and key_name) else None
    if kb is None or len(kb.data) != len(obj.data.vertices):
        return None
    return np.array([tuple(p.co) for p in kb.data], dtype=np.float64)


def _evaluated_frame_coords(obj, scene, view_layer, frame_num):
    import numpy as np

    if scene is None or frame_num is None:
        return None
    prev_frame = scene.frame_current
    try:
        scene.frame_set(int(frame_num))
        vl = view_layer or (scene.view_layers[0] if scene.view_layers else None)
        dg = (vl.update() or vl.depsgraph) if vl is not None else bpy.context.evaluated_depsgraph_get()
        ev = obj.evaluated_get(dg)
        em = ev.to_mesh()
        try:
            return np.array([tuple(v.co) for v in em.vertices], dtype=np.float64) if len(em.vertices) == len(obj.data.vertices) else None
        finally:
            ev.to_mesh_clear()
    finally:
        scene.frame_set(prev_frame)


def bake_wrinkle_maps_to_images(
    obj, *, target_mode="CLOTHING", resolution=512, sim_steps=14, fabric_preset=None,
    compress_shape_key=None, stretch_shape_key=None, compress_frame=None, stretch_frame=None,
    scene=None, view_layer=None, pack_images=True, track_id=None,
):
    """Bake tangent-space Rest/Compress/Stretch normal maps, Wrinkle AO, and RGBA region masks into images."""
    uv_name = _ensure_uv_map(obj)
    verts_rest, edges, tris, uvs = _extract_mesh_and_uv_arrays(obj, uv_name)
    if len(verts_rest) < 3 or len(tris) == 0:
        raise ValueError("Wrinkle map baking requires a mesh with at least 1 face")

    res = max(128, min(2048, int(resolution)))
    mode_u = str(target_mode or "CLOTHING").upper()
    if mode_u not in WRINKLE_TARGET_MODES:
        raise ValueError("Unsupported wrinkle target_mode %r" % target_mode)

    vc = _shape_key_coords(obj, compress_shape_key)
    if compress_shape_key and vc is None:
        raise ValueError("Compress shape key %r was not found on %r" % (compress_shape_key, obj.name))
    vs = _shape_key_coords(obj, stretch_shape_key)
    if stretch_shape_key and vs is None:
        raise ValueError("Stretch shape key %r was not found on %r" % (stretch_shape_key, obj.name))
    if vc is None and compress_frame is not None:
        vc = _evaluated_frame_coords(obj, scene, view_layer, compress_frame)
    if vs is None and stretch_frame is not None:
        vs = _evaluated_frame_coords(obj, scene, view_layer, stretch_frame)
    if vc is None or vs is None:
        phys_c, phys_s = solve_physics_wrinkle_states(
            verts_rest, edges, tris, fabric_preset=fabric_preset or "COTTON_POPLIN", sim_steps=sim_steps,
        )
        vc = vc if vc is not None else phys_c
        vs = vs if vs is not None else phys_s

    bt, bb, bn = compute_vertex_tangent_basis(verts_rest, uvs, tris)
    n_rest_rgba, rest_mean_deg, _ = encode_tangent_space_normals(verts_rest, tris, bt, bb, bn)
    n_comp_rgba, comp_mean_deg, comp_max_deg = encode_tangent_space_normals(vc, tris, bt, bb, bn)
    n_str_rgba, str_mean_deg, _ = encode_tangent_space_normals(vs, tris, bt, bb, bn)
    ao_rgba = compute_wrinkle_crease_ao(vc, edges, tris)
    reg_rgba = compute_regional_wrinkle_mask(verts_rest, target_mode=mode_u)
    _write_region_color_attribute(obj, reg_rgba)

    prefix = _clean_asset_prefix(obj.name)
    specs = (
        ("normal_rest", "%s_Normal_Rest" % prefix, n_rest_rgba, (0.5, 0.5, 1.0, 1.0)),
        ("normal_compress", "%s_Normal_Compress" % prefix, n_comp_rgba, (0.5, 0.5, 1.0, 1.0)),
        ("normal_stretch", "%s_Normal_Stretch" % prefix, n_str_rgba, (0.5, 0.5, 1.0, 1.0)),
        ("wrinkle_ao", "%s_Wrinkle_AO" % prefix, ao_rgba, (1.0, 1.0, 1.0, 1.0)),
        ("wrinkle_regions_rgba", "%s_Wrinkle_Regions_RGBA" % prefix, reg_rgba, (0.0, 0.0, 0.0, 0.0)),
    )
    image_names = {}
    for key, img_title, v_rgba, def_col in specs:
        buf = rasterize_uv_attribute(uvs, tris, v_rgba, res, res, default_rgba=def_col)
        img = _write_rgba_to_blender_image(img_title, buf, non_color=True, pack_image=pack_images, track_id=track_id)
        image_names[key] = img.name

    return {
        "uv_map": uv_name, "resolution": res, "image_names": image_names,
        "rest_normal_tilt_deg": round(rest_mean_deg, 4),
        "compress_normal_mean_deg": round(comp_mean_deg, 4),
        "compress_normal_max_deg": round(comp_max_deg, 4),
        "stretch_normal_mean_deg": round(str_mean_deg, 4),
    }


def _clean_asset_prefix(name):
    raw = str(name or "Mesh")
    if raw.startswith("__angelo_copy_"):
        parts = raw.split("_", 4)
        if len(parts) == 5 and parts[4]:
            raw = parts[4]
    return raw[:28]


def _material_tree(context, mat):
    if context is not None:
        return _ensure_node_tree(context, mat)
    if not mat.use_nodes:
        mat.use_nodes = True
    return mat.node_tree


def _find_or_create_material(obj, context=None, track_id=None):
    mat = next((m for m in obj.data.materials if m is not None), None)
    if mat is None:
        mat = bpy.data.materials.new("%s_Wrinkle_Mat" % _clean_asset_prefix(obj.name))
        if track_id is not None:
            track_id(mat)
        tree = _material_tree(context, mat)
        if not any(n.type == "BSDF_PRINCIPLED" for n in tree.nodes):
            bsdf = tree.nodes.new("ShaderNodeBsdfPrincipled")
            out = next((n for n in tree.nodes if n.type == "OUTPUT_MATERIAL"), None) or tree.nodes.new("ShaderNodeOutputMaterial")
            tree.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
        material_display_sync.sync(mat, material_display_sync.CREATED)
        if not obj.data.materials:
            obj.data.materials.append(mat)
        else:
            obj.data.materials[0] = mat
    return mat


def wire_wrinkle_blending_shader(
    obj, image_names, *, uv_name="UVMap", compress_strength=1.0, stretch_strength=0.7,
    wrinkle_ao_strength=0.45, region_gains=(1.0, 1.0, 1.0, 1.0), context=None, track_id=None,
):
    """Wire live tension- and region-mask-driven wrinkle normal & AO blending into ``obj``'s active material."""
    mat = _find_or_create_material(obj, context=context, track_id=track_id)
    tree = _material_tree(context, mat)
    nodes, links = tree.nodes, tree.links
    # Unwrap prior AngeloWrinkle_WrinkleAO so repeated bakes preserve the artist's Base Color link/value.
    prev_ao = nodes.get("AngeloWrinkle_WrinkleAO")
    if prev_ao is not None and "A" in prev_ao.inputs and "Result" in prev_ao.outputs:
        orig_a_sock = prev_ao.inputs["A"].links[0].from_socket if prev_ao.inputs["A"].is_linked else None
        orig_a_val = tuple(prev_ao.inputs["A"].default_value) if orig_a_sock is None else None
        for lk in list(prev_ao.outputs["Result"].links):
            to_sock = lk.to_socket
            links.remove(lk)
            if orig_a_sock is not None:
                links.new(orig_a_sock, to_sock)
            elif orig_a_val is not None and hasattr(to_sock, "default_value"):
                to_sock.default_value = orig_a_val
    for n in [node for node in nodes if node.name.startswith("AngeloWrinkle_")]:
        nodes.remove(n)

    def _new(bl_id, suffix):
        node = nodes.new(bl_id)
        node.name = "AngeloWrinkle_%s" % suffix
        return node

    uv_n = _new("ShaderNodeUVMap", "UV")
    uv_n.uv_map = uv_name
    attr_c, attr_s = _new("ShaderNodeAttribute", "AttrCompress"), _new("ShaderNodeAttribute", "AttrStretch")
    attr_c.attribute_name, attr_s.attribute_name = ATTR_TENSION_COMPRESS, ATTR_TENSION_STRETCH

    def _tex(key, suffix):
        tn = _new("ShaderNodeTexImage", suffix)
        if (img := bpy.data.images.get(image_names.get(key, ""))) is not None:
            tn.image = img
        links.new(uv_n.outputs["UV"], tn.inputs["Vector"])
        return tn

    t_rest, t_comp = _tex("normal_rest", "TexRest"), _tex("normal_compress", "TexCompress")
    t_str, t_ao, t_reg = _tex("normal_stretch", "TexStretch"), _tex("wrinkle_ao", "TexAO"), _tex("wrinkle_regions_rgba", "TexRegions")

    # Wire 4-channel RGBA regional mask gains so clothing/facial zones modulate tension independently.
    rg = ([max(0.0, min(2.0, float(x))) for x in (region_gains or (1.0, 1.0, 1.0, 1.0))] + [1.0] * 4)[:4]
    sep = _new("ShaderNodeSeparateColor", "SepRegions")
    links.new(t_reg.outputs["Color"], sep.inputs["Color"])
    reg_sum = None
    for idx, (rsock, gain) in enumerate(zip((sep.outputs["Red"], sep.outputs["Green"], sep.outputs["Blue"], t_reg.outputs["Alpha"]), rg)):
        rm = _new("ShaderNodeMath", "RegMul%d" % idx)
        rm.operation, rm.inputs[1].default_value = "MULTIPLY", gain
        links.new(rsock, rm.inputs[0])
        if reg_sum is None:
            reg_sum = rm.outputs["Value"]
        else:
            ra = _new("ShaderNodeMath", "RegAdd%d" % idx)
            ra.operation = "ADD"
            links.new(reg_sum, ra.inputs[0])
            links.new(rm.outputs["Value"], ra.inputs[1])
            reg_sum = ra.outputs["Value"]
    reg_clamp = _new("ShaderNodeMath", "RegGainClamp")
    reg_clamp.operation, reg_clamp.use_clamp, reg_clamp.inputs[1].default_value = "MINIMUM", True, 2.0
    links.new(reg_sum, reg_clamp.inputs[0])

    def _scaled_mix(attr_node, strength, suffix, sock_a, sock_b, blend="MIX", use_region=True):
        mul = _new("ShaderNodeMath", "Mul%s" % suffix)
        mul.operation, mul.use_clamp = "MULTIPLY", True
        links.new(attr_node.outputs["Fac"], mul.inputs[0])
        mul.inputs[1].default_value = max(0.0, min(2.0, float(strength)))
        fac_out = mul.outputs["Value"]
        if use_region:
            rmul = _new("ShaderNodeMath", "RegMod%s" % suffix)
            rmul.operation, rmul.use_clamp = "MULTIPLY", True
            links.new(fac_out, rmul.inputs[0])
            links.new(reg_clamp.outputs["Value"], rmul.inputs[1])
            fac_out = rmul.outputs["Value"]
        mix = _new("ShaderNodeMix", "Mix%s" % suffix)
        mix.data_type, mix.blend_type, mix.clamp_factor = "RGBA", blend, True
        links.new(fac_out, mix.inputs["Factor"])
        if sock_a is not None:
            links.new(sock_a, mix.inputs["A"])
        links.new(sock_b, mix.inputs["B"])
        return mix

    mix_c = _scaled_mix(attr_c, compress_strength, "Compress", t_rest.outputs["Color"], t_comp.outputs["Color"])
    mix_s = _scaled_mix(attr_s, stretch_strength, "Stretch", mix_c.outputs["Result"], t_str.outputs["Color"])

    nmap = _new("ShaderNodeNormalMap", "NormalMap")
    nmap.space, nmap.uv_map = "TANGENT", uv_name
    nmap.inputs["Strength"].default_value = 1.0
    links.new(mix_s.outputs["Result"], nmap.inputs["Color"])

    wired_bsdfs = 0
    for node in nodes:
        if node.type in ("BSDF_PRINCIPLED", "BSDF_TOON") and "Normal" in node.inputs:
            links.new(nmap.outputs["Normal"], node.inputs["Normal"])
            wired_bsdfs += 1

    ao_str = max(0.0, min(1.0, float(wrinkle_ao_strength)))
    if ao_str > 1e-4:
        bsdf_p = next((n for n in nodes if n.type == "BSDF_PRINCIPLED" and "Base Color" in n.inputs), None)
        if bsdf_p is not None:
            bc_in = bsdf_p.inputs["Base Color"]
            prev_sock = bc_in.links[0].from_socket if bc_in.is_linked else None
            mix_ao = _scaled_mix(attr_c, ao_str, "WrinkleAO", prev_sock, t_ao.outputs["Color"], blend="MULTIPLY")
            if prev_sock is None:
                mix_ao.inputs["A"].default_value = tuple(bc_in.default_value)
            links.new(mix_ao.outputs["Result"], bc_in)

    _new("NodeFrame", "Frame").label = WRINKLE_SHADER_FRAME_NAME
    material_display_sync.sync(mat, material_display_sync.EDITED)
    return mat.name, wired_bsdfs


def run_wrinkle_pipeline(
    obj, *, operation="FULL_PIPELINE", target_mode="CLOTHING", resolution=512, tension_sensitivity=3.0,
    compress_normal_strength=1.0, stretch_normal_strength=0.7, wrinkle_ao_strength=0.45, sim_steps=14,
    fabric_preset=None, compress_shape_key=None, stretch_shape_key=None, compress_frame=None, stretch_frame=None,
    region_gains=(1.0, 1.0, 1.0, 1.0), pack_images=True, context=None, track_id=None, scene=None,
    view_layer=None, defer_modifier_to_commit=False,
):
    """Execute requested Dynamic Wrinkle & Tension Maps stage(s) and return quantitative metrics."""
    if obj is None or obj.type != "MESH" or obj.data is None:
        raise ValueError("Dynamic wrinkle maps requires a MESH target")
    op_u = str(operation or "FULL_PIPELINE").strip().upper()
    if op_u not in WRINKLE_MAP_OPERATIONS:
        raise ValueError("Unsupported wrinkle maps operation %r" % operation)
    if not obj.data.polygons:
        raise ValueError("Target mesh %r has no faces" % obj.name)

    edge_count, mod_name = 0, ""
    if op_u in ("INSTALL_TENSION", "FULL_PIPELINE"):
        mod, _ng, edge_count = install_tension_geonodes_modifier(obj, sensitivity=tension_sensitivity, track_id=track_id)
        mod_name = mod.name

    bake_info, image_names, uv_name = {}, {}, _ensure_uv_map(obj)
    if op_u in ("BAKE_PHYSICS_WRINKLES", "FULL_PIPELINE"):
        bake_info = bake_wrinkle_maps_to_images(
            obj, target_mode=target_mode, resolution=resolution, sim_steps=sim_steps, fabric_preset=fabric_preset,
            compress_shape_key=compress_shape_key, stretch_shape_key=stretch_shape_key, compress_frame=compress_frame,
            stretch_frame=stretch_frame, scene=scene, view_layer=view_layer, pack_images=pack_images, track_id=track_id,
        )
        image_names, uv_name = bake_info["image_names"], bake_info["uv_map"]
    elif WRINKLE_PACK_PROP in obj.data:
        try:
            prev = json.loads(str(obj.data[WRINKLE_PACK_PROP]))
            image_names, uv_name = dict(prev.get("textures") or {}), str(prev.get("uv_map") or uv_name)
        except (ValueError, TypeError):
            pass

    mat_name, wired_bsdfs = "", 0
    if op_u in ("WIRE_SHADER", "FULL_PIPELINE"):
        mat_name, wired_bsdfs = wire_wrinkle_blending_shader(
            obj, image_names, uv_name=uv_name, compress_strength=compress_normal_strength,
            stretch_strength=stretch_normal_strength, wrinkle_ao_strength=wrinkle_ao_strength,
            region_gains=region_gains, context=context, track_id=track_id,
        )

    manifest = build_wrinkle_pack_manifest(
        _clean_asset_prefix(obj.name), target_mode=target_mode, uv_map=uv_name, resolution=bake_info.get("resolution", resolution),
        tension_sensitivity=tension_sensitivity, compress_strength=compress_normal_strength,
        stretch_strength=stretch_normal_strength, wrinkle_ao_strength=wrinkle_ao_strength,
        region_gains=region_gains, image_names=image_names,
    )
    obj.data[WRINKLE_PACK_PROP] = json.dumps(manifest)

    rest_max_compress = rest_max_stretch = 0.0
    if WRINKLE_MOD_NAME in obj.modifiers:
        vl = view_layer or (scene.view_layers[0] if scene is not None and scene.view_layers else None)
        dg = (vl.update() or vl.depsgraph) if vl is not None else bpy.context.evaluated_depsgraph_get()
        ev = obj.evaluated_get(dg)
        em = ev.to_mesh()
        try:
            ac, as_ = em.attributes.get(ATTR_TENSION_COMPRESS), em.attributes.get(ATTR_TENSION_STRETCH)
            if ac is not None and len(ac.data):
                rest_max_compress = max(float(d.value) for d in ac.data)
            if as_ is not None and len(as_.data):
                rest_max_stretch = max(float(d.value) for d in as_.data)
        finally:
            ev.to_mesh_clear()
        if defer_modifier_to_commit and op_u in ("INSTALL_TENSION", "FULL_PIPELINE"):
            if (mod_tmp := obj.modifiers.get(WRINKLE_MOD_NAME)) is not None:
                obj.modifiers.remove(mod_tmp)

    return {
        "wrinkle_operation": op_u, "target_mode": str(target_mode).upper(),
        "tension_modifier": mod_name or (WRINKLE_MOD_NAME if WRINKLE_MOD_NAME in obj.modifiers else ""),
        "rest_edges_baked": int(edge_count),
        "rest_max_compress": round(rest_max_compress, 5), "rest_max_stretch": round(rest_max_stretch, 5),
        "uv_map": uv_name, "resolution": int(bake_info.get("resolution", resolution)),
        "images_baked": len(image_names), "image_names": image_names,
        "compress_normal_mean_deg": bake_info.get("compress_normal_mean_deg", 0.0),
        "compress_normal_max_deg": bake_info.get("compress_normal_max_deg", 0.0),
        "material": mat_name, "wired_bsdfs": int(wired_bsdfs),
    }


def export_wrinkle_pack_files(obj, out_dir):
    """Export baked wrinkle PNG textures and engine shader JSON manifest into ``out_dir``."""
    from . import owned_paths

    if obj is None or obj.data is None or WRINKLE_PACK_PROP not in obj.data:
        raise ValueError("Bake dynamic wrinkle maps on the active mesh before exporting")
    manifest = json.loads(str(obj.data[WRINKLE_PACK_PROP]))
    out_path = Path(bpy.path.abspath(str(out_dir)))
    owned_paths.require_writable(out_path)
    out_path.mkdir(parents=True, exist_ok=True)

    written = {}
    for slot, img_name in (manifest.get("textures") or {}).items():
        img = bpy.data.images.get(img_name)
        if img is None:
            continue
        dst = out_path / ("%s.png" % slot)
        owned_paths.require_writable(dst)
        prev_fmt, prev_fp = img.file_format, img.filepath_raw
        img.file_format = "PNG"
        img.filepath_raw = str(dst)
        img.save()
        img.file_format, img.filepath_raw = prev_fmt, prev_fp
        written[slot] = dst.name

    manifest_out = dict(manifest)
    manifest_out["exported_files"] = written
    manifest_file = out_path / "wrinkle_pack.json"
    owned_paths.require_writable(manifest_file)
    manifest_file.write_text(json.dumps(manifest_out, indent=2), encoding="utf-8")
    return {"directory": str(out_path), "files": list(written.values()) + ["wrinkle_pack.json"]}
