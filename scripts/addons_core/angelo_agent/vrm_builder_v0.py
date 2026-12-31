# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""VRM 0.x (specVersion 0.0) glTF root extension builder (NO_NUMPY_OK, no Blender).

Compatible with UniVRM 0.x, VSeeFace, VMagicMirror, Luppet, and legacy VRChat/Unity converters.
"""

import math

from . import vrm_coords
from .vrm_glb import append_image_bytes
from .vrm_spec import (
    DEFAULT_LOOKAT,
    DEFAULT_META,
    DEFAULT_MTOON,
    EXPORTER_VERSION,
    FIRST_PERSON_TO_VRM0,
    HUMANOID_BONE_NAMES,
    LOOKAT_TO_VRM0,
    MTOON_OUTLINE_TO_VRM0_INT,
    VRM1_TO_VRM0_AVATAR_PERMISSION,
    VRM1_TO_VRM0_COMMERCIAL,
    VRM1_TO_VRM0_PRESET,
    linear_to_srgb,
    mtoon1_to_vrm0_params,
    vrm0_bone_name,
)


def _vrm1_to_vrm0_vec3(vec):
    """Map canonical VRM 1.0 (+X left, +Y up, +Z forward) to VRM 0.x Unity-LH (-X left, +Y up, +Z forward)."""
    return [-float(vec[0]), float(vec[1]), float(vec[2])]


def _add_ext(doc, name):
    used = doc.setdefault("extensionsUsed", [])
    if name not in used:
        used.append(name)


def _index_vrm0_entities(doc):
    nodes = doc.get("nodes") or []
    meshes = doc.get("meshes") or []
    joint_set = {j for skin in (doc.get("skins") or ()) for j in (skin.get("joints") or ())}
    node_by_name, mesh_idx_by_name = {}, {}
    for priority in (0, 1, 2):
        for idx, nd in enumerate(nodes):
            name = nd.get("name")
            if not name or name in node_by_name:
                continue
            is_joint, is_mesh = idx in joint_set, "mesh" in nd
            if (priority == 0 and is_joint) or (priority == 1 and not is_mesh) or priority == 2:
                node_by_name[name] = idx
    for nd in nodes:
        if "mesh" in nd:
            name = nd.get("name")
            if name:
                mesh_idx_by_name[name] = nd["mesh"]
    for nd in nodes:
        if "mesh" in nd:
            mi = nd["mesh"]
            mname = meshes[mi].get("name") if 0 <= mi < len(meshes) else None
            if mname and mname not in mesh_idx_by_name:
                mesh_idx_by_name[mname] = mi
    morph_index = {
        mi: {tname: ti for ti, tname in enumerate((m.get("extras") or {}).get("targetNames") or ())}
        for mi, m in enumerate(meshes)
    }
    return node_by_name, mesh_idx_by_name, morph_index


def apply_vrm0_extension(doc, bin_data, payload, *, yaw_radians=math.pi):
    """Inject legacy VRM 0.x ``VRM`` root extension into ``(doc, bin_data)``."""
    del yaw_radians  # Offsets convert directly from canonical VRM 1.0 to VRM 0.x Unity coordinates.
    doc.setdefault("asset", {})["generator"] = EXPORTER_VERSION
    node_by_name, mesh_idx_by_name, morph_index = _index_vrm0_entities(doc)

    tex_map = {}
    for key, blob in (payload.get("extra_textures") or {}).items():
        if not blob:
            continue
        raw, mime = blob if isinstance(blob, tuple) else (blob, "image/png")
        _, tex_i = append_image_bytes(doc, bin_data, raw, mime_type=mime, name=key)
        tex_map[key] = tex_i

    # 1. Meta (exact VRM 0.0 schema spellings)
    raw_meta = {**DEFAULT_META, **(payload.get("meta") or {})}
    authors = [str(a).strip() for a in (raw_meta.get("authors") or ()) if str(a).strip()]
    refs = [str(r).strip() for r in (raw_meta.get("references") or ()) if str(r).strip()]
    meta = {
        "title": str(raw_meta.get("name") or "Avatar").strip() or "Avatar",
        "version": str(raw_meta.get("version") or "1.0"),
        "author": ", ".join(authors) if authors else "Author",
        "contactInformation": str(raw_meta.get("contactInformation") or ""),
        "reference": ", ".join(refs),
        "allowedUserName": VRM1_TO_VRM0_AVATAR_PERMISSION.get(raw_meta.get("avatarPermission", "onlyAuthor"), "OnlyAuthor"),
        "violentUssageName": "Allow" if raw_meta.get("allowExcessivelyViolentUsage") else "Disallow",
        "sexualUssageName": "Allow" if raw_meta.get("allowExcessivelySexualUsage") else "Disallow",
        "commercialUssageName": VRM1_TO_VRM0_COMMERCIAL.get(raw_meta.get("commercialUsage", "personalNonProfit"), "Disallow"),
        "otherPermissionUrl": str(raw_meta.get("otherPermissionUrl") or ""),
        "licenseName": raw_meta.get("vrm0LicenseName", "Redistribution_Prohibited"),
        "otherLicenseUrl": str(raw_meta.get("otherLicenseUrl") or ""),
    }
    if "__thumbnail__" in tex_map:
        meta["texture"] = tex_map["__thumbnail__"]

    # 2. Humanoid
    human_bones = []
    for vrm1_b in HUMANOID_BONE_NAMES:
        bname = (payload.get("humanoid") or {}).get(vrm1_b)
        if bname and bname in node_by_name:
            human_bones.append({"bone": vrm0_bone_name(vrm1_b), "node": node_by_name[bname], "useDefaultValues": True})
    humanoid = {
        "humanBones": human_bones, "armStretch": 0.05, "legStretch": 0.05,
        "upperArmTwist": 0.5, "lowerArmTwist": 0.5, "upperLegTwist": 0.5, "lowerLegTwist": 0.5,
        "feetSpacing": 0.0, "hasTranslationDoF": False,
    }

    # 3. FirstPerson & LookAt
    head_bone = (payload.get("humanoid") or {}).get("head")
    fp_bone = node_by_name.get(head_bone, -1) if head_bone else -1
    la_in = {**DEFAULT_LOOKAT, **(payload.get("look_at") or {})}
    off = _vrm1_to_vrm0_vec3(la_in.get("offsetFromHeadBone", [0.0, 0.06, 0.0]))
    has_eyes = all((payload.get("humanoid") or {}).get(k) in node_by_name for k in ("leftEye", "rightEye"))
    la_type = la_in.get("type", "bone")
    if la_type == "bone" and not has_eyes:
        la_type = "expression"
    first_person = {
        "firstPersonBone": fp_bone,
        "firstPersonBoneOffset": {"x": off[0], "y": off[1], "z": off[2]},
        "meshAnnotations": [
            {"mesh": mesh_idx_by_name[m], "firstPersonFlag": FIRST_PERSON_TO_VRM0.get(t, "Auto")}
            for m, t in (payload.get("first_person_meshes") or {}).items() if m in mesh_idx_by_name
        ],
        "lookAtTypeName": LOOKAT_TO_VRM0.get(la_type, "BlendShape"),
        "lookAtHorizontalInner": _degreemap(la_in.get("rangeMapHorizontalInner"), la_type),
        "lookAtHorizontalOuter": _degreemap(la_in.get("rangeMapHorizontalOuter"), la_type),
        "lookAtVerticalDown": _degreemap(la_in.get("rangeMapVerticalDown"), la_type),
        "lookAtVerticalUp": _degreemap(la_in.get("rangeMapVerticalUp"), la_type),
    }

    # 4. BlendShapeMaster
    bs_groups = []
    for pname, expr in (payload.get("expressions_preset") or {}).items():
        v0p = VRM1_TO_VRM0_PRESET.get(pname, "unknown")
        disp = v0p.upper() if len(v0p) == 1 else pname.capitalize()
        grp = _bs_group(disp, v0p, expr, mesh_idx_by_name, morph_index)
        if grp["binds"] or v0p == "neutral":
            bs_groups.append(grp)
    for cname, expr in (payload.get("expressions_custom") or {}).items():
        grp = _bs_group(cname, "unknown", expr, mesh_idx_by_name, morph_index)
        if grp["binds"]:
            bs_groups.append(grp)

    # 5. SecondaryAnimation & MaterialProperties
    secondary = _secondary(payload.get("springs") or [], payload.get("colliders") or [], node_by_name)
    mat_props = _materials(doc, payload.get("materials") or {}, tex_map)

    _add_ext(doc, "VRM")
    doc.setdefault("extensions", {})["VRM"] = {
        "exporterVersion": EXPORTER_VERSION, "specVersion": "0.0",
        "meta": meta, "humanoid": humanoid, "firstPerson": first_person,
        "blendShapeMaster": {"blendShapeGroups": bs_groups},
        "secondaryAnimation": secondary, "materialProperties": mat_props,
    }
    return doc, bin_data


def _degreemap(rm, look_at_type):
    v = rm or {}
    x_range = max(0.0, float(v.get("inputMaxValue", 90.0)))
    y_range = max(0.0, float(v.get("outputScale", 1.0 if look_at_type == "expression" else 10.0)))
    if look_at_type == "expression":
        y_range = min(1.0, y_range)
    return {"curve": [0, 0, 0, 1, 1, 1, 1, 0], "xRange": x_range, "yRange": y_range}


def _bs_group(name, preset_name, expr, mesh_idx_by_name, morph_index):
    binds = []
    for b in expr.get("binds") or ():
        mi = mesh_idx_by_name.get(b.get("mesh", ""))
        if mi is None:
            continue
        ti = (morph_index.get(mi) or {}).get(b.get("shape_key", ""))
        if ti is None:
            continue
        binds.append({"mesh": mi, "index": ti, "weight": max(0.0, min(100.0, float(b.get("weight", 1.0)) * 100.0))})
    return {"name": name, "presetName": preset_name, "binds": binds, "materialValues": [], "isBinary": bool(expr.get("is_binary", False))}


def _secondary(springs_in, colliders_in, node_by_name):
    by_key, group_to_ids, collider_groups = {}, {}, []
    for col in colliders_in:
        ni = node_by_name.get(col.get("bone"))
        if ni is None:
            continue
        c_groups = vrm_coords.parse_collider_groups(col.get("group")) or ("Default",)
        rad = max(0.001, float(col.get("radius", 0.05)))
        off = _vrm1_to_vrm0_vec3(col.get("offset", (0.0, 0.0, 0.0)))
        for grp in c_groups:
            key = (grp, ni)
            if key not in by_key:
                cgi = len(collider_groups)
                by_key[key] = cgi
                group_to_ids.setdefault(grp, []).append(cgi)
                collider_groups.append({"node": ni, "colliders": []})
            cg = collider_groups[by_key[key]]
            if col.get("shape") == "capsule":
                tail = _vrm1_to_vrm0_vec3(col.get("tail", (0.0, -0.1, 0.0)))
                for t in (0.0, 0.5, 1.0):
                    p = [off[k] + (tail[k] - off[k]) * t for k in range(3)]
                    cg["colliders"].append({"offset": {"x": p[0], "y": p[1], "z": p[2]}, "radius": rad})
            else:
                cg["colliders"].append({"offset": {"x": off[0], "y": off[1], "z": off[2]}, "radius": rad})

    bone_groups = []
    for sp in springs_in:
        root_b = sp.get("root_bone") or (sp.get("bones")[0] if sp.get("bones") else None)
        if not root_b or root_b not in node_by_name:
            continue
        gd = _vrm1_to_vrm0_vec3(sp.get("gravity_dir", (0.0, -1.0, 0.0)))
        gn = math.sqrt(gd[0] ** 2 + gd[1] ** 2 + gd[2] ** 2) or 1.0
        cg_ids = [cid for g in (sp.get("collider_groups") or ()) for cid in group_to_ids.get(g, ())]
        cb = sp.get("center_bone")
        bone_groups.append({
            "comment": str(sp.get("name") or root_b),
            "stiffiness": max(0.0, float(sp.get("stiffness", 1.0))),
            "gravityPower": max(0.0, float(sp.get("gravity_power", 0.1))),
            "gravityDir": {"x": gd[0] / gn, "y": gd[1] / gn, "z": gd[2] / gn},
            "dragForce": max(0.0, min(1.0, float(sp.get("drag_force", 0.4)))),
            "center": node_by_name.get(cb, -1) if cb else -1,
            "hitRadius": max(0.0, float(sp.get("hit_radius", 0.02))),
            "bones": [node_by_name[root_b]], "colliderGroups": cg_ids,
        })
    return {"boneGroups": bone_groups, "colliderGroups": collider_groups}


def _blend_props_vrm0(alpha_mode, zwrite, rq_offset):
    if alpha_mode == "MASK":
        return 1.0, "TransparentCutout", 2450 + rq_offset, 1.0, 0.0, 1.0, 1.0
    if alpha_mode == "BLEND":
        if zwrite:
            return 3.0, "Transparent", 2501 + rq_offset, 5.0, 10.0, 1.0, 0.0
        return 2.0, "Transparent", 3000 + rq_offset, 5.0, 10.0, 0.0, 0.0
    return 0.0, "Opaque", 2000 + rq_offset, 1.0, 0.0, 1.0, 0.0


def _materials(doc, mat_configs, tex_map):
    out, used_unlit = [], False
    for mat in doc.get("materials") or ():
        name = mat.get("name") or "Material"
        cfg = mat_configs.get(name) or {}
        m = {**DEFAULT_MTOON, **cfg}
        pbr = mat.get("pbrMetallicRoughness") or {}
        if "baseColorTexture" in pbr:
            base_src = pbr.get("baseColorFactor") or [1.0, 1.0, 1.0, 1.0]
        else:
            base_src = cfg.get("baseColorFactor") or pbr.get("baseColorFactor") or [1.0, 1.0, 1.0, 1.0]
        base_lin = (list(base_src) + [1.0] * 4)[:4]
        base_s = [linear_to_srgb(base_lin[0]), linear_to_srgb(base_lin[1]), linear_to_srgb(base_lin[2]), float(base_lin[3])]
        sh = m["shadeColorFactor"]
        shade_s = [linear_to_srgb(sh[0]), linear_to_srgb(sh[1]), linear_to_srgb(sh[2]), 1.0]

        explicit_alpha = cfg.get("_explicit_alpha", "alphaMode" in cfg and cfg.get("alphaMode") is not None)
        am = m.get("alphaMode") if explicit_alpha else mat.get("alphaMode", "OPAQUE")
        am = am if am in ("OPAQUE", "MASK", "BLEND") else "OPAQUE"
        zwrite = bool(m.get("transparentWithZWrite", False)) if am == "BLEND" else False
        rq_off = int(m.get("renderQueueOffsetNumber", 0))
        blend, rtype, rq, src_b, dst_b, z_w, a2m = _blend_props_vrm0(am, zwrite, rq_off)

        tp = {}
        if "baseColorTexture" in pbr:
            tp["_MainTex"] = pbr["baseColorTexture"]["index"]
            if m.get("shadeUsesBaseTexture", True):
                tp["_ShadeTexture"] = pbr["baseColorTexture"]["index"]
        if "normalTexture" in mat:
            tp["_BumpMap"] = mat["normalTexture"]["index"]
        if "emissiveTexture" in mat:
            tp["_EmissionMap"] = mat["emissiveTexture"]["index"]
        for k, prop in (("shadeTextureKey", "_ShadeTexture"), ("matcapTextureKey", "_SphereAdd"),
                        ("rimTextureKey", "_RimTexture"), ("outlineTextureKey", "_OutlineWidthTexture"),
                        ("uvAnimMaskTextureKey", "_UvAnimMaskTexture"), ("emissiveTextureKey", "_EmissionMap")):
            if cfg.get(k) in tex_map:
                tp[prop] = tex_map[cfg[k]]

        if m.get("unlit"):
            mat.setdefault("extensions", {})["KHR_materials_unlit"] = {}
            used_unlit = True
            unlit_shader = {
                0.0: "VRM/UnlitTexture", 1.0: "VRM/UnlitCutout",
                2.0: "VRM/UnlitTransparent", 3.0: "VRM/UnlitTransparentZWrite",
            }[blend]
            out.append({"name": name, "shader": unlit_shader, "renderQueue": rq,
                        "floatProperties": {"_Cutoff": float(m.get("alphaCutoff", mat.get("alphaCutoff", 0.5)))},
                        "vectorProperties": {"_Color": base_s},
                        "textureProperties": {k: v for k, v in tp.items() if k == "_MainTex"},
                        "keywordMap": {}, "tagMap": {"RenderType": rtype}})
            continue
        if not m.get("enabled", True):
            out.append({"name": name, "shader": "VRM_USE_GLTFSHADER", "renderQueue": rq,
                        "floatProperties": {}, "vectorProperties": {}, "textureProperties": {}, "keywordMap": {}, "tagMap": {}})
            continue

        shade_shift_0, shade_toony_0, indirect_0 = mtoon1_to_vrm0_params(
            m["shadingShiftFactor"], m["shadingToonyFactor"], m["giEqualizationFactor"],
        )
        rim, ol, em = m["parametricRimColorFactor"], m["outlineColorFactor"], m.get("emissiveFactor", [0.0, 0.0, 0.0])
        em_str = max(0.0, float(m.get("emissiveStrength", 1.0)))
        # Match Blender VRM Add-on vrm0_exporter: _RimColor & _EmissionColor in VRM 0.x are sRGB (with HDR scale).
        rim_s = [linear_to_srgb(rim[0]), linear_to_srgb(rim[1]), linear_to_srgb(rim[2]), 1.0]
        em_s = [linear_to_srgb(em[0]) * em_str, linear_to_srgb(em[1]) * em_str, linear_to_srgb(em[2]) * em_str, 1.0]
        kw = {}
        if "_BumpMap" in tp:
            kw["_NORMALMAP"] = True
        if am == "MASK":
            kw["_ALPHATEST_ON"] = True
        elif am == "BLEND":
            kw["_ALPHABLEND_ON"] = True
        om = MTOON_OUTLINE_TO_VRM0_INT.get(m["outlineWidthMode"], 0.0)
        # Per Blender VRM Add-on: worldCoordinates multiplies by 100; screenCoordinates multiplies by 200.
        ow_mult = 200.0 if m["outlineWidthMode"] == "screenCoordinates" else 100.0
        ol_mix = float(m["outlineLightingMixFactor"])
        if om == 1.0:
            kw["MTOON_OUTLINE_WIDTH_WORLD"] = True
            kw["MTOON_OUTLINE_COLOR_MIXED" if ol_mix > 1e-4 else "MTOON_OUTLINE_COLOR_FIXED"] = True
        elif om == 2.0:
            kw["MTOON_OUTLINE_WIDTH_SCREEN"] = True
            kw["MTOON_OUTLINE_COLOR_MIXED" if ol_mix > 1e-4 else "MTOON_OUTLINE_COLOR_FIXED"] = True
        out.append({
            "name": name, "shader": "VRM/MToon", "renderQueue": rq,
            "floatProperties": {
                "_Cutoff": float(m.get("alphaCutoff", mat.get("alphaCutoff", 0.5))),
                "_BumpScale": 1.0, "_ReceiveShadowRate": 1.0, "_ShadingGradeRate": 1.0,
                "_ShadeShift": shade_shift_0, "_ShadeToony": shade_toony_0,
                "_LightColorAttenuation": 0.0, "_IndirectLightIntensity": indirect_0,
                "_RimLightingMix": float(m["rimLightingMixFactor"]),
                "_RimFresnelPower": float(m["parametricRimFresnelPowerFactor"]),
                "_RimLift": float(m["parametricRimLiftFactor"]),
                "_OutlineWidthMode": om, "_OutlineWidth": float(m["outlineWidthFactor"]) * ow_mult,
                "_OutlineScaledMaxDistance": 1.0, "_OutlineColorMode": 1.0 if ol_mix > 1e-4 else 0.0,
                "_OutlineLightingMix": ol_mix, "_BlendMode": blend,
                "_SrcBlend": src_b, "_DstBlend": dst_b, "_ZWrite": z_w, "_AlphaToMask": a2m,
                "_CullMode": 0.0 if m.get("doubleSided") else 2.0, "_OutlineCullMode": 1.0, "_DebugMode": 0.0,
                "_UvAnimScrollX": float(m.get("uvAnimationScrollXSpeedFactor", 0.0)),
                "_UvAnimScrollY": float(m.get("uvAnimationScrollYSpeedFactor", 0.0)),
                "_UvAnimRotation": float(m.get("uvAnimationRotationSpeedFactor", 0.0)),
            },
            "vectorProperties": {
                "_Color": base_s, "_ShadeColor": shade_s,
                "_EmissionColor": em_s,
                "_RimColor": rim_s,
                "_OutlineColor": [linear_to_srgb(ol[0]), linear_to_srgb(ol[1]), linear_to_srgb(ol[2]), 1.0],
            },
            "textureProperties": tp, "keywordMap": kw, "tagMap": {"RenderType": rtype},
        })
    if used_unlit:
        _add_ext(doc, "KHR_materials_unlit")
    return out
