# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender runtime kernels for procedural textile PBR baking & garment fit-map diagnostics.

Reuses Angelo's packed-image, atomic symlink-safe export & glTF AO shader helpers from
``image_to_pbr_*`` so baked textile materials carry deterministic packed revision digests,
stay isolated during staged commits, never clobber hand-authored shaders, and obey path confinement.
"""

import hashlib
import json
import re

import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree
import numpy as np

from . import (
    cloth_body_eval as cbe,
    garment_textile_math as tmath,
    image_to_pbr_blender as i2b,
    image_to_pbr_filters as i2f,
    image_to_pbr_ops as i2o,
    image_to_pbr_shader as i2s,
    material_display_sync as display,
)
from .char_studio_spec import FIT_MAP_ATTR_DEFAULT, TEXTILE_PROP, WEAVE_PRESET_SPECS
from .image_to_pbr_spec import IMAGE_TO_PBR_PROP
from .refusal_codes import RefusalError
from .v300_path_guard import require_write_path, safe_filename

SHEER_ATTR_NAME = "Angelo_SheerCoverage"
_STAGE_COPY_RE = re.compile(r"^__angelo_copy_[0-9a-f]+_")


def _require_editable_mesh(obj, label):
    if obj is None or obj.type != "MESH" or obj.data is None:
        raise RefusalError(f"{label} requires a MESH object", code="VALIDATION")
    if obj.library or getattr(obj, "override_library", None) or obj.data.library or getattr(obj.data, "override_library", None):
        raise RefusalError(f"{label} cannot edit linked or library-override mesh '{obj.name}'", code="UNSUPPORTED")
    if getattr(obj, "mode", "OBJECT") != "OBJECT" or getattr(obj.data, "is_editmode", False):
        raise RefusalError(f"{label} requires Object Mode on '{obj.name}' (exit Edit/Sculpt mode first)", code="VALIDATION")
    if obj.data.users - int(bool(obj.data.use_fake_user)) > 1:
        raise RefusalError(f"{label} requires single-user mesh data on '{obj.name}'", code="VALIDATION")
    if len(obj.data.vertices) < 3:
        raise RefusalError(f"{label} requires a mesh with at least 3 vertices", code="VALIDATION")
    if abs(float(obj.matrix_world.determinant())) < 1e-12:
        raise RefusalError(f"{label} requires an invertible transform (non-zero scale) on '{obj.name}'", code="VALIDATION")


def _clean_stem(obj_name, wtype):
    """Strip staging prefix and append short hash so CJK/long names never collide or leak stage names."""
    live = _STAGE_COPY_RE.sub("", str(obj_name or "Textile"))
    digest = hashlib.sha1(live.encode("utf-8", errors="replace")).hexdigest()[:6]
    base = safe_filename(live, fallback="Textile")[:30]
    wt = safe_filename(str(wtype).lower(), fallback="weave")[:14]
    return f"{base}_{digest}_{wt}"


def _mesh_world_verts_and_edges(obj, *, eval_shape_keys=True):
    mesh = obj.data
    n_v = len(mesh.vertices)
    if eval_shape_keys and getattr(mesh, "shape_keys", None) is not None:
        local_co, _ = cbe.eval_shape_key_rest_local(obj)
        verts = np.asarray(local_co, dtype=np.float64)
    else:
        co = np.empty(n_v * 3, dtype=np.float64)
        mesh.vertices.foreach_get("co", co)
        verts = co.reshape(n_v, 3)
    mw = np.asarray(obj.matrix_world, dtype=np.float64)
    verts = verts @ mw[:3, :3].T + mw[:3, 3]
    n_e = len(mesh.edges)
    if n_e > 0:
        ev = np.empty(n_e * 2, dtype=np.int32)
        mesh.edges.foreach_get("vertices", ev)
        edges = ev.reshape(n_e, 2)
    else:
        edges = np.zeros((0, 2), dtype=np.int32)
    return verts, edges


def _ensure_target_material(obj, slot_index, mat_name, *, stage=None):
    """Resolve an Angelo-owned textile material or create a fresh private material (never wipes user shaders)."""
    slots = obj.material_slots
    idx = int(slot_index)
    if idx >= len(slots):
        raise RefusalError(f"slot_index {idx} out of range (mesh has {len(slots)} material slots)", code="VALIDATION")
    if idx < 0:
        idx = obj.active_material_index if len(slots) > 0 else -1

    existing = slots[idx].material if (0 <= idx < len(slots)) else None
    # In staged mode ALWAYS allocate a fresh tracked material without MATERIAL_SOURCE so commit retains it!
    # In direct mode only reuse materials already owned by Textile Bake (never clobbering user/I2PBR shaders).
    can_reuse = (
        stage is None and existing is not None
        and not existing.library and not getattr(existing, "override_library", None)
        and existing.users <= 1 and TEXTILE_PROP in existing
    )
    if can_reuse:
        mat = existing
    else:
        mat = bpy.data.materials.new(mat_name)
        mat.use_nodes = True
        if stage is not None and hasattr(stage, "track_id"):
            stage.track_id(mat)
            if mat.node_tree is not None:
                stage.track_id(mat.node_tree)
        if 0 <= idx < len(slots):
            slots[idx].material = mat
        else:
            obj.data.materials.append(mat)
            idx = len(obj.material_slots) - 1
    return mat, idx


def _build_textile_shader(mat, imgs, params, preset, *, uses_alpha=False, has_sheer_attr=False, stage=None):
    """Wire Principled BSDF, UV mapping, NormalMap (Blender 5.3 convention), Sheen, Alpha & glTF AO."""
    if mat.node_tree is None:
        mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()

    out = nt.nodes.new("ShaderNodeOutputMaterial")
    out.name, out.location = "Textile_Output", (560, 120)
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.name, bsdf.location = "Textile_BSDF", (220, 120)
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])

    raw_sheen = params.get("sheen")
    sheen_val = float(preset["sheen"] if raw_sheen is None else raw_sheen)
    wtype = str(params.get("weave_type", "PLAIN_WEAVE")).upper()
    if "Sheen Weight" in bsdf.inputs:
        bsdf.inputs["Sheen Weight"].default_value = sheen_val
    if "Sheen Roughness" in bsdf.inputs:
        bsdf.inputs["Sheen Roughness"].default_value = 0.55
    if "Specular IOR Level" in bsdf.inputs:
        bsdf.inputs["Specular IOR Level"].default_value = 0.36 if wtype == "SATIN" else 0.24
    if "Anisotropic" in bsdf.inputs and wtype == "SATIN":
        bsdf.inputs["Anisotropic"].default_value = 0.80

    tc = nt.nodes.new("ShaderNodeTexCoord")
    tc.name, tc.location = "Textile_TexCoord", (-920, 40)
    mp = nt.nodes.new("ShaderNodeMapping")
    mp.name, mp.location = "Textile_Mapping", (-720, 40)
    uv_s = float(params.get("uv_scale", 1.0))
    mp.inputs["Scale"].default_value = (uv_s, uv_s, 1.0)
    nt.links.new(tc.outputs["UV"], mp.inputs["Vector"])

    def _tex(slot_key, label, img, y_loc):
        node = nt.nodes.new("ShaderNodeTexImage")
        node.name, node.label, node.image = f"Textile_{slot_key}", label, img
        node.location = (-440, y_loc)
        node[i2s.SLOT_PROP] = slot_key
        nt.links.new(mp.outputs["Vector"], node.inputs["Vector"])
        return node

    n_base = _tex("BASE_COLOR", "Textile Base Color", imgs["BASE_COLOR"], 340)
    n_ao = _tex("AO", "Textile AO", imgs["AO"], 100)
    n_rough = _tex("ROUGHNESS", "Textile Roughness", imgs["ROUGHNESS"], -140)
    n_norm = _tex("NORMAL", "Textile Normal", imgs["NORMAL"], -380)

    mix_ao = nt.nodes.new("ShaderNodeMix")
    mix_ao.name, mix_ao.data_type, mix_ao.blend_type = "Textile_AO_Mix", "RGBA", "MULTIPLY"
    mix_ao.location = (-100, 260)
    mix_ao.inputs[0].default_value = 0.35
    nt.links.new(n_base.outputs["Color"], i2s._socket_by_id(mix_ao.inputs, "A_Color", 6))
    nt.links.new(n_ao.outputs["Color"], i2s._socket_by_id(mix_ao.inputs, "B_Color", 7))
    nt.links.new(i2s._socket_by_id(mix_ao.outputs, "Result_Color", 2), bsdf.inputs["Base Color"])

    nt.links.new(n_rough.outputs["Color"], bsdf.inputs["Roughness"])

    nmap = nt.nodes.new("ShaderNodeNormalMap")
    nmap.name, nmap.location = "Textile_NormalMap", (-100, -340)
    nmap.inputs["Strength"].default_value = 1.0
    if hasattr(nmap, "base"):
        nmap.base = "ORIGINAL"
    if hasattr(nmap, "convention"):
        nmap.convention = "DIRECTX" if str(params.get("normal_format", "OPENGL")).upper() == "DIRECTX" else "OPENGL"
    nt.links.new(n_norm.outputs["Color"], nmap.inputs["Color"])
    nt.links.new(nmap.outputs["Normal"], bsdf.inputs["Normal"])

    if uses_alpha or has_sheer_attr:
        alpha_src = n_base.outputs["Alpha"]
        if has_sheer_attr:
            attr = nt.nodes.new("ShaderNodeAttribute")
            attr.name, attr.attribute_name, attr.location = "Textile_SheerAttr", SHEER_ATTR_NAME, (-440, 560)
            mul = nt.nodes.new("ShaderNodeMath")
            mul.name, mul.operation, mul.use_clamp, mul.location = "Textile_SheerMul", "MULTIPLY", True, (-100, 500)
            nt.links.new(alpha_src, mul.inputs[0])
            nt.links.new(attr.outputs["Fac"], mul.inputs[1])
            alpha_src = mul.outputs["Value"]
        nt.links.new(alpha_src, bsdf.inputs["Alpha"])

    i2s._attach_gltf_occlusion(nt, n_ao, stage=stage)
    display.sync(mat, display.EDITED)


def _export_textile_pngs(baked, base_srgb, stem, target_dir, *, pack_orm=True):
    """Atomically write baked textile PNG maps (16-bit Normal, symlink-safe mkstemp) under confinement."""
    target_dir.mkdir(parents=True, exist_ok=True)
    files = {}

    def _write_png(key, arr, *, bit_depth=8):
        raw = np.asarray(arr, dtype=np.float32)
        if raw.ndim == 2:
            rgba = np.ones((raw.shape[0], raw.shape[1], 4), dtype=np.float32)
            rgba[..., 0] = rgba[..., 1] = rgba[..., 2] = raw
        elif raw.shape[2] == 3:
            rgba = np.ones((raw.shape[0], raw.shape[1], 4), dtype=np.float32)
            rgba[..., :3] = raw
        else:
            rgba = raw
        payload = i2f.encode_png_rgba(np.clip(rgba, 0.0, 1.0), flip_y=True, bit_depth=bit_depth)
        dest = i2o._atomic_write_bytes(target_dir / f"{stem}_{key.lower()}.png", payload, overwrite=True)
        files[key] = str(dest)

    _write_png("BASE_COLOR", base_srgb, bit_depth=8)
    _write_png("NORMAL", baked["NORMAL"], bit_depth=16)
    _write_png("ROUGHNESS", baked["ROUGHNESS"], bit_depth=8)
    _write_png("AO", baked["AO"], bit_depth=8)
    if baked["meta"]["uses_alpha"]:
        _write_png("OPACITY", baked["OPACITY"], bit_depth=8)
    if pack_orm and "ORM" in baked:
        _write_png("ORM", baked["ORM"], bit_depth=8)
    return {"output_dir": str(target_dir), "count": len(files), "files": files}


def run_garment_textile_bake(obj, params, *, rest_mesh=None, stage=None):
    """Bake procedural weave/knit/lace/sheer PBR maps onto ``obj`` with zero orphan leaks."""
    _require_editable_mesh(obj, "garment_textile_bake")
    if not len(obj.data.uv_layers):
        raise RefusalError(f"garment_textile_bake requires at least one UV map on '{obj.name}'", code="VALIDATION")
    wtype = str(params.get("weave_type", "PLAIN_WEAVE")).upper()
    if wtype not in WEAVE_PRESET_SPECS:
        raise RefusalError(f"Unknown textile weave_type: {wtype}", code="VALIDATION")
    preset = WEAVE_PRESET_SPECS[wtype]

    # Validate export path BEFORE any scene/material mutation so refused paths never corrupt the scene!
    export_target_dir = None
    if params.get("export_dir"):
        export_target_dir = require_write_path(params["export_dir"], forbid_symlinks=True)

    use_sheer_attr = bool(params.get("strain_reactive_sheer", False))
    if use_sheer_attr and rest_mesh is not None:
        if rest_mesh.type != "MESH" or len(rest_mesh.data.vertices) != len(obj.data.vertices):
            raise RefusalError("rest_mesh must be a MESH with the same vertex count as the garment", code="VALIDATION")

    bake_params = dict(params)
    bake_params["pack_orm"] = bool(export_target_dir is not None and params.get("pack_orm", True))
    bake_params["unit_coverage_alpha"] = use_sheer_attr and (wtype == "HOSIERY_SHEER")
    baked = tmath.bake_textile_pbr_maps(bake_params)

    # Encode linear Base Color RGB to sRGB ONCE so Blender's 8-bit sRGB image and exported PNG match identically!
    base_srgb = baked["BASE_COLOR"].copy()
    base_srgb[..., :3] = i2f.linear_to_srgb(np.clip(base_srgb[..., :3], 0.0, 1.0))

    stem = _clean_stem(obj.name, wtype)
    # Write disk export BEFORE mutating Blender datablocks if requested, so I/O failures leave scene untouched.
    export_res = None
    if export_target_dir is not None:
        export_res = _export_textile_pngs(
            baked, base_srgb, stem, export_target_dir, pack_orm=bool(params.get("pack_orm", True)),
        )

    mat, slot_idx = _ensure_target_material(obj, int(params.get("slot_index", -1)), f"{stem}_Mat", stage=stage)
    old_imgs, old_poms = i2b.collect_owned_resources(mat) if stage is None else ([], [])

    imgs = {}
    for key, arr, non_color, is_float in (
        ("BASE_COLOR", base_srgb, False, False),
        ("NORMAL", baked["NORMAL"], True, True),
        ("ROUGHNESS", baked["ROUGHNESS"], True, False),
        ("AO", baked["AO"], True, False),
    ):
        owned = i2b.find_owned_image(mat, key) if stage is None else None
        imgs[key] = i2b.write_blender_image(
            f"{stem}_{key}", arr,
            non_color=non_color, float_buffer=is_float, pack=True, stage=stage, owned_img=owned,
        )

    sheer_stats = None
    if use_sheer_attr:
        verts, edges = _mesh_world_verts_and_edges(obj)
        rv, _ = _mesh_world_verts_and_edges(rest_mesh) if rest_mesh is not None else (None, None)
        v_strain = tmath.compute_vertex_edge_strain(verts, edges, rest_verts=rv)
        cov = tmath.compute_sheer_strain_coverage(
            v_strain,
            coverage=float(params.get("sheer_coverage", 0.68)),
            clarity=float(params.get("sheer_clarity", 0.55)),
        )
        mesh = obj.data
        attr = mesh.attributes.get(SHEER_ATTR_NAME)
        if attr is None or attr.domain != "POINT" or attr.data_type != "FLOAT":
            if attr is not None:
                mesh.attributes.remove(attr)
            attr = mesh.attributes.new(name=SHEER_ATTR_NAME, type="FLOAT", domain="POINT")
        attr.data.foreach_set("value", np.ascontiguousarray(cov, dtype=np.float32))
        sheer_stats = {
            "attribute": SHEER_ATTR_NAME,
            "strain_reference": "REST" if rv is not None else "MEDIAN_EDGE",
            "min_coverage": round(float(np.min(cov)), 4),
            "mean_coverage": round(float(np.mean(cov)), 4),
            "max_coverage": round(float(np.max(cov)), 4),
        }

    _build_textile_shader(
        mat, imgs, params, preset,
        uses_alpha=baked["meta"]["uses_alpha"], has_sheer_attr=use_sheer_attr, stage=stage,
    )
    i2b.cleanup_orphaned_resources(old_imgs, old_poms, list(imgs.values()), stage=stage)

    if IMAGE_TO_PBR_PROP in mat:
        del mat[IMAGE_TO_PBR_PROP]
    recipe = {
        "weave_type": wtype,
        "resolution": baked["meta"]["resolution"],
        "normal_format": str(params.get("normal_format", "OPENGL")).upper(),
        "uv_scale": float(params.get("uv_scale", 1.0)),
        "maps": {k: im.name for k, im in imgs.items()},
        "meta": baked["meta"],
    }
    mat[TEXTILE_PROP] = json.dumps(recipe, sort_keys=True)

    out = {
        "object": obj.name,
        "material": mat.name,
        "slot_index": slot_idx,
        "weave_type": wtype,
        "maps": recipe["maps"],
        "meta": baked["meta"],
    }
    if sheer_stats is not None:
        out["sheer"] = sheer_stats
    if export_res is not None:
        out["export"] = export_res
    return out


def _build_world_bvh(obj):
    verts, _ = _mesh_world_verts_and_edges(obj, eval_shape_keys=True)
    mesh = obj.data
    mesh.calc_loop_triangles()
    neg_det = float(obj.matrix_world.to_3x3().determinant()) < 0.0
    if neg_det:
        tris = [(lt.vertices[2], lt.vertices[1], lt.vertices[0]) for lt in mesh.loop_triangles]
    else:
        tris = [(lt.vertices[0], lt.vertices[1], lt.vertices[2]) for lt in mesh.loop_triangles]
    if not tris:
        return None
    v_vecs = [Vector((float(p[0]), float(p[1]), float(p[2]))) for p in verts]
    return BVHTree.FromPolygons(v_vecs, tris, all_triangles=True)


def _write_cleared_world_verts(obj, verts_world, old_verts_world):
    """Write clearance-displaced world vertices back to mesh (and propagate to shape keys if present)."""
    mesh = obj.data
    inv_mw = np.asarray(obj.matrix_world.inverted(), dtype=np.float64)
    local_v = verts_world @ inv_mw[:3, :3].T + inv_mw[:3, 3]
    if getattr(mesh, "shape_keys", None) is not None and len(mesh.shape_keys.key_blocks) > 0:
        old_local = old_verts_world @ inv_mw[:3, :3].T + inv_mw[:3, 3]
        delta_local = local_v - old_local
        n = len(mesh.vertices)
        buf = np.empty(n * 3, dtype=np.float32)
        for kb in mesh.shape_keys.key_blocks:
            kb.data.foreach_get("co", buf)
            upd = buf.reshape(n, 3).astype(np.float64) + delta_local
            kb.data.foreach_set("co", np.ascontiguousarray(upd, dtype=np.float32).ravel())
        mesh.vertices.foreach_get("co", buf)
        upd_m = buf.reshape(n, 3).astype(np.float64) + delta_local
        mesh.vertices.foreach_set("co", np.ascontiguousarray(upd_m, dtype=np.float32).ravel())
    else:
        mesh.vertices.foreach_set("co", np.ascontiguousarray(local_v, dtype=np.float32).ravel())
    mesh.update()


def run_garment_fit_map(obj, params, *, body_obj=None, rest_mesh=None, inner_garments=()):
    """Compute per-panel garment strain% + proximity diagnostic heatmap and optional chord clearance."""
    _require_editable_mesh(obj, "garment_fit_map")
    if body_obj is not None and body_obj == obj:
        raise RefusalError("garment_fit_map body_object cannot be the same object as the garment", code="VALIDATION")
    mode = str(params.get("mode", "STRAIN")).upper()
    do_clear = bool(params.get("apply_chord_clearance", False))

    verts, edges = _mesh_world_verts_and_edges(obj, eval_shape_keys=True)
    orig_verts = verts.copy()
    n_v = len(verts)
    rv = None
    if rest_mesh is not None:
        if rest_mesh.type != "MESH" or len(rest_mesh.data.vertices) != n_v:
            raise RefusalError("garment_fit_map rest_mesh must be a MESH with identical vertex count", code="VALIDATION")
        rv, _ = _mesh_world_verts_and_edges(rest_mesh, eval_shape_keys=True)

    body_bvh = _build_world_bvh(body_obj) if (body_obj is not None and body_obj.type == "MESH") else None
    inner_bvhs = [_build_world_bvh(ig) for ig in (inner_garments or ()) if ig is not None and ig.type == "MESH" and ig != obj]
    inner_bvhs = [b for b in inner_bvhs if b is not None]
    if (mode in ("CONTACT", "COMBINED") or do_clear) and body_bvh is None and not inner_bvhs:
        raise RefusalError(f"garment_fit_map ({mode}/clearance) requires a body_object (or inner_garments) mesh", code="VALIDATION")

    cleared_mask = np.zeros(n_v, dtype=bool)
    if do_clear and (body_bvh is not None or inner_bvhs):
        thick_mm = float(params.get("thickness_mm", 1.2))
        passes = max(1, min(5, int(params.get("clearance_passes", 2))))
        max_elen = np.zeros(n_v, dtype=np.float64)
        if len(edges) > 0:
            elens = np.linalg.norm(verts[edges[:, 1]] - verts[edges[:, 0]], axis=1)
            np.maximum.at(max_elen, edges[:, 0], elens)
            np.maximum.at(max_elen, edges[:, 1], elens)
        all_bvhs = ([body_bvh] if body_bvh is not None else []) + inner_bvhs
        for _ in range(passes):
            for vi in range(n_v):
                pt = Vector((float(verts[vi, 0]), float(verts[vi, 1]), float(verts[vi, 2])))
                margin = tmath.chord_compensated_margin(thick_mm, float(max_elen[vi]))
                lat_cap2 = max(margin * margin * 16.0, 0.0025)
                for bvh in all_bvhs:
                    hit = bvh.find_nearest(pt)
                    if hit[0] is not None and hit[1] is not None:
                        delta = pt - hit[0]
                        sd = float(delta.dot(hit[1]))
                        lat2 = max(0.0, delta.length_squared - sd * sd)
                        if sd < margin and lat2 <= lat_cap2:
                            push_d = min(0.05, margin - sd)
                            pt = pt + push_d * hit[1]
                            verts[vi] = (pt.x, pt.y, pt.z)
                            cleared_mask[vi] = True
        if np.any(cleared_mask):
            _write_cleared_world_verts(obj, verts, orig_verts)

    v_strain = tmath.compute_vertex_edge_strain(verts, edges, rest_verts=rv)

    distances = np.full(n_v, np.inf, dtype=np.float64)
    pen_count = 0 if body_bvh is not None else None
    max_pen_mm = 0.0
    if body_bvh is not None:
        for vi in range(n_v):
            pt = Vector((float(verts[vi, 0]), float(verts[vi, 1]), float(verts[vi, 2])))
            hit = body_bvh.find_nearest(pt)
            if hit[0] is not None:
                distances[vi] = float(hit[3])
                if hit[1] is not None:
                    delta = pt - hit[0]
                    sd = float(delta.dot(hit[1]))
                    lat2 = max(0.0, delta.length_squared - sd * sd)
                    if sd < -1e-4 and lat2 <= 0.0025:
                        pen_count += 1
                        max_pen_mm = max(max_pen_mm, -sd * 1000.0)

    near_mm = float(params.get("contact_near_mm", 5.0))
    far_mm = float(params.get("contact_far_mm", 10.0))
    proximity = tmath.compute_contact_proximity(distances, near_mm=near_mm, far_mm=far_mm)
    rgba = tmath.compute_fit_map_colors(v_strain, proximity, mode=mode)

    attr_name = (params.get("attribute_name") or "").strip()[:63] or FIT_MAP_ATTR_DEFAULT
    mesh = obj.data
    existing = mesh.attributes.get(attr_name)
    if existing is not None and (existing.domain != "POINT" or existing.data_type != "FLOAT_COLOR"):
        raise RefusalError(
            f"Attribute '{attr_name}' already exists with incompatible type/domain ({existing.data_type}/{existing.domain})",
            code="VALIDATION",
        )
    ca = mesh.color_attributes.get(attr_name)
    if ca is None:
        ca = mesh.color_attributes.new(name=attr_name, type="FLOAT_COLOR", domain="POINT")
    ca.data.foreach_set("color", np.ascontiguousarray(rgba, dtype=np.float32).ravel())
    # Set active_color for viewport diagnostics WITHOUT overwriting render_color_index (prevents COLOR_0 export leak!).
    mesh.color_attributes.active_color = ca
    mesh.update()

    panel_verts = {}
    for poly in mesh.polygons:
        s = panel_verts.setdefault(int(poly.material_index), set())
        for vi in poly.vertices:
            s.add(int(vi))
    if not panel_verts:
        panel_verts = {0: set(range(n_v))}

    panels = []
    for pid in sorted(panel_verts):
        idxs = np.array(sorted(panel_verts[pid]), dtype=np.int32)
        ps, pp = v_strain[idxs] * 100.0, proximity[idxs]
        mat_label = (obj.material_slots[pid].name if (0 <= pid < len(obj.material_slots) and obj.material_slots[pid].material) else f"Panel_{pid}")
        panels.append({
            "panel_index": pid, "name": mat_label, "vertices": int(len(idxs)),
            "strain_pct": {"min": round(float(np.min(ps)), 2), "mean": round(float(np.mean(ps)), 2), "max": round(float(np.max(ps)), 2)},
            "contact": {"mean": round(float(np.mean(pp)), 3), "max": round(float(np.max(pp)), 3), "near_fraction": round(float(np.mean(pp >= 0.5)), 3)},
        })

    return {
        "object": obj.name, "body_object": body_obj.name if body_obj is not None else None,
        "mode": mode, "strain_reference": "REST" if rv is not None else "MEDIAN_EDGE",
        "attribute": ca.name, "panels": panels,
        "penetrating_vertices": pen_count, "max_penetration_mm": round(max_pen_mm, 3),
        "cleared_vertices": int(np.count_nonzero(cleared_mask)),
    }
