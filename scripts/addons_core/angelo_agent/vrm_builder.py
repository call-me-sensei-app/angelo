# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""VRM 1.0 and VRMA (VRMC_vrm_animation) glTF extension builders (NO_NUMPY_OK, no Blender).

Re-exports ``apply_vrm0_extension`` from ``vrm_builder_v0`` for unified imports.
"""

import math

from . import vrm_coords
from .vrm_builder_v0 import apply_vrm0_extension  # noqa: F401
from .vrm_glb import append_image_bytes
from .vrm_math import compute_world_matrices, mat3_inv
from .vrm_spec import (
    DEFAULT_LOOKAT,
    DEFAULT_META,
    DEFAULT_MTOON,
    EXPORTER_VERSION,
    HUMANOID_BONE_NAMES,
    MTOON1_SPEC_DEFAULTS,
    VRM1_DEFAULT_LICENSE_URL,
    VRM1_EXPRESSION_PRESETS,
)

_VRMA_EXCLUDED_BONES = frozenset({"leftEye", "rightEye"})
_VRMA_EXCLUDED_EXPRESSIONS = frozenset({"lookUp", "lookDown", "lookLeft", "lookRight", "neutral"})


def _add_extension_used(doc, name):
    used = doc.setdefault("extensionsUsed", [])
    if name not in used:
        used.append(name)


def _to_node_local_vec(vec, node_idx, world_mats):
    """Map a canonical VRM 1.0 world-oriented offset into ``node_idx``'s local frame (identity when normalized)."""
    x, y, z = float(vec[0]), float(vec[1]), float(vec[2])
    if node_idx is None or not (0 <= node_idx < len(world_mats)):
        return [x, y, z]
    w = world_mats[node_idx]
    lin = [[w[r][c] for c in range(3)] for r in range(3)]
    inv = mat3_inv(lin)
    return [
        inv[0][0] * x + inv[0][1] * y + inv[0][2] * z,
        inv[1][0] * x + inv[1][1] * y + inv[1][2] * z,
        inv[2][0] * x + inv[2][1] * y + inv[2][2] * z,
    ]


def _index_scene_entities(doc):
    """Index bone nodes (preferring skin joints / non-mesh nodes) separately from mesh nodes."""
    nodes = doc.get("nodes") or []
    meshes = doc.get("meshes") or []
    joint_set = {j for skin in (doc.get("skins") or ()) for j in (skin.get("joints") or ())}
    node_by_name, mesh_node_by_name, mesh_idx_by_name = {}, {}, {}

    # Priority 1: skin joints, then non-mesh nodes, then any remaining node.
    for priority in (0, 1, 2):
        for idx, nd in enumerate(nodes):
            name = nd.get("name")
            if not name or name in node_by_name:
                continue
            is_joint = idx in joint_set
            is_mesh = "mesh" in nd
            if (priority == 0 and is_joint) or (priority == 1 and not is_mesh) or priority == 2:
                node_by_name[name] = idx

    for idx, nd in enumerate(nodes):
        name = nd.get("name")
        if "mesh" in nd and name:
            mesh_node_by_name[name] = idx
            mesh_idx_by_name[name] = nd["mesh"]
    for idx, nd in enumerate(nodes):
        if "mesh" in nd:
            mi = nd["mesh"]
            mname = meshes[mi].get("name") if 0 <= mi < len(meshes) else None
            if mname and mname not in mesh_node_by_name:
                mesh_node_by_name[mname] = idx
                mesh_idx_by_name[mname] = mi
    morph_index = {
        mi: {tname: ti for ti, tname in enumerate((m.get("extras") or {}).get("targetNames") or ())}
        for mi, m in enumerate(meshes)
    }
    return node_by_name, mesh_node_by_name, mesh_idx_by_name, morph_index


