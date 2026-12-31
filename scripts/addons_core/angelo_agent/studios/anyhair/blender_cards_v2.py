# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender 5.3 Hair Cards v2 mesh builder, crease-split normals, packed atlases & glTF 2.0 shaders."""

import json
import bmesh
import bpy
import numpy as np

from ... import color_spaces
from ...hair_card_shader import HC_IMG_PROP, HC_MAT_PROP, HC_SLOT_PROP, _ensure_gltf_output_group
from ...hair_card_studio_spec import HAIR_CARD_ATLAS_PROP
from .ctypes_abi import AH_CARD_V2_RANGE_LOFT_CAPS

_SOLID_ROLE_PALETTE = (
    (0.45, 0.78, 0.94, 1.0),  # 0: Base / Inner shell
    (0.97, 0.85, 0.51, 1.0),  # 1: Primary silhouette / Anime blades
    (0.94, 0.56, 0.68, 1.0),  # 2: Detail / Accent
    (0.64, 0.88, 0.58, 1.0),  # 3: Flyaway / Halo
)
_SOLID_ROLE_LABELS = {0: "Base Layer", 1: "Primary Blades", 2: "Detail Strands", 3: "Flyaways"}
_SOLID_ROLE_HEX = {0: "#72C8F0", 1: "#F7D982", 2: "#F08FAD", 3: "#A3E094"}


def _xform_pts(pts, mat4):
    arr = np.asarray(pts, dtype=np.float64)
    if mat4 is None or len(arr) == 0:
        return arr.astype(np.float32)
    return (arr @ mat4[:3, :3].T + mat4[:3, 3][None, :]).astype(np.float32)


def _xform_nrms(nrms, mat4):
    arr = np.asarray(nrms, dtype=np.float64)
    if mat4 is None or len(arr) == 0:
        return arr.astype(np.float32)
    inv_t = np.linalg.inv(mat4[:3, :3]).T
    out = arr @ inv_t.T
    ln = np.linalg.norm(out, axis=-1, keepdims=True)
    return (out / np.maximum(ln, 1e-8)).astype(np.float32)


