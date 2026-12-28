# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Fast zero-copy foreach_set Blender mesh construction, parametric botanical LODs & Foliage Studio handoff."""

import json
import math

import bpy
import numpy as np

from ... import foliage_gen_build, foliage_library, foliage_system, scatter_spec
from . import materials as tg_materials
from . import native as tg_native
from . import spec as tg_spec

COLLECTION_NAME = "Angelo Foliage Assets"  # i18n: matches Foliage Studio asset collection


def _ensure_collection(context, name=COLLECTION_NAME):
    coll = bpy.data.collections.get(name)
    if coll is None:
        coll = bpy.data.collections.new(name)
        context.scene.collection.children.link(coll)
    return coll


def populate_mesh_from_parts(mesh, parts):
    """Populate a Blender Mesh from adapted TreeGen parts using fast vectorized foreach_set."""
    active_parts = [p for p in parts if p["vertex_count"] > 0 and p["index_count"] >= 3]
    if not active_parts:
        mesh.clear_geometry()
        return {"verts": 0, "tris": 0, "height_m": 0.0, "width_m": 0.0}

    pos_list, nrm_list, col_list, uv_list, idx_list, mat_list = [], [], [], [], [], []
    wmask_list, wrgba_list = [], []
    v_offset = 0
    has_wind = all(p.get("wind_mask") is not None for p in active_parts)

    for slot_idx, p in enumerate(active_parts):
        vc = int(p["vertex_count"])
        tri_count = int(p["index_count"]) // 3
        pos_list.append(p["positions"])
        nrm_list.append(p["normals"])
        col_list.append(p["colors_rgba"])
        uv_list.append(p["uvs"])
        idx_list.append(p["indices"][: tri_count * 3].astype(np.int32) + v_offset)
        mat_list.append(np.full((tri_count,), slot_idx, dtype=np.int32))
        if has_wind:
            wmask_list.append(p["wind_mask"])
            wrgba_list.append(p["wind_rgba"])
        v_offset += vc

    all_pos = np.concatenate(pos_list, axis=0)
    all_nrm = np.concatenate(nrm_list, axis=0)
    all_col = np.concatenate(col_list, axis=0)
    all_uv = np.concatenate(uv_list, axis=0)
    all_idx = np.concatenate(idx_list, axis=0)
    all_mat = np.concatenate(mat_list, axis=0)

    total_v = int(all_pos.shape[0])
    total_tri = int(all_mat.shape[0])
    total_loops = total_tri * 3

    # Ground plant at Z >= 0 if slightly below origin.
    z_min = float(all_pos[:, 2].min()) if total_v else 0.0
    if z_min < -1e-4:
        all_pos = all_pos.copy()
        all_pos[:, 2] -= z_min

    mesh.clear_geometry()
    mesh.vertices.add(total_v)
    mesh.vertices.foreach_set("co", all_pos.reshape(-1))

    mesh.loops.add(total_loops)
    mesh.loops.foreach_set("vertex_index", all_idx)

    mesh.polygons.add(total_tri)
    loop_starts = np.arange(0, total_loops, 3, dtype=np.int32)
    loop_totals = np.full((total_tri,), 3, dtype=np.int32)
    mesh.polygons.foreach_set("loop_start", loop_starts)
    mesh.polygons.foreach_set("loop_total", loop_totals)
    mesh.polygons.foreach_set("material_index", all_mat)
    mesh.polygons.foreach_set("use_smooth", np.ones((total_tri,), dtype=bool))

    # UVs per loop.
    uv_layer = mesh.uv_layers.new(name="UVMap")
    loop_uvs = all_uv[all_idx].reshape(-1)
    uv_layer.data.foreach_set("uv", loop_uvs)

    # Linear FLOAT_COLOR attribute preserves >1.0 botanical color multipliers.
    col_attr = mesh.attributes.new(name="Col", type="FLOAT_COLOR", domain="POINT")
    col_attr.data.foreach_set("color", all_col.reshape(-1))

    if has_wind:
        w_attr = mesh.attributes.new(name=foliage_gen_build.WIND_MASK_ATTR, type="FLOAT", domain="POINT")
        w_attr.data.foreach_set("value", np.concatenate(wmask_list, axis=0))
        w4_attr = mesh.attributes.new(name="wind_rgba", type="FLOAT_COLOR", domain="POINT")
        w4_attr.data.foreach_set("color", np.concatenate(wrgba_list, axis=0).reshape(-1))

    mesh.update(calc_edges=True)

    # Preserve C++ botanical/canopy normals directly (pass contiguous NumPy directly, no .tolist() overhead).
    try:
        mesh.normals_split_custom_set_from_vertices(np.ascontiguousarray(all_nrm, dtype=np.float32))
    except Exception:  # noqa: BLE001
        pass

    mn = all_pos.min(axis=0)
    mx = all_pos.max(axis=0)
    return {
        "verts": total_v,
        "tris": total_tri,
        "height_m": round(float(mx[2] - mn[2]), 3),
        "width_m": round(float(max(mx[0] - mn[0], mx[1] - mn[1])), 3),
    }