def apply_vrm1_extensions(doc, bin_data, payload, *, tail_map=None, yaw_radians=0.0):
    """Inject VRM 1.0 extensions (``VRMC_vrm``, ``VRMC_materials_mtoon``, ``VRMC_springBone``, ``VRMC_node_constraint``)."""
    del yaw_radians  # Canonical authored offsets/gravity are already in VRM 1.0 (+Z forward) space.
    doc.setdefault("asset", {})["generator"] = EXPORTER_VERSION
    node_by_name, mesh_node_by_name, mesh_idx_by_name, morph_index = _index_scene_entities(doc)
    world_mats, _ = compute_world_matrices(doc)

    # Collect optional per-texture sampler dicts from material configs so imported samplers round-trip cleanly.
    key_samplers = {}
    for mcfg in (payload.get("materials") or {}).values():
        if not isinstance(mcfg, dict):
            continue
        smp_map = mcfg.get("texture_samplers") or {}
        for k_field, s_slot in (
            ("shadeTextureKey", "shade_texture"),
            ("shadingShiftTextureKey", "shading_shift_texture"),
            ("matcapTextureKey", "matcap_texture"),
            ("rimTextureKey", "rim_texture"),
            ("outlineTextureKey", "outline_texture"),
            ("uvAnimMaskTextureKey", "uv_anim_mask_texture"),
            ("emissiveTextureKey", "emissive_texture"),
        ):
            tk = mcfg.get(k_field)
            if tk and s_slot in smp_map:
                key_samplers[tk] = smp_map[s_slot]

    img_map, tex_map = {}, {}
    for key, blob in (payload.get("extra_textures") or {}).items():
        if not blob:
            continue
        raw, mime = blob if isinstance(blob, tuple) else (blob, "image/png")
        ii, ti = append_image_bytes(doc, bin_data, raw, mime_type=mime, name=key, sampler=key_samplers.get(key))
        img_map[key], tex_map[key] = ii, ti

    raw_meta = {**DEFAULT_META, **(payload.get("meta") or {})}
    authors = [str(a).strip() for a in (raw_meta.get("authors") or ()) if str(a).strip()] or ["Author"]
    meta = {
        "name": str(raw_meta.get("name") or "Avatar").strip() or "Avatar",
        "version": str(raw_meta.get("version") or "1.0"),
        "authors": authors,
        "licenseUrl": str(raw_meta.get("licenseUrl") or VRM1_DEFAULT_LICENSE_URL).strip() or VRM1_DEFAULT_LICENSE_URL,
        "avatarPermission": raw_meta.get("avatarPermission", "onlyAuthor"),
        "allowExcessivelyViolentUsage": bool(raw_meta.get("allowExcessivelyViolentUsage", False)),
        "allowExcessivelySexualUsage": bool(raw_meta.get("allowExcessivelySexualUsage", False)),
        "commercialUsage": raw_meta.get("commercialUsage", "personalNonProfit"),
        "allowPoliticalOrReligiousUsage": bool(raw_meta.get("allowPoliticalOrReligiousUsage", False)),
        "allowAntisocialOrHateUsage": bool(raw_meta.get("allowAntisocialOrHateUsage", False)),
        "creditNotation": raw_meta.get("creditNotation", "required"),
        "allowRedistribution": bool(raw_meta.get("allowRedistribution", False)),
        "modification": raw_meta.get("modification", "prohibited"),
    }
    for opt in ("copyrightInformation", "contactInformation", "thirdPartyLicenses", "otherLicenseUrl"):
        val = str(raw_meta.get(opt) or "").strip()
        if val:
            meta[opt] = val
    refs = [str(r).strip() for r in (raw_meta.get("references") or ()) if str(r).strip()]
    if refs:
        meta["references"] = refs
    if "__thumbnail__" in img_map:
        meta["thumbnailImage"] = img_map["__thumbnail__"]

    human_bones = {
        vb: {"node": node_by_name[bname]}
        for vb in HUMANOID_BONE_NAMES
        if (bname := (payload.get("humanoid") or {}).get(vb)) and bname in node_by_name
    }
    mesh_anns = [
        {"node": mesh_node_by_name[m], "type": t}
        for m, t in (payload.get("first_person_meshes") or {}).items() if m in mesh_node_by_name
    ]
    la_in = {**DEFAULT_LOOKAT, **(payload.get("look_at") or {})}
    la_type = la_in.get("type", "bone")
    if la_type == "bone" and not ("leftEye" in human_bones and "rightEye" in human_bones):
        la_type = "expression"
    head_ni = (human_bones.get("head") or {}).get("node")
    look_at = {
        "offsetFromHeadBone": _to_node_local_vec(la_in.get("offsetFromHeadBone", [0.0, 0.06, 0.0]), head_ni, world_mats),
        "type": la_type,
        "rangeMapHorizontalInner": _range_map(la_in.get("rangeMapHorizontalInner"), la_type),
        "rangeMapHorizontalOuter": _range_map(la_in.get("rangeMapHorizontalOuter"), la_type),
        "rangeMapVerticalDown": _range_map(la_in.get("rangeMapVerticalDown"), la_type),
        "rangeMapVerticalUp": _range_map(la_in.get("rangeMapVerticalUp"), la_type),
    }

    mat_idx_by_name = {
        str(m.get("name") or f"Material_{mi}"): mi for mi, m in enumerate(doc.get("materials") or ())
    }
    preset_out = {}
    for k, v in (payload.get("expressions_preset") or {}).items():
        if k not in VRM1_EXPRESSION_PRESETS:
            continue
        built = _build_expr(v, mesh_node_by_name, mesh_idx_by_name, morph_index, mat_idx_by_name, allow_empty=(k == "neutral"))
        if built is not None:
            preset_out[k] = built
    custom_out = {}
    for k, v in (payload.get("expressions_custom") or {}).items():
        if not k or k in VRM1_EXPRESSION_PRESETS:
            continue
        built = _build_expr(v, mesh_node_by_name, mesh_idx_by_name, morph_index, mat_idx_by_name, allow_empty=False)
        if built is not None:
            custom_out[k] = built

    vrm_ext = {
        "specVersion": "1.0", "meta": meta, "humanoid": {"humanBones": human_bones}, "lookAt": look_at,
    }
    if mesh_anns:
        vrm_ext["firstPerson"] = {"meshAnnotations": mesh_anns}
    if preset_out or custom_out:
        vrm_ext["expressions"] = {**({"preset": preset_out} if preset_out else {}), **({"custom": custom_out} if custom_out else {})}

    _add_extension_used(doc, "VRMC_vrm")
    doc.setdefault("extensions", {})["VRMC_vrm"] = vrm_ext
    _apply_mtoon(doc, payload.get("materials") or {}, tex_map)
    _apply_springs(
        doc, payload.get("springs") or [], payload.get("colliders") or [], node_by_name, tail_map or {}, world_mats,
        extended_colliders=payload.get("extended_colliders") or (),
    )
    _apply_constraints(doc, payload.get("node_constraints") or [], node_by_name)
    return doc, bin_data


