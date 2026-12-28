# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""One-job Full Model -> Phone Model pipeline (non-destructive LOD + painted lines + cloth-to-bones + textures + budget)."""

import math
import numpy as np

from . import device_budget

try:
    import bpy
except ImportError:
    bpy = None

_HEAD_TOKENS = ("head", "face", "eye", "brow", "lash", "mouth", "teeth", "tongue")
_CLEANUP_STORES = (
    "objects", "collections", "meshes", "armatures", "grease_pencils",
    "grease_pencils_v3", "actions", "materials", "node_groups", "images",
)


def allocate_triangle_budgets(mesh_specs, total_budget, *, min_ratio=0.08):
    """Distribute ``total_budget`` across meshes, giving expression/head meshes higher retention priority."""
    total_src = sum(max(0, int(s.get("triangles", 0))) for s in mesh_specs)
    budget = max(12, int(total_budget))
    out = {}
    if total_src == 0:
        return out
    if total_src <= budget:
        for s in mesh_specs:
            t = max(0, int(s.get("triangles", 0)))
            out[s["name"]] = {"source_triangles": t, "target_triangles": t, "ratio": 1.0}
        return out

    # Weighted allocation: facial/expression meshes retain ~1.45x higher density than non-expressive parts.
    weights = []
    for s in mesh_specs:
        t = max(0, int(s.get("triangles", 0)))
        low = str(s.get("name", "")).lower()
        prio = 1.45 if (s.get("has_expressions") or s.get("is_head") or any(tok in low for tok in _HEAD_TOKENS)) else 1.0
        weights.append(t * prio)
    w_sum = max(sum(weights), 1.0)
    raw_targets = [max(4, min(int(s["triangles"]), int(round(budget * (w / w_sum))))) for s, w in zip(mesh_specs, weights)]
    # Cap sum to budget while respecting min_ratio where feasible.
    cur_sum = sum(raw_targets)
    if cur_sum > budget:
        scale = budget / max(cur_sum, 1)
        raw_targets = [max(4, min(int(s["triangles"]), int(math.floor(rt * scale)))) for s, rt in zip(mesh_specs, raw_targets)]
    for s, tgt in zip(mesh_specs, raw_targets):
        src_t = max(1, int(s.get("triangles", 0)))
        ratio = float(np.clip(tgt / src_t, min_ratio, 1.0)) if src_t > 12 else 1.0
        out[s["name"]] = {"source_triangles": int(s.get("triangles", 0)), "target_triangles": int(tgt), "ratio": round(ratio, 4)}
    return out


def plan_texture_downscale(width, height, max_texture_size):
    """Compute aspect-preserving, 4-px block-aligned target ``(new_w, new_h, resized)``."""
    w, h, cap = max(1, int(width)), max(1, int(height)), max(4, int(max_texture_size))
    hi = max(w, h)
    if hi <= cap:
        return w, h, False
    scale = cap / float(hi)
    nw = max(4, int(round((w * scale) / 4.0)) * 4)
    nh = max(4, int(round((h * scale) / 4.0)) * 4)
    return min(nw, cap), min(nh, cap), True