def _cleanup_orphan_materials(materials):
    """Remove zero-user TreeGen materials and their zero-user packed images after a non-destructive repaint."""
    imgs = []
    for mat in materials:
        if mat is None:
            continue
        if mat.use_nodes and mat.node_tree is not None:
            for node in mat.node_tree.nodes:
                if node.type == "TEX_IMAGE" and node.image is not None:
                    imgs.append(node.image)
        if mat.users == 0:
            try:
                bpy.data.materials.remove(mat)
            except Exception:  # noqa: BLE001
                pass
    for img in imgs:
        try:
            if img.users == 0:
                bpy.data.images.remove(img)
        except Exception:  # noqa: BLE001
            pass


def make_preview_rgba(parts):
    """Build a crisp float32 RGBA preview thumbnail from the leaf (or bark) base_color map."""
    chosen = None
    for p in parts:
        if p.get("is_leaf") and p.get("base_color") is not None:
            chosen = p["base_color"]
            break
    if chosen is None:
        for p in parts:
            if p.get("base_color") is not None:
                chosen = p["base_color"]
                break
    if chosen is None:
        return None
    h, w = chosen.shape[0], chosen.shape[1]
    step = max(1, max(h, w) // 128)
    small = chosen[::step, ::step, :].astype(np.float32) * np.float32(1.0 / 255.0)
    return small


def build_plant_object(
    context,
    species,
    species_kind,
    parts,
    recipe_record,
    *,
    object_name=None,
    shader_mode="PORTABLE",
    add_wind_flutter=False,
    hide_source=False,
    save_asset=False,
    existing_obj=None,
    reuse_materials=False,
    shared_materials=None,
    geo_hash="",
):
    """Create or non-destructively update a single-object, multi-material TreeGen plant in Blender."""
    clean_name = (object_name or species or "Plant").strip()[:48] or "Plant"
    active_parts = [p for p in parts if p["vertex_count"] > 0 and p["index_count"] >= 3]

    if existing_obj is not None and existing_obj.type == "MESH":
        obj = existing_obj
        prev_mats = list(obj.data.materials)
        # Copy-on-write safety: detach shared prototype mesh before mutating an instanced plant in place.
        if obj.data.users > 1:
            mesh = bpy.data.meshes.new(f"{clean_name}_Mesh")
            obj.data = mesh
        else:
            mesh = obj.data
        kept_mats = prev_mats if reuse_materials else []
    else:
        mesh = bpy.data.meshes.new(f"{clean_name}_Mesh")
        obj = bpy.data.objects.new(clean_name, mesh)
        coll = _ensure_collection(context) if hide_source else context.scene.collection
        coll.objects.link(obj)
        prev_mats = []
        kept_mats = []

    # IMPORTANT: assign material slots BEFORE populating polygon material_index, because
    # mesh.materials.clear() in Blender resets all existing polygon material_index values to 0!
    replaced_mats = []
    new_mats = []
    use_shared = (
        shared_materials is not None
        and len(shared_materials) == len(active_parts)
        and all(m is not None for m in shared_materials)
    )
    if use_shared:
        replaced_mats = [m for m in prev_mats if m not in shared_materials]
        mesh.materials.clear()
        for m in shared_materials:
            mesh.materials.append(m)
        new_mats = list(shared_materials)
    elif reuse_materials and len(kept_mats) == len(active_parts):
        if list(mesh.materials) != kept_mats:
            mesh.materials.clear()
            for m in kept_mats:
                mesh.materials.append(m)
        new_mats = kept_mats
    else:
        replaced_mats = prev_mats
        mesh.materials.clear()
        for idx, p in enumerate(active_parts):
            mat = tg_materials.build_part_material(f"{clean_name}_P{idx}", p, shader_mode=shader_mode)
            mesh.materials.append(mat)
            new_mats.append(mat)

    stats = populate_mesh_from_parts(mesh, active_parts)
    if replaced_mats:
        # Keep sibling LOD1/LOD2 meshes visually synced with LOD0 so old packed textures can be freed cleanly.
        for level in (1, 2):
            lod_ob = bpy.data.objects.get(f"{obj.name}_LOD{level}")
            if lod_ob is not None and lod_ob.type == "MESH" and len(lod_ob.data.materials) == len(new_mats):
                if any(m in replaced_mats for m in lod_ob.data.materials):
                    for idx, m in enumerate(new_mats):
                        lod_ob.data.materials[idx] = m
        _cleanup_orphan_materials(replaced_mats)

    if existing_obj is None:
        obj.hide_viewport = bool(hide_source)
        obj.hide_render = bool(hide_source)

    if add_wind_flutter:
        foliage_gen_build.attach_wind_flutter_modifier(obj, strength=0.035, speed=1.5)

    meta = {
        "schema": "angelo-foliage-asset/1",
        "generator": "treegen-native",
        "species": species,
        "kind": species_kind,
        "name": obj.name,
        "tris": int(stats["tris"]),
        "verts": int(stats["verts"]),
        "height_m": float(stats["height_m"]),
        "width_m": float(stats["width_m"]),
        "default_density": 0.15 if species_kind == "tree" else (0.6 if species_kind == "shrub" else 3.0),
        "default_spacing": 0.85,
        "default_wind": 0.65 if species_kind == "tree" else 0.9,
        "group": tg_spec.kind_to_foliage_group(species_kind),
    }
    obj[foliage_gen_build.ASSET_META_KEY] = json.dumps(meta, sort_keys=True)
    obj[tg_spec.TREEGEN_RECIPE_KEY] = json.dumps(recipe_record, sort_keys=True)
    obj[tg_spec.TREEGEN_TEX_HASH_KEY] = str(recipe_record.get("tex_hash", ""))
    eff_geo_hash = str(geo_hash or recipe_record.get("geo_hash", ""))
    if eff_geo_hash:
        obj[tg_spec.TREEGEN_GEO_HASH_KEY] = eff_geo_hash

    asset_path = ""
    if save_asset:
        preview = make_preview_rgba(active_parts)
        saved = foliage_library.save_plant_asset(obj, meta, preview_rgba=preview)
        asset_path = saved.get("blend_path", "")
    return obj, stats, asset_path


def spawn_plant_instance(context, proto_obj, recipe_record, *, object_name=None, add_wind_flutter=False, hide_source=False):
    """Create a zero-copy TreeGen instance sharing ``proto_obj.data`` (Mesh + Materials) in < 0.5 ms."""
    species = str((recipe_record or {}).get("species") or proto_obj.name)
    clean_name = (object_name or species or "Plant").strip()[:48] or "Plant"
    obj = bpy.data.objects.new(clean_name, proto_obj.data)
    (_ensure_collection(context) if hide_source else context.scene.collection).objects.link(obj)
    obj.hide_viewport = bool(hide_source)
    obj.hide_render = bool(hide_source)
    if add_wind_flutter:
        foliage_gen_build.attach_wind_flutter_modifier(obj, strength=0.035, speed=1.5)

    raw_meta = proto_obj.get(foliage_gen_build.ASSET_META_KEY)
    meta = json.loads(raw_meta) if isinstance(raw_meta, str) and raw_meta else {}
    mesh = proto_obj.data
    verts, tris = int(meta.get("verts", len(mesh.vertices))), int(meta.get("tris", len(mesh.polygons)))
    if "height_m" in meta and "width_m" in meta:
        height_m, width_m = float(meta["height_m"]), float(meta["width_m"])
    elif getattr(proto_obj, "bound_box", None):
        bb = proto_obj.bound_box
        height_m = round(max(c[2] for c in bb) - min(c[2] for c in bb), 3)
        width_m = round(max(max(c[0] for c in bb) - min(c[0] for c in bb), max(c[1] for c in bb) - min(c[1] for c in bb)), 3)
    else:
        height_m, width_m = 0.0, 0.0

    obj[foliage_gen_build.ASSET_META_KEY] = json.dumps(
        {**meta, "name": obj.name, "verts": verts, "tris": tris, "height_m": height_m, "width_m": width_m}, sort_keys=True,
    )
    if recipe_record:
        obj[tg_spec.TREEGEN_RECIPE_KEY] = json.dumps(recipe_record, sort_keys=True)
    tex_h = str((recipe_record or {}).get("tex_hash") or proto_obj.get(tg_spec.TREEGEN_TEX_HASH_KEY, ""))
    geo_h = str((recipe_record or {}).get("geo_hash") or proto_obj.get(tg_spec.TREEGEN_GEO_HASH_KEY, ""))
    if tex_h:
        obj[tg_spec.TREEGEN_TEX_HASH_KEY] = tex_h
    if geo_h:
        obj[tg_spec.TREEGEN_GEO_HASH_KEY] = geo_h
    obj["angelo_tree_instanced_from"] = proto_obj.name
    return obj, {"verts": verts, "tris": tris, "height_m": height_m, "width_m": width_m}


def build_parametric_lods(
    context,
    plant_obj,
    *,
    include_impostor=False,
    impostor_grid=6,
    impostor_res=512,
):
    """Build parametric LOD1/LOD2 (sharing LOD0 materials) + optional textured octahedral impostor LOD3."""
    if plant_obj is None or plant_obj.type != "MESH":
        return {"levels": [], "impostor": None}
    raw_recipe = plant_obj.get(tg_spec.TREEGEN_RECIPE_KEY)
    recipe = json.loads(raw_recipe) if isinstance(raw_recipe, str) and raw_recipe else None
    species = recipe.get("species") if isinstance(recipe, dict) else None
    species_kind = str(recipe.get("kind", "tree")).lower() if isinstance(recipe, dict) else ""

    coll = _ensure_collection(context)
    levels = []

    if species and species_kind == "tree" and tg_native.load_native_library() is not None:
        base_num = dict(recipe.get("num_settings") or {})
        base_txt = dict(recipe.get("text_settings") or {})
        src_mats = list(plant_obj.data.materials)
        for level in (1, 2):
            lod_num, lod_txt = tg_spec.lod_recipe_overrides(base_num, base_txt, level)
            parts = tg_native.grow_plant(species, lod_num, lod_txt, pbr_finish=False)
            active_parts = [p for p in parts if p["vertex_count"] > 0 and p["index_count"] >= 3]
            lod_name = f"{plant_obj.name}_LOD{level}"
            old = bpy.data.objects.get(lod_name)
            if old is not None:
                old_data = old.data
                bpy.data.objects.remove(old, do_unlink=True)
                if isinstance(old_data, bpy.types.Mesh) and old_data.users == 0:
                    bpy.data.meshes.remove(old_data)
            lod_mesh = bpy.data.meshes.new(f"{lod_name}_Mesh")
            for idx in range(len(active_parts)):
                if idx < len(src_mats):
                    lod_mesh.materials.append(src_mats[idx])
            stats = populate_mesh_from_parts(lod_mesh, active_parts)
            lod_obj = bpy.data.objects.new(lod_name, lod_mesh)
            lod_obj.matrix_world = plant_obj.matrix_world.copy()
            lod_obj.hide_viewport = True
            lod_obj.hide_render = True
            coll.objects.link(lod_obj)
            levels.append({
                "lod": level,
                "method": "PARAMETRIC_TREEGEN",
                "object": lod_obj.name,
                "tris": int(stats["tris"]),
            })
    else:
        dec = foliage_gen_build.build_foliage_lods(context, plant_obj, ratios=(0.5, 0.2))
        for idx, lv in enumerate(dec.get("levels", ()), start=1):
            levels.append({
                "lod": idx,
                "method": "DECIMATE",
                "object": lv["name"],
                "tris": int(lv["tris"]),
            })

    impostor = None
    if include_impostor:
        from ... import game_lod_hulls_ops
        impostor = game_lod_hulls_ops._bake_octahedral_impostor(
            plant_obj,
            grid_n=int(impostor_grid),
            res=int(impostor_res),
            out_dir=None,
            context=None,
        )
    return {"levels": levels, "impostor": impostor}


def add_plant_to_foliage_palette(context, plant_obj, species_kind, *, system_obj=None, surface_obj=None):
    """Register a grown plant in the active Foliage Studio Palette under TREES / SHRUBS / GROUND."""
    target_sys = system_obj or foliage_system.find_target_system(context)
    surf = surface_obj
    if target_sys is None and surf is None:
        from ... import foliage_props
        surf = foliage_props.auto_ground_surface(context, [plant_obj])
    if target_sys is None and surf is None:
        return None, -1
    group = tg_spec.kind_to_foliage_group(species_kind)
    try:
        sys_obj, idx = foliage_system.add_species(
            context,
            target_sys,
            [plant_obj],
            name=plant_obj.name,
            surface=surf,
            group=group,
        )
        return sys_obj, idx
    except scatter_spec.ScatterError:
        return None, -1


def build_textured_plane(context, name, size_m, material, *, subdivisions=1):
    """Create a UV-mapped Z=0 ground/water plane of side ``size_m`` metres (subdivided for displacement)."""
    half = 0.5 * max(0.1, float(size_m))
    sub = max(1, min(256, int(subdivisions)))
    mesh = bpy.data.meshes.new(f"{name}_Mesh")
    mesh.materials.append(material)

    grid_n = sub + 1
    lin = np.linspace(-half, half, grid_n, dtype=np.float32)
    uv_lin = np.linspace(0.0, 1.0, grid_n, dtype=np.float32)
    gx, gy = np.meshgrid(lin, lin)
    verts = np.stack([gx, gy, np.zeros_like(gx)], axis=-1).reshape(-1, 3)

    ux, uy = np.meshgrid(uv_lin, uv_lin)
    vert_uvs = np.stack([ux, uy], axis=-1).reshape(-1, 2)

    ii, jj = np.meshgrid(np.arange(sub, dtype=np.int32), np.arange(sub, dtype=np.int32), indexing="ij")
    v00 = (ii * grid_n + jj).reshape(-1)
    v10 = v00 + 1
    v11 = v00 + grid_n + 1
    v01 = v00 + grid_n
    quads = np.stack([v00, v10, v11, v01], axis=-1).reshape(-1)
    n_quads = sub * sub

    mesh.vertices.add(grid_n * grid_n)
    mesh.vertices.foreach_set("co", verts.reshape(-1))
    mesh.loops.add(n_quads * 4)
    mesh.loops.foreach_set("vertex_index", quads)
    mesh.polygons.add(n_quads)
    mesh.polygons.foreach_set("loop_start", np.arange(0, n_quads * 4, 4, dtype=np.int32))
    mesh.polygons.foreach_set("loop_total", np.full((n_quads,), 4, dtype=np.int32))
    mesh.polygons.foreach_set("use_smooth", np.ones((n_quads,), dtype=bool))
    uv = mesh.uv_layers.new(name="UVMap")
    uv.data.foreach_set("uv", vert_uvs[quads].reshape(-1))
    mesh.update(calc_edges=True)
    obj = bpy.data.objects.new(name, mesh)
    context.scene.collection.objects.link(obj)
    return obj