def _range_map(val, look_at_type):
    v = val or {}
    in_max = max(0.0, float(v.get("inputMaxValue", 90.0)))
    out_scale = max(0.0, float(v.get("outputScale", 1.0 if look_at_type == "expression" else 10.0)))
    if look_at_type == "expression":
        out_scale = min(1.0, out_scale)
    return {"inputMaxValue": in_max, "outputScale": out_scale}


def _build_expr(expr, mesh_node_by_name, mesh_idx_by_name, morph_index, mat_idx_by_name=None, *, allow_empty=False):
    binds = []
    for b in expr.get("binds") or ():
        ni, mi = mesh_node_by_name.get(b.get("mesh", "")), mesh_idx_by_name.get(b.get("mesh", ""))
        if ni is None or mi is None:
            continue
        ti = (morph_index.get(mi) or {}).get(b.get("shape_key", ""))
        if ti is not None:
            binds.append({"node": ni, "index": ti, "weight": max(0.0, min(1.0, float(b.get("weight", 1.0))))})
    mat_binds = []
    for mb in expr.get("material_color_binds") or ():
        mi = (mat_idx_by_name or {}).get(mb.get("material", ""))
        if mi is None and isinstance(mb.get("material_index"), int):
            mi = mb["material_index"]
        if mi is not None:
            mat_binds.append({
                "material": mi, "type": str(mb.get("type") or "color"),
                "targetValue": [float(c) for c in (mb.get("targetValue") or [1.0, 1.0, 1.0, 1.0])[:4]],
            })
    tex_binds = []
    for tb in expr.get("texture_transform_binds") or ():
        mi = (mat_idx_by_name or {}).get(tb.get("material", ""))
        if mi is None and isinstance(tb.get("material_index"), int):
            mi = tb["material_index"]
        if mi is not None:
            tex_binds.append({
                "material": mi,
                "scale": [float(c) for c in (tb.get("scale") or [1.0, 1.0])[:2]],
                "offset": [float(c) for c in (tb.get("offset") or [0.0, 0.0])[:2]],
            })
    if not binds and not mat_binds and not tex_binds and not allow_empty:
        return None
    out = {
        "isBinary": bool(expr.get("is_binary", False)),
        "overrideBlink": expr.get("override_blink", "none"),
        "overrideLookAt": expr.get("override_look_at", "none"),
        "overrideMouth": expr.get("override_mouth", "none"),
    }
    if binds:
        out["morphTargetBinds"] = binds
    if mat_binds:
        out["materialColorBinds"] = mat_binds
    if tex_binds:
        out["textureTransformBinds"] = tex_binds
    return out