def materialize_cards_v2_mesh(me, solved, *, world_to_local=None):
    """Populate a Blender ``Mesh`` with Cards v2 geometry, crease-split custom normals, UVs, Color & SolidLayer."""
    verts = _xform_pts(solved["vertices"], world_to_local)
    normals = _xform_nrms(solved["normals"], world_to_local)
    colors = np.clip(np.asarray(solved["colors"], dtype=np.float32), 0.0, 1.0)
    ranges = solved["card_ranges"]
    quads = np.asarray(solved["quads"], dtype=np.int32)
    indices = np.asarray(solved["indices"], dtype=np.int32)
    quad_uv = np.asarray(solved["quad_index_uv"], dtype=np.float32)
    index_uv = np.asarray(solved["index_uv"], dtype=np.float32)

    use_quads = len(quads) > 0
    mixed = any((int(r["flags"]) & AH_CARD_V2_RANGE_LOFT_CAPS) != 0 for r in ranges)
    face_spans = []
    if mixed:
        idx_parts, uv_parts, size_parts = [], [], []
        f_cur = 0
        for rec in ranges:
            q, qc = int(rec["first_quad_index"]), int(rec["quad_index_count"])
            t = int(rec["first_index"]) + (qc // 4) * 6
            t_end = int(rec["first_index"]) + int(rec["index_count"])
            if qc > 0:
                idx_parts.append(quads[q // 4:(q + qc) // 4].ravel())
                uv_parts.append(quad_uv[q:q + qc])
                size_parts.append(np.full(qc // 4, 4, dtype=np.int32))
            if t_end > t:
                idx_parts.append(indices[t // 3:t_end // 3].ravel())
                uv_parts.append(index_uv[t:t_end])
                size_parts.append(np.full((t_end - t) // 3, 3, dtype=np.int32))
            n_f = (qc // 4) + max(0, (t_end - t) // 3)
            face_spans.append((f_cur, f_cur + n_f))
            f_cur += n_f
        loop_sizes = np.concatenate(size_parts)
        loop_vids = np.concatenate(idx_parts).astype(np.int32)
        loop_uv = np.concatenate(uv_parts).astype(np.float32)
        loop_starts = np.r_[0, np.cumsum(loop_sizes[:-1], dtype=np.int32)].astype(np.int32)
    else:
        corners = 4 if use_quads else 3
        loop_vids = (quads if use_quads else indices).ravel().astype(np.int32)
        loop_uv = (quad_uv if use_quads else index_uv).astype(np.float32)
        face_count = len(loop_vids) // corners
        loop_sizes = np.full(face_count, corners, dtype=np.int32)
        loop_starts = np.arange(0, len(loop_vids), corners, dtype=np.int32)
        for rec in ranges:
            fi = int(rec["first_quad_index" if use_quads else "first_index"]) // corners
            cnt = int(rec["quad_index_count" if use_quads else "index_count"]) // corners
            face_spans.append((fi, fi + cnt))

    v_count = len(verts)
    f_count = len(loop_starts)
    me.clear_geometry()
    me.vertices.add(v_count)
    me.vertices.foreach_set("co", verts.ravel())
    me.loops.add(len(loop_vids))
    me.loops.foreach_set("vertex_index", loop_vids)
    me.polygons.add(f_count)
    me.polygons.foreach_set("loop_start", loop_starts)
    me.polygons.foreach_set("use_smooth", np.ones(f_count, dtype=bool))
    me.update(calc_edges=True)

    # Split knife-edge antiparallel creases (essential for sharp VRoid anime blades without zero normals).
    bm = bmesh.new()
    try:
        bm.from_mesh(me)
        bm.faces.ensure_lookup_table()
        bm.normal_update()
        split_any = False
        for edge in bm.edges:
            if len(edge.link_faces) == 2 and edge.link_faces[0].normal.dot(edge.link_faces[1].normal) < -0.35:
                edge.smooth = False
                split_any = True
        for vert in bm.verts:
            if vert.normal.length < 0.05:
                for edge in vert.link_edges:
                    if edge.smooth:
                        edge.smooth = False
                        split_any = True
        if split_any:
            bm.to_mesh(me)
            me.update()
    finally:
        bm.free()

    uv_layer = me.uv_layers.get("UVMap") or me.uv_layers.new(name="UVMap")
    uv_layer.active = True
    uv_layer.active_render = True
    if len(loop_uv) == len(uv_layer.data):
        uv_layer.uv.foreach_set("vector", loop_uv.ravel())

    nl = np.linalg.norm(normals, axis=1, keepdims=True)
    safe_n = np.where(nl > 1e-6, normals / np.maximum(nl, 1e-6), np.array([0.0, 0.0, 1.0], dtype=np.float32))
    if mixed:
        def_ln = np.empty((len(me.loops), 3), dtype=np.float32)
        me.corner_normals.foreach_get("vector", def_ln.ravel())
        pn = np.empty((f_count, 3), dtype=np.float32)
        me.polygons.foreach_get("normal", pn.ravel())
        pl_faces = np.repeat(pn, loop_sizes, axis=0)
        is_body = np.repeat(loop_sizes == 4, loop_sizes)
        bn = def_ln.copy()
        bn[is_body] = 0.70 * bn[is_body] + 0.06 * pl_faces[is_body] + 0.24 * safe_n[loop_vids[is_body]]
        bl = np.linalg.norm(bn, axis=1, keepdims=True)
        bn = np.where(bl > 1e-6, bn / np.maximum(bl, 1e-6), safe_n[loop_vids])
        me.normals_split_custom_set(bn)
    else:
        me.normals_split_custom_set_from_vertices(safe_n)

    loop_colors = colors[loop_vids]
    col_attr = me.color_attributes.get("Color") or me.color_attributes.new(name="Color", type="BYTE_COLOR", domain="CORNER")
    col_attr.data.foreach_set("color", loop_colors.ravel())
    me.color_attributes.active_color = col_attr
    me.color_attributes.render_color_index = list(me.color_attributes).index(col_attr)

    face_layer = np.zeros(f_count, dtype=np.int32)
    face_tile = np.zeros(f_count, dtype=np.int32)
    face_card = np.zeros(f_count, dtype=np.int32)
    face_lock = np.zeros(f_count, dtype=np.int32)
    face_tip = np.zeros(f_count, dtype=np.int32)
    face_tube = np.zeros(f_count, dtype=np.int32)
    for ci, rec in enumerate(ranges):
        lo, hi = face_spans[ci]
        if 0 <= lo < hi <= f_count:
            face_layer[lo:hi] = int(rec["layer_role"])
            face_tile[lo:hi] = int(rec["tile_index"])
            face_card[lo:hi] = ci
            face_lock[lo:hi] = int(rec["structural_lock_id"])
            face_tip[lo:hi] = int(rec["tip_archetype"])
            face_tube[lo:hi] = int(rec["is_closed_tube"])

    pal = np.asarray(_SOLID_ROLE_PALETTE, dtype=np.float32)
    loop_sol = np.repeat(pal[np.clip(face_layer, 0, len(pal) - 1)], loop_sizes, axis=0)
    sol_attr = me.color_attributes.get("SolidLayer") or me.color_attributes.new(name="SolidLayer", type="BYTE_COLOR", domain="CORNER")
    sol_attr.data.foreach_set("color", loop_sol.ravel())

    for aname, arr in (
        ("card_layer", face_layer), ("card_tile", face_tile), ("card_id", face_card),
        ("structural_lock_id", face_lock), ("card_tip_archetype", face_tip), ("card_is_closed_tube", face_tube),
    ):
        a = me.attributes.get(aname) or me.attributes.new(name=aname, type="INT", domain="FACE")
        a.data.foreach_set("value", arr)

    present_roles = sorted(int(r) for r in np.unique(face_layer).tolist())
    solid_legend = {_SOLID_ROLE_LABELS.get(r, f"Layer {r}"): _SOLID_ROLE_HEX.get(r, "#F7D982") for r in present_roles}
    return {
        "faces": f_count,
        "tris": int(np.sum(np.where(loop_sizes == 4, 2, 1))),
        "cards": len(ranges),
        "solid_legend": solid_legend,
        "closed_tubes": sum(1 for r in ranges if r["is_closed_tube"]),
    }


def _pack_rgba8_plane(name, plane, *, srgb=False, stage=None, keep_images=None, on_alloc=None):
    px = np.asarray(plane["pixels"], dtype=np.uint8)
    h, w = int(plane["height"]), int(plane["width"])
    img = bpy.data.images.new(name, width=w, height=h, alpha=True, float_buffer=False)
    if on_alloc is not None:
        on_alloc("image", img)
    if stage is not None and hasattr(stage, "track_id"):
        stage.track_id(img)
    img.alpha_mode = "CHANNEL_PACKED"
    if srgb:
        color_spaces.mark_srgb(img.colorspace_settings)
    else:
        color_spaces.mark_stored(img.colorspace_settings)
    img.pixels.foreach_set((px.astype(np.float32) * (1.0 / 255.0)).ravel())
    img.update()
    try:
        img.pack()
    except RuntimeError as exc:
        raise RuntimeError(f"Cards v2 atlas image '{name}' failed to pack: {exc}") from exc
    if not img.packed_files:
        raise RuntimeError(f"Cards v2 atlas image '{name}' is not packed after img.pack()")
    img[HC_IMG_PROP] = True
    if keep_images is not None:
        keep_images.append(img.name)
    return img


def build_cards_v2_material(name, solved, *, shader_profile="PORTABLE", stage=None, keep_images=None, on_alloc=None):
    """Build glTF 2.0 verified Blender 5.3 material for Cards v2 (OPAQUE anime blades or MASK alpha strips)."""
    planes = solved.get("atlas_planes") or {}
    is_opaque = str(solved.get("material_mode", "")).upper() == "OPAQUE"
    stem = name[:26]
    has_baked_ao = bool(solved.get("has_baked_ao"))
    im_alb = _pack_rgba8_plane(f"{stem}_Albedo", planes["albedo_alpha"], srgb=True, stage=stage, keep_images=keep_images, on_alloc=on_alloc) if "albedo_alpha" in planes else None
    im_nrm = _pack_rgba8_plane(f"{stem}_Normal", planes["normal_flow"], srgb=False, stage=stage, keep_images=keep_images, on_alloc=on_alloc) if "normal_flow" in planes else None
    im_dat = _pack_rgba8_plane(f"{stem}_Data", planes["attr_id_depth"], srgb=False, stage=stage, keep_images=keep_images, on_alloc=on_alloc) if (has_baked_ao and "attr_id_depth" in planes) else None

    mat = bpy.data.materials.new(name)
    if on_alloc is not None:
        on_alloc("material", mat)
    if stage is not None and hasattr(stage, "track_id"):
        stage.track_id(mat)
    if mat.node_tree is None:
        mat.use_nodes = True
    mat.use_backface_culling = False
    if hasattr(mat, "surface_render_method"):
        mat.surface_render_method = "DITHERED"
    mat[HC_MAT_PROP] = "TEXTURED"
    mat[HAIR_CARD_ATLAS_PROP] = json.dumps(
        {"maps": {"cards_v2": True, "mode": "OPAQUE" if is_opaque else "ALPHA", "cutoff": 0.0 if is_opaque else 0.36}},
        separators=(",", ":"),
    )

    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    out.location = (620, 120)
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.location = (280, 120)
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    bsdf.inputs["Roughness"].default_value = 0.42 if is_opaque else 0.48
    if "Specular IOR Level" in bsdf.inputs:
        bsdf.inputs["Specular IOR Level"].default_value = 0.36 if is_opaque else 0.32
    if "Coat Weight" in bsdf.inputs:
        bsdf.inputs["Coat Weight"].default_value = 0.14 if is_opaque else 0.08
    if str(shader_profile).upper() == "BEAUTY" and "Anisotropic" in bsdf.inputs:
        bsdf.inputs["Anisotropic"].default_value = 0.50

    vc = nt.nodes.new("ShaderNodeVertexColor")
    vc.layer_name = "Color"
    vc.location = (-440, 80)

    if im_alb is not None:
        t_bc = nt.nodes.new("ShaderNodeTexImage")
        t_bc.name, t_bc.label, t_bc.image = "HC_BaseColor", "Cards v2 BaseColor", im_alb
        t_bc[HC_SLOT_PROP] = "BASE_COLOR"
        t_bc.location = (-440, 320)
        mix = nt.nodes.new("ShaderNodeMix")
        mix.data_type, mix.blend_type = "RGBA", "MULTIPLY"
        mix.inputs["Factor"].default_value = 1.0
        mix.location = (-60, 240)
        nt.links.new(t_bc.outputs["Color"], mix.inputs[6])
        nt.links.new(vc.outputs["Color"], mix.inputs[7])
        nt.links.new(mix.outputs[2], bsdf.inputs["Base Color"])
        if not is_opaque:
            m_clip = nt.nodes.new("ShaderNodeMath")
            m_clip.operation = "GREATER_THAN"
            m_clip.inputs[1].default_value = 0.36
            m_clip.location = (-60, 20)
            nt.links.new(t_bc.outputs["Alpha"], m_clip.inputs[0])
            nt.links.new(m_clip.outputs["Value"], bsdf.inputs["Alpha"])
    else:
        nt.links.new(vc.outputs["Color"], bsdf.inputs["Base Color"])

    if im_nrm is not None:
        t_n = nt.nodes.new("ShaderNodeTexImage")
        t_n.name, t_n.label, t_n.image = "HC_Normal", "Cards v2 Normal", im_nrm
        t_n[HC_SLOT_PROP] = "NORMAL"
        t_n.location = (-440, -240)
        nm = nt.nodes.new("ShaderNodeNormalMap")
        nm.inputs["Strength"].default_value = 0.32 if is_opaque else 0.62
        nm.location = (-60, -240)
        nt.links.new(t_n.outputs["Color"], nm.inputs["Color"])
        nt.links.new(nm.outputs["Normal"], bsdf.inputs["Normal"])

    # Connect glTF Occlusion ONLY when the data plane carries genuine baked root-to-tip AO
    # (never allocate or wire raw normalized card depth as ambient occlusion).
    if im_dat is not None and has_baked_ao:
        t_d = nt.nodes.new("ShaderNodeTexImage")
        t_d.name, t_d.label, t_d.image = "HC_Data", "Cards v2 Root AO", im_dat
        t_d[HC_SLOT_PROP] = "ORM"
        t_d.location = (-440, -500)
        sep = nt.nodes.new("ShaderNodeSeparateColor")
        sep.location = (-160, -500)
        nt.links.new(t_d.outputs["Color"], sep.inputs["Color"])
        gltf_grp = nt.nodes.new("ShaderNodeGroup")
        gltf_grp.node_tree = _ensure_gltf_output_group(stage=stage, on_alloc=on_alloc)
        gltf_grp.location = (280, -220)
        nt.links.new(sep.outputs["Blue"], gltf_grp.inputs["Occlusion"])

    atlas_meta = {
        "alpha_mode": "OPAQUE" if is_opaque else "MASK",
        "alpha_cutoff": 0.0 if is_opaque else 0.36,
        "mip_stats": {"max_mip_drift_pct": 0.0},
    }
    return mat, atlas_meta