def downsample_rgba_numpy(rgba, new_w, new_h):
    """Anti-aliased box-prefiltered bilinear RGBA resample ``(H, W, 4)`` -> ``(new_h, new_w, 4)`` float32."""
    arr = np.asarray(rgba, dtype=np.float32)
    h, w = arr.shape[:2]
    nw, nh = max(1, int(new_w)), max(1, int(new_h))
    if h == nh and w == nw:
        return arr.copy()
    # Box pre-average when downscaling >= 2x to prevent aliasing on thin painted ink lines.
    sy, sx = max(1, h // (nh * 2)), max(1, w // (nw * 2))
    if sy > 1 or sx > 1:
        ch, cw = (h // sy) * sy, (w // sx) * sx
        arr = arr[:ch, :cw].reshape(ch // sy, sy, cw // sx, sx, arr.shape[2]).mean(axis=(1, 3))
        h, w = arr.shape[:2]
    ys = np.linspace(0.0, max(h - 1, 0), nh, dtype=np.float32)
    xs = np.linspace(0.0, max(w - 1, 0), nw, dtype=np.float32)
    y0, x0 = np.floor(ys).astype(np.int32), np.floor(xs).astype(np.int32)
    y1, x1 = np.minimum(y0 + 1, h - 1), np.minimum(x0 + 1, w - 1)
    wy = (ys - y0)[:, None, None]
    wx = (xs - x0)[None, :, None]
    top = arr[y0[:, None], x0[None, :]] * (1.0 - wx) + arr[y0[:, None], x1[None, :]] * wx
    bot = arr[y1[:, None], x0[None, :]] * (1.0 - wx) + arr[y1[:, None], x1[None, :]] * wx
    return np.clip(top * (1.0 - wy) + bot * wy, 0.0, 1.0).astype(np.float32)


def compute_phone_budget_summary(
    meshes_info, textures_info, *, bone_count=0, max_bone_budget=128, triangle_budget=25000,
    max_texture_size=1024, astc_color_fmt="ASTC_6x6", astc_normal_fmt="ASTC_4x4",
):
    """Compute read-only phone budget metrics including ASTC & ETC2 GPU texture memory via ``device_budget``."""
    tris = sum(int(m.get("triangles", 0)) for m in meshes_info)
    verts = sum(int(m.get("vertices", 0)) for m in meshes_info)
    outline_passes = sum(int(m.get("outline_passes", 0)) for m in meshes_info)
    draw_calls = sum(max(1, int(m.get("material_slots", 1))) + int(m.get("outline_passes", 0)) for m in meshes_info)
    max_inf = max((int(m.get("max_influences", 0)) for m in meshes_info), default=0)
    total_morphs = sum(int(m.get("morph_targets", 0)) for m in meshes_info)
    largest_morphs = max((int(m.get("morph_targets", 0)) for m in meshes_info), default=0)

    astc_total = etc2_total = 0
    oversize, tex_rows = [], []
    for t in textures_info:
        w, h = max(1, int(t.get("width", 1))), max(1, int(t.get("height", 1)))
        role = str(t.get("role", "base_color"))
        has_alpha = bool(t.get("has_alpha", role != "normal"))
        a_fmt = astc_normal_fmt if role == "normal" else astc_color_fmt
        e_fmt = "ETC2_RGBA" if (has_alpha or role == "normal") else "ETC2_RGB"
        a_bytes = device_budget.texture_bytes(w, h, a_fmt, mips=True)
        e_bytes = device_budget.texture_bytes(w, h, e_fmt, mips=True)
        astc_total += a_bytes
        etc2_total += e_bytes
        row = {
            "name": str(t.get("name", "")), "width": w, "height": h, "role": role,
            "astc_format": a_fmt, "astc_bytes": a_bytes, "etc2_format": e_fmt, "etc2_bytes": e_bytes,
        }
        tex_rows.append(row)
        if max(w, h) > int(max_texture_size):
            oversize.append(row["name"])

    return {
        "triangles": tris, "vertices": verts, "draw_calls": draw_calls, "outline_passes": outline_passes,
        "bones": int(bone_count), "max_influences": max_inf, "influences_within_limit": (max_inf <= 4),
        "morph_targets": total_morphs, "largest_mesh_morph_targets": largest_morphs,
        "texture_count": len(tex_rows), "oversize_textures": oversize,
        "texture_memory_astc_bytes": astc_total, "texture_memory_astc_mb": round(astc_total / (2 ** 20), 3),
        "texture_memory_etc2_bytes": etc2_total, "texture_memory_etc2_mb": round(etc2_total / (2 ** 20), 3),
        "triangle_budget": int(triangle_budget), "within_triangle_budget": (tris <= int(triangle_budget)),
        "max_bone_budget": int(max_bone_budget), "within_bone_budget": (int(bone_count) <= int(max_bone_budget)),
        "max_texture_size": int(max_texture_size), "textures": tex_rows,
    }


def _collect_hero_assembly(source_objects, armature_obj, scene):
    """Resolve source mesh objects, shared hero armature, and related Grease Pencil Line Art objects."""
    from .cloth_refit_weights import find_body_armature
    seeds = []
    if source_objects is None:
        seeds = list(bpy.context.selected_objects) if bpy.context.selected_objects else (
            [bpy.context.active_object] if bpy.context.active_object else []
        )
    elif isinstance(source_objects, bpy.types.Collection):
        seeds = list(source_objects.all_objects)
    elif isinstance(source_objects, bpy.types.Object):
        seeds = [source_objects]
    else:
        for item in source_objects:
            obj = bpy.data.objects.get(item) if isinstance(item, str) else item
            if obj is not None:
                seeds.append(obj)

    hero_arm = armature_obj if isinstance(armature_obj, bpy.types.Object) else (
        bpy.data.objects.get(armature_obj) if isinstance(armature_obj, str) else None
    )
    if hero_arm is None:
        hero_arm = next((o for o in seeds if o.type == "ARMATURE"), None)
    if hero_arm is None:
        for o in seeds:
            if o.type == "MESH":
                hero_arm = find_body_armature(o)
                if hero_arm is not None:
                    break

    meshes = [o for o in seeds if o.type == "MESH"]
    # If only an Armature was passed, gather every scene mesh deformed by or parented to it.
    if hero_arm is not None and not meshes:
        for o in scene.objects:
            if o.type == "MESH" and (o.parent == hero_arm or any(m.type == "ARMATURE" and m.object == hero_arm for m in o.modifiers)):
                meshes.append(o)
    # Deduplicate preserving order.
    seen, unique_meshes = set(), []
    for o in meshes:
        if o.name not in seen:
            seen.add(o.name); unique_meshes.append(o)
    mesh_set = set(unique_meshes)
    gp_objs = []
    for o in scene.objects:
        if o.type in ("GPENCIL", "GREASEPENCIL"):
            if o in seeds or any(m.type == "LINEART" and getattr(m, "source_object", None) in mesh_set for m in o.modifiers):
                gp_objs.append(o)
    return unique_meshes, hero_arm, gp_objs


def _infer_image_role(node):
    """Infer glTF/device_budget texture role from a ``ShaderNodeTexImage`` node's outgoing links."""
    for out_s in node.outputs:
        for lk in out_s.links:
            to_nd, to_name = lk.to_node, lk.to_socket.name.lower()
            if to_nd.type == "NORMAL_MAP" or "normal" in to_name or "bump" in to_name: return "normal"
            if "rough" in to_name or "metal" in to_name: return "metallic_roughness"
            if "emiss" in to_name: return "emissive"
            if "occl" in to_name or "ao" in to_name: return "occlusion"
    return "base_color"

def _iter_tex_image_nodes(node_tree, visited=None):
    """Yield ``ShaderNodeTexImage`` nodes with images recursively through ``ShaderNodeGroup`` trees (cycle-safe)."""
    if node_tree is None: return
    seen = set() if visited is None else visited
    key = node_tree.as_pointer() if hasattr(node_tree, "as_pointer") else id(node_tree)
    if key in seen: return
    seen.add(key)
    for nd in node_tree.nodes:
        if nd.type == "TEX_IMAGE" and getattr(nd, "image", None) is not None: yield nd
        elif nd.type == "GROUP" and getattr(nd, "node_tree", None) is not None: yield from _iter_tex_image_nodes(nd.node_tree, seen)

def _downscale_node_tree(node_tree, max_texture_size, img_map, group_map, resized_log):
    """Downscale oversized textures inside a cloned node tree, cloning nested ``ShaderNodeGroup``s (cycle-safe)."""
    cap = int(max_texture_size)
    for nd in node_tree.nodes:
        if nd.type == "GROUP" and nd.node_tree is not None:
            src_nt = nd.node_tree
            if src_nt in group_map: nd.node_tree = group_map[src_nt]; continue
            if any(max(int(t.image.size[0]), int(t.image.size[1])) > cap for t in _iter_tex_image_nodes(src_nt)):
                gc = src_nt.copy(); gc.name = f"{src_nt.name[:48]}_Phone"
                group_map[src_nt] = gc
                _downscale_node_tree(gc, cap, img_map, group_map, resized_log)
                nd.node_tree = gc
        elif nd.type == "TEX_IMAGE" and nd.image is not None:
            src_img = nd.image
            w, h = int(src_img.size[0]), int(src_img.size[1])
            nw, nh, resized = plan_texture_downscale(w, h, cap)
            if not resized or w < 2 or h < 2: continue
            if src_img not in img_map:
                buf = np.empty(w * h * 4, dtype=np.float32)
                try: src_img.pixels.foreach_get(buf)
                except Exception: continue
                ds = downsample_rgba_numpy(buf.reshape(h, w, 4), nw, nh)
                nimg = bpy.data.images.new(
                    f"{src_img.name[:40]}_Phone_{nw}", width=nw, height=nh,
                    alpha=bool(getattr(src_img, "alpha_mode", "STRAIGHT") != "NONE"),
                    float_buffer=bool(getattr(src_img, "is_float", False)),
                )
                try: nimg.colorspace_settings.name = src_img.colorspace_settings.name
                except Exception: pass
                nimg.pixels.foreach_set(ds.ravel()); nimg.pack()
                img_map[src_img] = nimg
                resized_log.append({
                    "source_image": src_img.name, "phone_image": nimg.name,
                    "from_size": [w, h], "to_size": [nw, nh], "role": _infer_image_role(nd),
                })
            if src_img in img_map: nd.image = img_map[src_img]

def _downscale_phone_textures(phone_meshes, max_texture_size):
    """Clone hero materials (and nested node groups) and downscale oversized images cleanly in-memory."""
    mat_map, img_map, group_map, resized_log, cap = {}, {}, {}, [], int(max_texture_size)
    for obj in phone_meshes:
        for slot_i, mat in enumerate(obj.data.materials):
            if mat is None or not getattr(mat, "use_nodes", False) or mat.node_tree is None: continue
            if not any(max(int(nd.image.size[0]), int(nd.image.size[1])) > cap for nd in _iter_tex_image_nodes(mat.node_tree)): continue
            if mat not in mat_map:
                mc = mat.copy(); mc.name = f"{mat.name[:48]}_Phone"
                _downscale_node_tree(mc.node_tree, cap, img_map, group_map, resized_log)
                mat_map[mat] = mc
            obj.data.materials[slot_i] = mat_map[mat]
    return resized_log

def _snapshot_bpy_ids():
    return {name: {int(getattr(b, "session_uid", b.as_pointer())) for b in store}
            for name in _CLEANUP_STORES if (store := getattr(bpy.data, name, None)) is not None}

def _cleanup_new_bpy_ids(snap, scn):
    for name in _CLEANUP_STORES:
        store, prev = getattr(bpy.data, name, None), snap.get(name)
        if store is None or prev is None: continue
        for blk in list(store):
            if int(getattr(blk, "session_uid", blk.as_pointer())) not in prev:
                if name == "collections" and blk.name in scn.collection.children:
                    try: scn.collection.children.unlink(blk)
                    except Exception: pass
                try: store.remove(blk, do_unlink=True)
                except TypeError:
                    try: store.remove(blk)
                    except Exception: pass
                except Exception: pass


def _measure_phone_collection(phone_meshes, phone_arm, *, triangle_budget, max_bone_budget, max_texture_size):
    """Inspect phone meshes, bones, influences & textures to build a read-only ``device_budget`` summary."""
    from .char_lod_ops import is_outline_modifier
    deform_bones = {b.name for b in phone_arm.data.bones if b.use_deform} if phone_arm else set()
    meshes_info, tex_seen, textures_info = [], set(), []
    for obj in phone_meshes:
        me = obj.data
        me.calc_loop_triangles()
        deform_vg_idx = {vg.index for vg in obj.vertex_groups if (not deform_bones or vg.name in deform_bones)}
        max_inf = 0
        if deform_vg_idx and any(m.type == "ARMATURE" for m in obj.modifiers):
            for v in me.vertices:
                cnt = sum(1 for g in v.groups if g.group in deform_vg_idx and g.weight > 1e-5)
                if cnt > max_inf:
                    max_inf = cnt
        sk = getattr(me, "shape_keys", None)
        morphs = max(0, len(sk.key_blocks) - 1) if sk else 0
        outline_passes = sum(1 for m in obj.modifiers if m.type == "SOLIDIFY" and is_outline_modifier(m) and m.show_viewport)
        meshes_info.append({
            "name": obj.name, "triangles": len(me.loop_triangles), "vertices": len(me.vertices),
            "material_slots": max(1, len(me.materials)), "outline_passes": outline_passes,
            "max_influences": max_inf, "morph_targets": morphs,
        })
        for mat in me.materials:
            if mat is None or not getattr(mat, "use_nodes", False) or mat.node_tree is None:
                continue
            for nd in _iter_tex_image_nodes(mat.node_tree):
                if nd.image.name not in tex_seen:
                    img = nd.image
                    w, h = int(img.size[0]), int(img.size[1])
                    if w > 0 and h > 0:
                        tex_seen.add(img.name)
                        textures_info.append({
                            "name": img.name, "width": w, "height": h, "role": _infer_image_role(nd),
                            "has_alpha": bool(getattr(img, "depth", 32) == 32),
                        })
    bone_count = len(phone_arm.data.bones) if phone_arm else 0
    return compute_phone_budget_summary(
        meshes_info, textures_info, bone_count=bone_count, max_bone_budget=max_bone_budget,
        triangle_budget=triangle_budget, max_texture_size=max_texture_size,
    )


def convert_full_to_phone_model(
    source_objects=None, *, armature_obj=None, triangle_budget=25000, max_bone_budget=128,
    max_texture_size=1024, max_influences=4, protect_painted_lines=True, line_weight_group=None,
    line_threshold=0.22, preserve_outlines=True, convert_cloth=True, cloth_objects=None,
    cloth_chains=0, cloth_bones_per_chain=3, bake_cloth_animation=True, downscale_textures=True,
    collection_name=None, scene=None, view_layer=None,
):
    """Non-destructive one-job Full Model -> Phone Model pipeline returning a full before/after receipt."""
    if bpy is None:
        raise RuntimeError("convert_full_to_phone_model requires Blender (bpy)")
    from .char_lod_ops import build_single_char_lod
    from .cloth_to_bones import convert_cloth_to_bones, detect_cloth_mesh

    scn, vlay = scene or bpy.context.scene, view_layer or bpy.context.view_layer
    hero_meshes, hero_arm, hero_gps = _collect_hero_assembly(source_objects, armature_obj, scn)
    if not hero_meshes:
        raise ValueError("convert_full_to_phone_model: no source mesh objects found")

    base_name = (hero_arm.name if hero_arm else hero_meshes[0].name)[:46]
    coll_name = (collection_name or f"{base_name}_Phone").strip()
    snap = _snapshot_bpy_ids()
    try:
        phone_coll = bpy.data.collections.new(coll_name)
        scn.collection.children.link(phone_coll)
        phone_arm, id_remap = None, {}
        if hero_arm is not None:
            phone_arm = hero_arm.copy(); phone_arm.data = hero_arm.data.copy()
            phone_arm.name, phone_arm.data.name = f"{hero_arm.name[:48]}_Phone", f"{hero_arm.data.name[:48]}_Phone"
            if hero_arm.animation_data and hero_arm.animation_data.action:
                phone_arm.animation_data.action = hero_arm.animation_data.action.copy()
            phone_coll.objects.link(phone_arm); id_remap[hero_arm] = phone_arm

        mesh_specs, active_meshes, skipped_empty_meshes = [], [], []
        for o in hero_meshes:
            o.data.calc_loop_triangles(); n_tris = len(o.data.loop_triangles)
            if n_tris == 0:
                skipped_empty_meshes.append(o.name); continue
            sk = getattr(o.data, "shape_keys", None); active_meshes.append(o)
            mesh_specs.append({
                "name": o.name, "triangles": n_tris,
                "has_expressions": bool(sk and len(sk.key_blocks) > 1), "is_cloth": detect_cloth_mesh(o),
            })
        if not active_meshes:
            raise ValueError("convert_full_to_phone_model: all source meshes have zero faces")
        hero_meshes = active_meshes
        hero_tris = sum(s["triangles"] for s in mesh_specs)
        alloc = allocate_triangle_budgets(mesh_specs, triangle_budget)

        phone_meshes, src_to_phone, mesh_receipts = [], {}, []
        tot_expr = tot_drv = tot_uvs = tot_cols = tot_outlines = tot_lines = tot_welded = 0
        for src_obj in hero_meshes:
            plan = alloc[src_obj.name]
            has_arm = hero_arm is not None and (src_obj.parent == hero_arm or any(m.type == "ARMATURE" and m.object == hero_arm for m in src_obj.modifiers))
            p_obj, st = build_single_char_lod(
                scn, phone_coll, src_obj, f"{src_obj.name[:48]}_Phone", plan["ratio"],
                armature=phone_arm if has_arm else None, protect_painted_lines=protect_painted_lines,
                line_weight_group=line_weight_group, line_threshold=line_threshold, preserve_outlines=preserve_outlines,
                weld_expressions=True, preserve_shape_keys=True, preserve_drivers=True, reset_shape_key_values=True,
                driver_id_remap=id_remap, reduce_skin_weights=True, max_bone_influences=max_influences, view_layer=vlay,
            )
            phone_meshes.append(p_obj); src_to_phone[src_obj] = (p_obj, st["lod_vids"]); id_remap[src_obj] = p_obj
            tot_expr += int(st["shape_keys"].get("keys_transferred", 0)); tot_drv += int(st["shape_keys"].get("drivers_copied", 0))
            tot_uvs += len(st["uv_maps"]); tot_cols += len(st["color_attributes"]); tot_outlines += len(st["outline_modifiers"])
            tot_lines += int(st["painted_lines"].get("protected_verts", 0)); tot_welded += int(st["welded_count"])
            mesh_receipts.append({
                "hero_object": src_obj.name, "phone_object": p_obj.name, "hero_triangles": st["source_triangles"],
                "phone_triangles": st["triangles"], "vertices_welded": st["welded_count"], "uv_maps": st["uv_maps"],
                "color_attributes": st["color_attributes"], "outline_modifiers": st["outline_modifiers"],
                "painted_lines_protected": int(st["painted_lines"].get("protected_verts", 0)),
                "expressions": int(st["shape_keys"].get("keys_transferred", 0)), "backend": st["backend"],
            })
        for src_o, (p_o, _) in src_to_phone.items():
            if src_o.parent in id_remap:
                p_o.parent = id_remap[src_o.parent]
                p_o.matrix_parent_inverse, p_o.matrix_world = src_o.matrix_parent_inverse.copy(), src_o.matrix_world.copy()

        if preserve_outlines:
            for gp in hero_gps:
                gpc = gp.copy(); gpc.data = gp.data.copy(); gpc.name = f"{gp.name[:48]}_Phone"
                for m in gpc.modifiers:
                    if m.type == "LINEART":
                        if getattr(m, "source_object", None) in id_remap: m.source_object = id_remap[m.source_object]
                        if getattr(m, "source_collection", None) is not None: m.source_collection = phone_coll
                phone_coll.objects.link(gpc); tot_outlines += 1

        cloth_receipts, cloth_bones_created, cloth_chains_created = [], 0, 0
        if convert_cloth:
            explicit_set = {o for item in (cloth_objects or ()) if (o := (bpy.data.objects.get(item) if isinstance(item, str) else item)) is not None}
            cloth_sources = [o for o in hero_meshes if (o in explicit_set if explicit_set else detect_cloth_mesh(o))]
            for src_c in cloth_sources:
                p_cloth, lvids = src_to_phone[src_c]
                rem_bones = max(0, int(max_bone_budget) - (len(phone_arm.data.bones) if phone_arm else 0))
                c_rec = convert_cloth_to_bones(
                    p_cloth, armature_obj=phone_arm, num_chains=cloth_chains, bones_per_chain=cloth_bones_per_chain,
                    max_influences=max_influences, bake_animation=bake_cloth_animation, remove_cloth_modifier=True,
                    anim_source_obj=src_c, anim_source_vids=lvids, max_bones_to_add=rem_bones, scene=scn, view_layer=vlay,
                )
                if phone_arm is None and c_rec.get("armature"):
                    phone_arm = bpy.data.objects.get(c_rec["armature"])
                    if phone_arm and phone_arm.name not in phone_coll.objects: phone_coll.objects.link(phone_arm)
                cloth_bones_created += int(c_rec.get("bones_created", 0))
                cloth_chains_created += int(c_rec.get("chains_created", 0)); cloth_receipts.append(c_rec)

        textures_resized = _downscale_phone_textures(phone_meshes, max_texture_size) if downscale_textures else []
        budget_summary = _measure_phone_collection(
            phone_meshes, phone_arm, triangle_budget=triangle_budget,
            max_bone_budget=max_bone_budget, max_texture_size=max_texture_size,
        )
        phone_tris = int(budget_summary["triangles"])
        return {
            "collection": phone_coll.name, "armature": phone_arm.name if phone_arm else None,
            "phone_objects": [o.name for o in phone_meshes], "hero_triangles": hero_tris, "phone_triangles": phone_tris,
            "triangle_reduction_pct": round((1.0 - phone_tris / max(hero_tris, 1)) * 100.0, 2),
            "expressions_preserved": tot_expr, "drivers_preserved": tot_drv, "uv_maps_preserved": tot_uvs,
            "color_attributes_preserved": tot_cols, "outline_modifiers_preserved": tot_outlines,
            "painted_lines_protected": tot_lines, "vertices_welded": tot_welded,
            "cloth_bones_created": cloth_bones_created, "cloth_chains_created": cloth_chains_created,
            "textures_resized": textures_resized, "budget_summary": budget_summary,
            "skipped_empty_meshes": skipped_empty_meshes,
            "meshes": mesh_receipts, "cloth_conversions": cloth_receipts,
        }
    except Exception:
        _cleanup_new_bpy_ids(snap, scn)
        raise


if bpy is not None:
    class ANGELO_OT_full_to_phone_model(bpy.types.Operator):
        bl_idname = "angelo.full_to_phone_model"
        bl_label = "Full Model to Phone Model"
        bl_description = "Convert hero character assembly non-destructively into a phone-ready rig, LODs & textures"
        bl_options = {"REGISTER", "UNDO"}

        triangle_budget: bpy.props.IntProperty(name="Triangle Budget", default=25000, min=500, max=250000)
        max_bone_budget: bpy.props.IntProperty(name="Max Bones", default=128, min=16, max=256)
        max_texture_size: bpy.props.IntProperty(name="Max Texture Size", default=1024, min=128, max=4096)
        max_influences: bpy.props.IntProperty(name="Max Influences", default=4, min=1, max=4)
        protect_painted_lines: bpy.props.BoolProperty(name="Protect Painted Lines", default=True)
        line_threshold: bpy.props.FloatProperty(name="Line Threshold", default=0.22, min=0.05, max=0.95)
        preserve_outlines: bpy.props.BoolProperty(name="Preserve Outlines", default=True)
        convert_cloth: bpy.props.BoolProperty(name="Cloth to Bones", default=True)
        cloth_chains: bpy.props.IntProperty(name="Cloth Chains (0=Auto)", default=0, min=0, max=12)
        cloth_bones_per_chain: bpy.props.IntProperty(name="Bones per Chain", default=3, min=2, max=5)
        bake_cloth_animation: bpy.props.BoolProperty(name="Bake Cloth Animation", default=True)
        downscale_textures: bpy.props.BoolProperty(name="Downscale Textures", default=True)
        collection_name: bpy.props.StringProperty(name="Phone Collection", default="")

        @classmethod
        def poll(cls, context):
            return bool(getattr(context, "selected_objects", None) or getattr(context, "active_object", None))

        def execute(self, context):
            res = convert_full_to_phone_model(
                triangle_budget=self.triangle_budget, max_bone_budget=self.max_bone_budget,
                max_texture_size=self.max_texture_size, max_influences=self.max_influences,
                protect_painted_lines=self.protect_painted_lines, line_threshold=self.line_threshold,
                preserve_outlines=self.preserve_outlines, convert_cloth=self.convert_cloth,
                cloth_chains=self.cloth_chains, cloth_bones_per_chain=self.cloth_bones_per_chain,
                bake_cloth_animation=self.bake_cloth_animation, downscale_textures=self.downscale_textures,
                collection_name=self.collection_name.strip() or None, scene=context.scene, view_layer=context.view_layer,
            )
            from .ui_text import rpt_
            self.report({"INFO"}, rpt_("Phone Model '{collection}': {hero} -> {phone} tris, {bones} cloth bones", collection=res["collection"], hero=res["hero_triangles"], phone=res["phone_triangles"], bones=res["cloth_bones_created"]))
            return {"FINISHED"}

    def register(): bpy.utils.register_class(ANGELO_OT_full_to_phone_model)
    def unregister(): bpy.utils.unregister_class(ANGELO_OT_full_to_phone_model)