def _clamp_rq_offset(rq, alpha_mode, zwrite):
    val = int(rq)
    if alpha_mode != "BLEND":
        return 0
    return max(0, min(9, val)) if zwrite else max(-9, min(0, val))


def _apply_mtoon(doc, mat_configs, tex_map):
    used_mtoon = used_unlit = used_em_strength = False
    for mat in doc.get("materials") or ():
        cfg = mat_configs.get(mat.get("name"))
        if not cfg:
            continue
        m = {**DEFAULT_MTOON, **cfg}
        if not m.get("unlit") and not m.get("enabled", True):
            continue
        pbr = mat.setdefault("pbrMetallicRoughness", {})
        if "baseColorFactor" in cfg and cfg.get("_explicit_base_color", True):
            bcf = [float(c) for c in m["baseColorFactor"][:4]]
            if "baseColorTexture" not in pbr or any(abs(bcf[i] - 1.0) > 1e-5 for i in range(4)):
                pbr["baseColorFactor"] = bcf
        if "doubleSided" in cfg:
            if m.get("doubleSided"):
                mat["doubleSided"] = True
            else:
                mat.pop("doubleSided", None)
        explicit_alpha = cfg.get("_explicit_alpha", "alphaMode" in cfg and cfg.get("alphaMode") is not None)
        if explicit_alpha and m.get("alphaMode") in ("OPAQUE", "MASK", "BLEND"):
            mat["alphaMode"] = m["alphaMode"]
            if m["alphaMode"] == "MASK":
                mat["alphaCutoff"] = float(m.get("alphaCutoff", 0.5))
            else:
                mat.pop("alphaCutoff", None)
        elif mat.get("alphaMode", "OPAQUE") != "MASK":
            mat.pop("alphaCutoff", None)
        if any(abs(float(c)) > 1e-5 for c in m.get("emissiveFactor", (0, 0, 0))):
            mat["emissiveFactor"] = [max(0.0, min(1.0, float(c))) for c in m["emissiveFactor"][:3]]
        if cfg.get("emissiveTextureKey") in tex_map:
            mat["emissiveTexture"] = {"index": tex_map[cfg["emissiveTextureKey"]]}
        em_str = float(m.get("emissiveStrength", 1.0))
        if abs(em_str - 1.0) > 1e-4 and ("emissiveFactor" in mat or "emissiveTexture" in mat):
            mat.setdefault("extensions", {})["KHR_materials_emissive_strength"] = {"emissiveStrength": max(0.0, em_str)}
            used_em_strength = True
        if m.get("unlit"):
            mat.setdefault("extensions", {})["KHR_materials_unlit"] = {}
            used_unlit = True
            continue
        pbr["metallicFactor"], pbr["roughnessFactor"] = 0.0, 1.0
        final_alpha = mat.get("alphaMode", "OPAQUE")
        zwrite = bool(m.get("transparentWithZWrite", False)) if final_alpha == "BLEND" else False
        rq = _clamp_rq_offset(m.get("renderQueueOffsetNumber", 0), final_alpha, zwrite)
        mt = {
            "specVersion": "1.0",
            "transparentWithZWrite": zwrite,
            "renderQueueOffsetNumber": rq,
            "shadeColorFactor": [float(c) for c in m["shadeColorFactor"][:3]],
            "shadingShiftFactor": float(m["shadingShiftFactor"]),
            "shadingToonyFactor": float(m["shadingToonyFactor"]),
            "giEqualizationFactor": float(m["giEqualizationFactor"]),
            "matcapFactor": [float(c) for c in m["matcapFactor"][:3]],
            "parametricRimColorFactor": [float(c) for c in m["parametricRimColorFactor"][:3]],
            "parametricRimFresnelPowerFactor": float(m["parametricRimFresnelPowerFactor"]),
            "parametricRimLiftFactor": float(m["parametricRimLiftFactor"]),
            "rimLightingMixFactor": float(m["rimLightingMixFactor"]),
            "outlineWidthMode": m["outlineWidthMode"],
            "outlineWidthFactor": float(m["outlineWidthFactor"]),
            "outlineColorFactor": [float(c) for c in m["outlineColorFactor"][:3]],
            "outlineLightingMixFactor": float(m["outlineLightingMixFactor"]),
        }
        for k, f in (
            ("shadeTextureKey", "shadeMultiplyTexture"),
            ("matcapTextureKey", "matcapTexture"),
            ("rimTextureKey", "rimMultiplyTexture"),
            ("outlineTextureKey", "outlineWidthMultiplyTexture"),
            ("uvAnimMaskTextureKey", "uvAnimationMaskTexture"),
        ):
            if cfg.get(k) in tex_map:
                mt[f] = {"index": tex_map[cfg[k]]}
        if cfg.get("shadingShiftTextureKey") in tex_map:
            mt["shadingShiftTexture"] = {
                "index": tex_map[cfg["shadingShiftTextureKey"]],
                "scale": float(m.get("shadingShiftTextureScale", 1.0)),
            }
        # Only mirror baseColorTexture into shadeMultiplyTexture when shadeUsesBaseTexture is True (MToon 1.0 spec!).
        if "shadeMultiplyTexture" not in mt and "baseColorTexture" in pbr and m.get("shadeUsesBaseTexture", True):
            mt["shadeMultiplyTexture"] = dict(pbr["baseColorTexture"])
        for uv_field in ("uvAnimationScrollXSpeedFactor", "uvAnimationScrollYSpeedFactor", "uvAnimationRotationSpeedFactor"):
            uv_val = float(m.get(uv_field, 0.0))
            if abs(uv_val) > 1e-6:
                mt[uv_field] = uv_val
        mat.setdefault("extensions", {})["VRMC_materials_mtoon"] = mt
        used_mtoon = True
    if used_mtoon:
        _add_extension_used(doc, "VRMC_materials_mtoon")
    if used_unlit:
        _add_extension_used(doc, "KHR_materials_unlit")
    if used_em_strength:
        _add_extension_used(doc, "KHR_materials_emissive_strength")


def _apply_springs(doc, springs_in, colliders_in, node_by_name, tail_map, world_mats, *, extended_colliders=()):
    if not springs_in and not colliders_in:
        return
    ext_by_idx = {
        int(ec["index"]): ec["extension"]
        for ec in (extended_colliders or ())
        if isinstance(ec, dict) and isinstance(ec.get("index"), int) and isinstance(ec.get("extension"), dict)
    }
    used_ext_collider = False
    colliders, group_indices = [], {}
    for src_ci, col in enumerate(colliders_in):
        ni = node_by_name.get(col.get("bone"))
        if ni is None:
            continue
        rad = max(0.001, float(col.get("radius", 0.05)))
        off = _to_node_local_vec(col.get("offset", (0.0, 0.0, 0.0)), ni, world_mats)
        if col.get("shape") == "capsule":
            tail = _to_node_local_vec(col.get("tail", (0.0, -0.1, 0.0)), ni, world_mats)
            shape = {"capsule": {"offset": off, "radius": rad, "tail": tail}}
        else:
            shape = {"sphere": {"offset": off, "radius": rad}}
        col_idx = len(colliders)
        c_groups = vrm_coords.parse_collider_groups(col.get("group")) or ("Default",)
        for gname in c_groups:
            group_indices.setdefault(gname, []).append(col_idx)
        c_rec = {"node": ni, "shape": shape}
        if src_ci in ext_by_idx:
            c_rec["extensions"] = {"VRMC_springBone_extended_collider": ext_by_idx[src_ci]}
            used_ext_collider = True
        colliders.append(c_rec)

    collider_groups, group_id = [], {}
    for gname, clist in group_indices.items():
        group_id[gname] = len(collider_groups)
        collider_groups.append({"name": gname, "colliders": clist})

    def _make_joint(ni, src):
        gd = src.get("gravity_dir", (0.0, -1.0, 0.0))
        gn = math.sqrt(float(gd[0]) ** 2 + float(gd[1]) ** 2 + float(gd[2]) ** 2) or 1.0
        gdir = [float(gd[0]) / gn, float(gd[1]) / gn, float(gd[2]) / gn]
        return {
            "node": ni,
            "hitRadius": max(0.0, float(src.get("hit_radius", 0.02))),
            "stiffness": max(0.0, float(src.get("stiffness", 1.0))),
            "gravityPower": max(0.0, float(src.get("gravity_power", 0.1))),
            "gravityDir": gdir,
            "dragForce": max(0.0, min(1.0, float(src.get("drag_force", 0.4)))),
        }

    springs = []
    for sp in springs_in:
        raw_joints = sp.get("joints") or ()
        if raw_joints:
            joint_pairs = [(node_by_name[j["bone"]], j) for j in raw_joints if j.get("bone") in node_by_name]
            if not joint_pairs:
                continue
            chain = [ni for ni, _ in joint_pairs]
            if chain[-1] in tail_map:
                joint_pairs.append((tail_map[chain[-1]], joint_pairs[-1][1]))
                chain.append(tail_map[chain[-1]])
            if len(joint_pairs) < 2:
                continue
            joints = [_make_joint(ni, jdef) for ni, jdef in joint_pairs]
        else:
            chain = [node_by_name[b] for b in (sp.get("bones") or ()) if b in node_by_name]
            if not chain:
                continue
            if chain[-1] in tail_map:
                chain.append(tail_map[chain[-1]])
            if len(chain) < 2:
                continue
            joints = [_make_joint(ni, sp) for ni in chain]
        entry = {"name": str(sp.get("name") or "Spring"), "joints": joints}
        cgs = [group_id[g] for g in (sp.get("collider_groups") or ()) if g in group_id]
        if cgs:
            entry["colliderGroups"] = cgs
        if sp.get("center_bone") in node_by_name:
            entry["center"] = node_by_name[sp["center_bone"]]
        springs.append(entry)

    if not springs and not colliders:
        return
    ext = {"specVersion": "1.0"}
    if colliders:
        ext["colliders"] = colliders
    if collider_groups:
        ext["colliderGroups"] = collider_groups
    if springs:
        ext["springs"] = springs
    _add_extension_used(doc, "VRMC_springBone")
    if used_ext_collider:
        _add_extension_used(doc, "VRMC_springBone_extended_collider")
    doc.setdefault("extensions", {})["VRMC_springBone"] = ext


def _apply_constraints(doc, constraints_in, node_by_name):
    nodes = doc.get("nodes") or []
    any_written = False
    deps = {}

    def creates_cycle(dst, src):
        cur, seen = src, set()
        while cur is not None and cur not in seen:
            if cur == dst:
                return True
            seen.add(cur)
            cur = deps.get(cur)
        return False

    for item in constraints_in:
        dst, src = node_by_name.get(item.get("node")), node_by_name.get(item.get("source"))
        if dst is None or src is None or dst == src or dst in deps or creates_cycle(dst, src):
            continue
        w = max(0.0, min(1.0, float(item.get("weight", 1.0))))
        kind = item.get("kind")
        if kind == "roll":
            c = {"roll": {"source": src, "rollAxis": item.get("rollAxis", "Y"), "weight": w}}
        elif kind == "aim":
            c = {"aim": {"source": src, "aimAxis": item.get("aimAxis", "PositiveZ"), "weight": w}}
        elif kind == "rotation":
            c = {"rotation": {"source": src, "weight": w}}
        else:
            continue
        deps[dst] = src
        nodes[dst].setdefault("extensions", {})["VRMC_node_constraint"] = {"specVersion": "1.0", "constraint": c}
        any_written = True
    if any_written:
        _add_extension_used(doc, "VRMC_node_constraint")


def apply_vrma_extension(doc, humanoid_map, expression_nodes=None, look_at_node=None):
    """Inject ``VRMC_vrm_animation`` 1.0 extension onto an animation-only glTF document."""
    doc.setdefault("asset", {})["generator"] = EXPORTER_VERSION
    node_by_name, _, _, _ = _index_scene_entities(doc)
    human_bones = {
        vb: {"node": node_by_name[bname]}
        for vb in HUMANOID_BONE_NAMES
        if vb not in _VRMA_EXCLUDED_BONES and (bname := (humanoid_map or {}).get(vb)) and bname in node_by_name
    }
    vrma = {"specVersion": "1.0"}
    if human_bones:
        vrma["humanoid"] = {"humanBones": human_bones}
    if expression_nodes:
        preset = {k: {"node": v} for k, v in expression_nodes.items() if k in VRM1_EXPRESSION_PRESETS and k not in _VRMA_EXCLUDED_EXPRESSIONS}
        custom = {k: {"node": v} for k, v in expression_nodes.items() if k not in VRM1_EXPRESSION_PRESETS and k not in _VRMA_EXCLUDED_EXPRESSIONS}
        if preset or custom:
            vrma["expressions"] = {**({"preset": preset} if preset else {}), **({"custom": custom} if custom else {})}
    if look_at_node is not None:
        vrma["lookAt"] = {"node": int(look_at_node)}
    _add_extension_used(doc, "VRMC_vrm_animation")
    doc.setdefault("extensions", {})["VRMC_vrm_animation"] = vrma
    return doc
