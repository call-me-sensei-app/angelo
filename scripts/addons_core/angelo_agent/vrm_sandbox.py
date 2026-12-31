# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native VRM 1.0 / 0.x Importer, Unified SpringBone Verlet Sandbox & VTuber Preview."""

import json
import math
import os
from pathlib import Path
import time

from . import face_audio_lipsync as lipsync, gltf_morph, grant_guard, vrm_coords, vrm_glb
from .vrm_math import compute_world_matrices
from .vrm_spec import (
    EXPRESSION_OVERRIDE_TYPES,
    VRM0_LICENSE_NAMES,
    VRM0_TO_FIRST_PERSON,
    VRM0_TO_LOOKAT,
    VRM0_TO_VRM1_AVATAR_PERMISSION,
    VRM0_TO_VRM1_COMMERCIAL,
    VRM1_AVATAR_PERMISSIONS,
    VRM1_COMMERCIAL_USAGE,
    VRM1_CREDIT_NOTATION,
    VRM1_EXPRESSION_PRESETS,
    VRM1_MODIFICATION,
    parse_vrm0_mtoon_material,
    parse_vrm1_mtoon_material,
    vrm0_to_vrm1_bone_name,
)
from .vrm_spring_solver import SpringBoneWorld, SpringCollider, SpringJoint, _quat_from_two_vecs, _v_norm  # noqa: F401

try:
    import bpy
    from bpy_extras.io_utils import ImportHelper
    from mathutils import Euler, Quaternion, Vector
except ImportError:
    bpy = None
    class ImportHelper:  # noqa: N801
        pass
    Euler = Quaternion = Vector = None


def parse_vrm_metadata(glb_bytes):
    """Strictly parse VRM 1.0 (``VRMC_vrm``) or VRM 0.x (``VRM``) GLB metadata into canonical VRM 1.0 space."""
    doc, _bin_chunk = vrm_glb.parse_glb(glb_bytes)
    exts = doc.get("extensions") or {}
    nodes = doc.get("nodes") or []
    meshes = doc.get("meshes") or []
    materials = doc.get("materials") or []
    samplers = doc.get("samplers") or []
    textures = doc.get("textures") or []
    world_mats, _parent_of = compute_world_matrices(doc)

    def _node_name(idx):
        if isinstance(idx, int) and not isinstance(idx, bool) and 0 <= idx < len(nodes):
            return str(nodes[idx].get("name") or f"Node_{idx}")
        return ""

    def _sampler_for_tex(ti):
        if isinstance(ti, int) and 0 <= ti < len(textures):
            si = textures[ti].get("sampler")
            if isinstance(si, int) and 0 <= si < len(samplers):
                return dict(samplers[si])
        return None

    def _attach_tex_samplers(parsed_mt):
        if not isinstance(parsed_mt, dict):
            return parsed_mt
        tmap = parsed_mt.get("textures") or {}
        s_out = {}
        for k, ti in tmap.items():
            smp = _sampler_for_tex(ti)
            if smp:
                s_out[k] = smp
        if s_out:
            parsed_mt["texture_samplers"] = s_out
        return parsed_mt

    if "VRMC_vrm" in exts:
        vrm1 = exts["VRMC_vrm"] or {}
        meta = dict(vrm1.get("meta") or {})
        hum_raw = (vrm1.get("humanoid") or {}).get("humanBones") or {}
        humanoid = {str(k): _node_name(v.get("node")) for k, v in hum_raw.items() if isinstance(v, dict)}

        exprs = {}
        preset_map = (vrm1.get("expressions") or {}).get("preset") or {}
        custom_map = (vrm1.get("expressions") or {}).get("custom") or {}
        for is_custom, group in ((False, preset_map), (True, custom_map)):
            for ename, edef in group.items():
                edef = edef or {}
                binds = []
                for b in edef.get("morphTargetBinds") or ():
                    ni = b.get("node")
                    mi = nodes[ni].get("mesh") if isinstance(ni, int) and 0 <= ni < len(nodes) else None
                    mname = _node_name(ni)
                    t_names = ((meshes[mi].get("extras") or {}).get("targetNames") or []) if isinstance(mi, int) and 0 <= mi < len(meshes) else []
                    bi = int(b.get("index", 0))
                    sk = str(t_names[bi]) if 0 <= bi < len(t_names) else f"Key_{bi}"
                    binds.append({"mesh": mname, "node_index": ni, "shape_key": sk, "weight": float(b.get("weight", 1.0))})
                mat_binds = []
                for mb in edef.get("materialColorBinds") or ():
                    if isinstance(mb, dict):
                        mi = mb.get("material")
                        m_name = str(materials[mi].get("name") or f"Material_{mi}") if isinstance(mi, int) and 0 <= mi < len(materials) else ""
                        mat_binds.append({
                            "material": m_name,
                            "material_index": mi,
                            "type": str(mb.get("type") or "color"),
                            "targetValue": list(mb.get("targetValue") or [1.0, 1.0, 1.0, 1.0]),
                        })
                tex_binds = []
                for tb in edef.get("textureTransformBinds") or ():
                    if isinstance(tb, dict):
                        mi = tb.get("material")
                        m_name = str(materials[mi].get("name") or f"Material_{mi}") if isinstance(mi, int) and 0 <= mi < len(materials) else ""
                        tex_binds.append({
                            "material": m_name,
                            "material_index": mi,
                            "scale": list(tb.get("scale") or [1.0, 1.0]),
                            "offset": list(tb.get("offset") or [0.0, 0.0]),
                        })
                ov_b = str(edef.get("overrideBlink") or "none")
                ov_l = str(edef.get("overrideLookAt") or "none")
                ov_m = str(edef.get("overrideMouth") or "none")
                exprs[str(ename)] = {
                    "is_custom": is_custom or (str(ename) not in VRM1_EXPRESSION_PRESETS),
                    "is_binary": bool(edef.get("isBinary", False)),
                    "override_blink": ov_b if ov_b in EXPRESSION_OVERRIDE_TYPES else "none",
                    "override_look_at": ov_l if ov_l in EXPRESSION_OVERRIDE_TYPES else "none",
                    "override_mouth": ov_m if ov_m in EXPRESSION_OVERRIDE_TYPES else "none",
                    "binds": binds,
                    **({"material_color_binds": mat_binds} if mat_binds else {}),
                    **({"texture_transform_binds": tex_binds} if tex_binds else {}),
                }

        fp_meshes = []
        for ann in ((vrm1.get("firstPerson") or {}).get("meshAnnotations") or ()):
            if isinstance(ann, dict):
                ni = ann.get("node")
                mname = _node_name(ni)
                atype = str(ann.get("type") or "auto")
                if mname:
                    fp_meshes.append({"mesh": mname, "node_index": ni, "annotation": atype})

        sb_ext = exts.get("VRMC_springBone") or {}
        colliders = []
        extended_colliders = []
        for ci, c in enumerate(sb_ext.get("colliders") or ()):
            ni = c.get("node")
            bname = _node_name(ni)
            sh = c.get("shape") or {}
            ext_col = (c.get("extensions") or {}).get("VRMC_springBone_extended_collider")
            if isinstance(ext_col, dict):
                extended_colliders.append({"index": ci, "bone": bname, "extension": ext_col})
            if "capsule" in sh:
                cap = sh["capsule"]
                off = vrm_coords.gltf_node_local_to_vrm1(cap.get("offset") or [0.0, 0.0, 0.0], ni, world_mats, is_vrm0=False)
                tail = vrm_coords.gltf_node_local_to_vrm1(cap.get("tail") or [0.0, 0.1, 0.0], ni, world_mats, is_vrm0=False)
                colliders.append({"bone": bname, "shape": "capsule", "offset": off, "tail": tail, "radius": float(cap.get("radius", 0.05))})
            elif "sphere" in sh:
                sph = sh["sphere"]
                off = vrm_coords.gltf_node_local_to_vrm1(sph.get("offset") or [0.0, 0.0, 0.0], ni, world_mats, is_vrm0=False)
                colliders.append({"bone": bname, "shape": "sphere", "offset": off, "tail": [0.0, 0.0, 0.0], "radius": float(sph.get("radius", 0.05))})
            else:
                colliders.append({"bone": bname, "shape": "sphere", "offset": [0.0, 0.0, 0.0], "tail": [0.0, 0.0, 0.0], "radius": 0.05})
        col_groups = [{"name": str(g.get("name") or f"Group_{i}"), "colliders": list(g.get("colliders") or ())}
                      for i, g in enumerate(sb_ext.get("colliderGroups") or ())]
        springs = []
        for s in sb_ext.get("springs") or ():
            joints = [{
                "bone": _node_name(j.get("node")), "hit_radius": float(j.get("hitRadius", 0.02)),
                "stiffness": float(j.get("stiffness", 1.0)), "gravity_power": float(j.get("gravityPower", 0.0)),
                "gravity_dir": list(j.get("gravityDir") or [0.0, -1.0, 0.0]),
                "drag_force": float(j.get("dragForce", 0.4)),
            } for j in s.get("joints") or ()]
            springs.append({"name": str(s.get("name") or "Spring"), "center_bone": _node_name(s.get("center")),
                            "joints": joints, "collider_groups": list(s.get("colliderGroups") or ())})

        node_constraints = []
        for ni, nd in enumerate(nodes):
            nc = (nd.get("extensions") or {}).get("VRMC_node_constraint")
            if not isinstance(nc, dict):
                continue
            con = nc.get("constraint") or {}
            for kind in ("roll", "aim", "rotation"):
                if kind in con and isinstance(con[kind], dict):
                    rec = con[kind]
                    entry = {
                        "node": _node_name(ni),
                        "source": _node_name(rec.get("source")),
                        "kind": kind,
                        "weight": float(rec.get("weight", 1.0)),
                    }
                    if kind == "roll":
                        entry["rollAxis"] = str(rec.get("rollAxis") or "Y")
                    elif kind == "aim":
                        entry["aimAxis"] = str(rec.get("aimAxis") or "PositiveZ")
                    node_constraints.append(entry)
                    break

        mtoons = {}
        mtoons_by_index = []
        for mi, m in enumerate(materials):
            parsed_mt = _attach_tex_samplers(parse_vrm1_mtoon_material(m))
            mname = str(m.get("name") or f"Material_{mi}")
            mtoons_by_index.append((mname, parsed_mt))
            if parsed_mt is not None and mname not in mtoons:
                mtoons[mname] = parsed_mt

        look_at_raw = vrm1.get("lookAt") or {}
        head_ni = (hum_raw.get("head") or {}).get("node") if isinstance(hum_raw.get("head"), dict) else None
        look_at = {}
        if look_at_raw.get("type") in ("bone", "expression"):
            look_at["type"] = look_at_raw["type"]
        if isinstance(look_at_raw.get("offsetFromHeadBone"), (list, tuple)) and len(look_at_raw["offsetFromHeadBone"]) >= 3:
            look_at["offset"] = vrm_coords.gltf_node_local_to_vrm1(
                look_at_raw["offsetFromHeadBone"], head_ni, world_mats, is_vrm0=False,
            )
        for jkey, akey, in_key in (
            ("rangeMapHorizontalInner", "h_inner", "h_inner_in"),
            ("rangeMapHorizontalOuter", "h_outer", "h_outer_in"),
            ("rangeMapVerticalDown", "v_down", "v_down_in"),
            ("rangeMapVerticalUp", "v_up", "v_up_in"),
        ):
            rm = look_at_raw.get(jkey)
            if isinstance(rm, dict):
                if rm.get("outputScale") is not None:
                    look_at[akey] = float(rm["outputScale"])
                if rm.get("inputMaxValue") is not None:
                    look_at[in_key] = float(rm["inputMaxValue"])
        return {
            "spec_version": "1.0", "meta": meta, "humanoid": humanoid, "expressions": exprs,
            "first_person_meshes": fp_meshes, "springs": springs, "colliders": colliders,
            "collider_groups": col_groups, "extended_colliders": extended_colliders,
            "node_constraints": node_constraints, "mtoon": mtoons, "mtoon_by_index": mtoons_by_index,
            "look_at": look_at,
        }

    if "VRM" not in exts:
        raise ValueError("GLB file does not contain a VRMC_vrm (1.0) or VRM (0.x) extension.")

    vrm0 = exts["VRM"] or {}
    hum_list = (vrm0.get("humanoid") or {}).get("humanBones") or []
    humanoid = {}
    head_ni0 = None
    for h in hum_list:
        raw_b = h.get("bone")
        if not raw_b:
            continue
        v1_b = vrm0_to_vrm1_bone_name(str(raw_b)) or str(raw_b)
        humanoid[v1_b] = _node_name(h.get("node"))
        if v1_b == "head":
            head_ni0 = h.get("node")

    mesh_to_node = {}
    for ni, nd in enumerate(nodes):
        mi = nd.get("mesh")
        if isinstance(mi, int) and mi not in mesh_to_node:
            mesh_to_node[mi] = _node_name(ni)

    _VRM0_PRESET_MAP = {
        "a": "aa", "i": "ih", "u": "ou", "e": "ee", "o": "oh",
        "blink": "blink", "blink_l": "blinkLeft", "blink_r": "blinkRight",
        "joy": "happy", "angry": "angry", "sorrow": "sad", "fun": "relaxed",
        "lookup": "lookUp", "lookdown": "lookDown", "lookleft": "lookLeft", "lookright": "lookRight",
        "neutral": "neutral",
    }
    exprs0 = {}
    for grp in (vrm0.get("blendShapeMaster") or {}).get("blendShapeGroups") or ():
        if not isinstance(grp, dict):
            continue
        p_raw = str(grp.get("presetName") or "").strip().lower()
        ename = _VRM0_PRESET_MAP.get(p_raw) or str(grp.get("name") or "").strip()
        if not ename:
            continue
        binds = []
        for b in grp.get("binds") or ():
            if not isinstance(b, dict):
                continue
            mi = b.get("mesh")
            if not isinstance(mi, int) or not (0 <= mi < len(meshes)):
                continue
            m_obj = meshes[mi]
            mname = mesh_to_node.get(mi) or str(m_obj.get("name") or f"Mesh_{mi}")
            t_names = (m_obj.get("extras") or {}).get("targetNames")
            if not t_names:
                prims = m_obj.get("primitives") or ()
                if prims and isinstance(prims[0], dict):
                    t_names = (prims[0].get("extras") or {}).get("targetNames")
            t_names = t_names or []
            bi = int(b.get("index", 0))
            sk = str(t_names[bi]) if 0 <= bi < len(t_names) else f"Key_{bi}"
            # Per VRM 0.x spec & Blender VRM Add-on, blendShape bind weights are ALWAYS 0..100 percentages.
            raw_w = float(b.get("weight", 100.0))
            wt = raw_w / 100.0
            binds.append({"mesh": mname, "mesh_index": mi, "shape_key": sk, "weight": max(0.0, min(1.0, wt))})
        if binds or ename == "neutral":
            exprs0[ename] = {
                "is_custom": ename not in VRM1_EXPRESSION_PRESETS,
                "is_binary": bool(grp.get("isBinary", False)),
                "override_blink": "none", "override_look_at": "none", "override_mouth": "none",
                "binds": binds,
            }

    def _vec3_vrm0(v, default):
        if isinstance(v, dict):
            return [float(v.get("x", default[0])), float(v.get("y", default[1])), float(v.get("z", default[2]))]
        if isinstance(v, (list, tuple)) and len(v) >= 3:
            return [float(v[0]), float(v[1]), float(v[2])]
        return list(default)

    sec = vrm0.get("secondaryAnimation") or {}
    colliders0 = []
    col_groups0 = []
    for gi, cg in enumerate(sec.get("colliderGroups") or ()):
        if not isinstance(cg, dict):
            continue
        ni = cg.get("node")
        bname = _node_name(ni)
        c_idxs = []
        for col in cg.get("colliders") or ():
            if not isinstance(col, dict):
                continue
            c_idxs.append(len(colliders0))
            raw_off = _vec3_vrm0(col.get("offset"), (0.0, 0.0, 0.0))
            canon_off = vrm_coords.gltf_node_local_to_vrm1(raw_off, ni, world_mats, is_vrm0=True)
            colliders0.append({
                "bone": bname,
                "group": f"Group_{gi}",
                "shape": "sphere",
                "offset": canon_off,
                "tail": [0.0, 0.0, 0.0],
                "radius": float(col.get("radius", 0.05)),
            })
        col_groups0.append({"name": f"Group_{gi}", "colliders": c_idxs})

    springs0 = []
    for bi, bg in enumerate(sec.get("boneGroups") or ()):
        if not isinstance(bg, dict):
            continue
        stiff = float(bg.get("stiffiness", bg.get("stiffness", 1.0)))
        drag = float(bg.get("dragForce", 0.4))
        gpow = float(bg.get("gravityPower", 0.0))
        gdir_raw = _vec3_vrm0(bg.get("gravityDir"), (0.0, -1.0, 0.0))
        gdir = list(vrm_coords.vrm0_vec_to_vrm1(gdir_raw))
        hrad = float(bg.get("hitRadius", 0.02))
        c_idx = bg.get("center")
        c_bone = _node_name(c_idx) if isinstance(c_idx, int) and c_idx >= 0 else ""
        cgrps = [int(x) for x in (bg.get("colliderGroups") or ()) if isinstance(x, int)]
        bname_base = str(bg.get("comment") or f"Spring_{bi}")
        for r_idx in bg.get("bones") or ():
            rb = _node_name(r_idx)
            if not rb:
                continue
            springs0.append({
                "name": f"{bname_base}_{rb}",
                "center_bone": c_bone,
                "joints": [{
                    "bone": rb, "hit_radius": hrad, "stiffness": stiff,
                    "gravity_power": gpow, "gravity_dir": gdir, "drag_force": drag,
                }],
                "collider_groups": cgrps,
            })

    fp0 = vrm0.get("firstPerson") or {}
    fp_meshes0 = []
    for ann in fp0.get("meshAnnotations") or ():
        if isinstance(ann, dict):
            mi = ann.get("mesh")
            mname = mesh_to_node.get(mi) or (str(meshes[mi].get("name") or f"Mesh_{mi}") if isinstance(mi, int) and 0 <= mi < len(meshes) else "")
            if mname:
                fp_meshes0.append({
                    "mesh": mname, "mesh_index": mi,
                    "annotation": VRM0_TO_FIRST_PERSON.get(str(ann.get("firstPersonFlag") or "Auto"), "auto"),
                })

    look_at0 = {}
    if fp0.get("lookAtTypeName"):
        look_at0["type"] = VRM0_TO_LOOKAT.get(str(fp0["lookAtTypeName"]), "bone")
    fp_off0 = fp0.get("firstPersonBoneOffset")
    if fp_off0 is not None:
        raw_fp_off = _vec3_vrm0(fp_off0, (0.0, 0.06, 0.0))
        fp_bone_i = fp0.get("firstPersonBone")
        ni_fp = fp_bone_i if isinstance(fp_bone_i, int) and fp_bone_i >= 0 else head_ni0
        look_at0["offset"] = vrm_coords.gltf_node_local_to_vrm1(raw_fp_off, ni_fp, world_mats, is_vrm0=True)
    for jkey, akey, in_key in (
        ("lookAtHorizontalInner", "h_inner", "h_inner_in"),
        ("lookAtHorizontalOuter", "h_outer", "h_outer_in"),
        ("lookAtVerticalDown", "v_down", "v_down_in"),
        ("lookAtVerticalUp", "v_up", "v_up_in"),
    ):
        rm = fp0.get(jkey)
        if isinstance(rm, dict):
            if rm.get("yRange") is not None:
                look_at0[akey] = float(rm["yRange"])
            if rm.get("xRange") is not None:
                look_at0[in_key] = float(rm["xRange"])

    mtoons0 = {}
    mtoons0_by_index = []
    for mi, mp in enumerate(vrm0.get("materialProperties") or ()):
        if not isinstance(mp, dict):
            continue
        base_ti = None
        mat_doc = materials[mi] if mi < len(materials) else None
        if mat_doc is not None:
            base_ti = ((mat_doc.get("pbrMetallicRoughness") or {}).get("baseColorTexture") or {}).get("index")
        parsed_mt0 = _attach_tex_samplers(parse_vrm0_mtoon_material(mp, base_tex_idx=base_ti, mat_doc=mat_doc))
        mname = str(mp.get("name") or (mat_doc.get("name") if mat_doc else "") or f"Material_{mi}")
        mtoons0_by_index.append((mname, parsed_mt0))
        if parsed_mt0 is not None and mname not in mtoons0:
            mtoons0[mname] = parsed_mt0

    return {
        "spec_version": "0.0", "meta": dict(vrm0.get("meta") or {}), "humanoid": humanoid,
        "expressions": exprs0, "first_person_meshes": fp_meshes0, "springs": springs0,
        "colliders": colliders0, "collider_groups": col_groups0, "extended_colliders": [],
        "node_constraints": [], "mtoon": mtoons0, "mtoon_by_index": mtoons0_by_index, "look_at": look_at0,
    }


def _strip_blender_suffix(name):
    if "." in name:
        stem, suf = name.rsplit(".", 1)
        if suf.isdigit():
            return stem
    return name


def _match_mtoon_entry(mat_name, mtoon_map):
    if mat_name in mtoon_map:
        return mtoon_map[mat_name]
    return mtoon_map.get(_strip_blender_suffix(mat_name))


def _load_embedded_image(raw_bytes, mime, img_name, warnings):
    """Load embedded PNG/JPEG bytes into a packed Blender Image (memory-first, zero path leak)."""
    from . import owned_paths, private_roots

    # 1. Pure in-memory pack avoids filesystem writes entirely (works even inside confined scripts!).
    try:
        img = bpy.data.images.new(name=img_name or "VRM_Tex", width=1, height=1, alpha=True)
        img.pack(data=raw_bytes, data_len=len(raw_bytes))
        img.reload()
        img.filepath = ""
        img.filepath_raw = ""
        if img.size[0] > 0 and img.size[1] > 0:
            return img
        bpy.data.images.remove(img, do_unlink=True)
    except Exception:
        pass

    # 2. Fallback via registered private temp dir (e.g. if reload from packed data is unsupported).
    ext = ".jpg" if "jpeg" in str(mime).lower() else ".png"
    try:
        with private_roots.TemporaryDirectory("angelo-vrm-img-") as tmp:
            tp = os.path.join(tmp, f"vrm_img{ext}")
            with owned_paths.angelo_writes(tmp):
                with open(tp, "wb") as fh:
                    fh.write(raw_bytes)
            img = bpy.data.images.load(tp, check_existing=False)
            img.name = img_name or "VRM_Tex"
            img.pack()
            img.filepath = ""
            img.filepath_raw = ""
            return img
    except Exception as exc:
        warnings.append(f"Failed to load embedded VRM image '{img_name}': {exc}")
        return None


def _hydrate_armature_metadata(arm, cfg, meta, doc, bin_chunk, _load_tex, _load_img, warnings):
    """Hydrate complete VRM 1.0 or VRM 0.x metadata, license, permissions, and thumbnail onto ``cfg``."""
    raw_meta = meta.get("meta") or {}
    ver = meta["spec_version"]
    cfg.spec_version = ver
    cfg.version = str(raw_meta.get("version") or "1.0")
    arm.data["angelo_vrm_configured"] = True

    if ver == "1.0":
        cfg.model_name = str(raw_meta.get("name") or "")
        authors_raw = [str(a).strip() for a in (raw_meta.get("authors") or ()) if str(a).strip()]
        cfg.authors = ", ".join(authors_raw)
        if authors_raw:
            arm.data["angelo_vrm_raw_authors"] = json.dumps(authors_raw, ensure_ascii=False)
        cfg.copyright_info = str(raw_meta.get("copyrightInformation") or "")
        cfg.contact_info = str(raw_meta.get("contactInformation") or "")
        refs = [str(r).strip() for r in (raw_meta.get("references") or ()) if str(r).strip()]
        cfg.references = ", ".join(refs)
        cfg.third_party_licenses = str(raw_meta.get("thirdPartyLicenses") or "")
        cfg.license_url = str(raw_meta.get("licenseUrl") or cfg.license_url)
        cfg.other_license_url = str(raw_meta.get("otherLicenseUrl") or "")
        if raw_meta.get("avatarPermission") in VRM1_AVATAR_PERMISSIONS:
            cfg.avatar_permission = raw_meta["avatarPermission"]
        cfg.allow_violent = bool(raw_meta.get("allowExcessivelyViolentUsage", False))
        cfg.allow_sexual = bool(raw_meta.get("allowExcessivelySexualUsage", False))
        if raw_meta.get("commercialUsage") in VRM1_COMMERCIAL_USAGE:
            cfg.commercial_usage = raw_meta["commercialUsage"]
        cfg.allow_political_religious = bool(raw_meta.get("allowPoliticalOrReligiousUsage", False))
        cfg.allow_antisocial_hate = bool(raw_meta.get("allowAntisocialOrHateUsage", False))
        if raw_meta.get("creditNotation") in VRM1_CREDIT_NOTATION:
            cfg.credit_notation = raw_meta["creditNotation"]
        cfg.allow_redistribution = bool(raw_meta.get("allowRedistribution", False))
        if raw_meta.get("modification") in VRM1_MODIFICATION:
            cfg.modification = raw_meta["modification"]
        thumb_img_i = raw_meta.get("thumbnailImage")
        if isinstance(thumb_img_i, int) and thumb_img_i >= 0:
            thumb_img = _load_img(thumb_img_i)
            if thumb_img is not None:
                cfg.thumbnail = thumb_img
    else:
        cfg.model_name = str(raw_meta.get("title") or "")
        author_s = str(raw_meta.get("author") or "").strip()
        cfg.authors = author_s
        if author_s:
            arm.data["angelo_vrm_raw_authors"] = json.dumps([author_s], ensure_ascii=False)
        cfg.contact_info = str(raw_meta.get("contactInformation") or "")
        cfg.references = str(raw_meta.get("reference") or "")
        cfg.other_permission_url = str(raw_meta.get("otherPermissionUrl") or "")
        cfg.other_license_url = str(raw_meta.get("otherLicenseUrl") or "")
        perm_v0 = str(raw_meta.get("allowedUserName") or "")
        if perm_v0 in VRM0_TO_VRM1_AVATAR_PERMISSION:
            cfg.avatar_permission = VRM0_TO_VRM1_AVATAR_PERMISSION[perm_v0]
        cfg.allow_violent = str(raw_meta.get("violentUssageName") or "Disallow") == "Allow"
        cfg.allow_sexual = str(raw_meta.get("sexualUssageName") or "Disallow") == "Allow"
        comm_v0 = str(raw_meta.get("commercialUssageName") or "Disallow")
        if comm_v0 in VRM0_TO_VRM1_COMMERCIAL:
            cfg.commercial_usage = VRM0_TO_VRM1_COMMERCIAL[comm_v0]
        lic_v0 = str(raw_meta.get("licenseName") or "")
        if lic_v0 in VRM0_LICENSE_NAMES:
            cfg.vrm0_license_name = lic_v0
        thumb_tex_i = raw_meta.get("texture")
        if isinstance(thumb_tex_i, int) and thumb_tex_i >= 0:
            thumb_img = _load_tex(thumb_tex_i)
            if thumb_img is not None:
                cfg.thumbnail = thumb_img


def import_vrm_file(filepath, context=None, *, build_mtoon_shaders=True):
    """Transactionally import a ``.vrm`` avatar into Blender and hydrate ``Armature.angelo_vrm`` + MToon."""
    if bpy is None:
        raise RuntimeError("import_vrm_file requires Blender runtime.")
    from . import v300_path_guard, vrm_export, vrm_materials

    ctx = context or bpy.context
    safe_p = v300_path_guard.require_read_path(filepath)
    if not safe_p.is_file():
        raise FileNotFoundError(f"VRM file not found: {safe_p.name}")
    raw = safe_p.read_bytes()
    doc, bin_chunk = vrm_glb.parse_glb(raw)
    meta = parse_vrm_metadata(raw)

    vrm_export._ensure_gltf_addon()
    layer = ctx.view_layer
    prev_active = getattr(layer.objects, "active", None)
    if prev_active is not None and getattr(prev_active, "mode", "OBJECT") != "OBJECT":
        try:
            bpy.ops.object.mode_set(mode="OBJECT")
        except Exception:
            pass

    before_objs = set(bpy.data.objects)
    before_mats = set(bpy.data.materials)
    before_imgs = set(bpy.data.images)
    before_arms = set(bpy.data.armatures)
    before_meshes = set(bpy.data.meshes)

    res = bpy.ops.import_scene.gltf(filepath=str(safe_p), **gltf_morph.import_options(safe_p))
    created = [o for o in bpy.data.objects if o not in before_objs]
    if "FINISHED" not in res or not created:
        # Roll back partial datablocks on failed import.
        for coll, prev in (
            (bpy.data.objects, before_objs),
            (bpy.data.meshes, before_meshes),
            (bpy.data.armatures, before_arms),
            (bpy.data.materials, before_mats),
            (bpy.data.images, before_imgs),
        ):
            for db in [x for x in coll if x not in prev]:
                try:
                    coll.remove(db, do_unlink=True)
                except Exception:
                    pass
        raise RuntimeError(f"glTF importer failed to load VRM '{safe_p.name}'.")

    warnings = []
    # Map glTF mesh/node names strictly to newly created objects (prevents multi-avatar .001 collisions).
    created_meshes = [o for o in created if o.type == "MESH"]
    mesh_name_map = {}
    for o in created_meshes:
        mesh_name_map[o.name] = o.name
        base = _strip_blender_suffix(o.name)
        mesh_name_map.setdefault(base, o.name)
        if o.data is not None:
            mesh_name_map.setdefault(o.data.name, o.name)
            mesh_name_map.setdefault(_strip_blender_suffix(o.data.name), o.name)

    tex_cache = {}
    img_cache = {}

    def _load_glb_image_by_idx(img_idx):
        if img_idx in img_cache:
            return img_cache[img_idx]
        extracted = vrm_glb.extract_glb_image_bytes(doc, bin_chunk, img_idx)
        if extracted is None:
            img_cache[img_idx] = None
            return None
        img_bytes, mime, img_name = extracted
        loaded = _load_embedded_image(img_bytes, mime, img_name or f"VRM_Img_{img_idx}", warnings)
        img_cache[img_idx] = loaded
        return loaded

    def _load_glb_texture(tex_idx):
        if tex_idx in tex_cache:
            return tex_cache[tex_idx]
        textures = doc.get("textures") or ()
        if not (isinstance(tex_idx, int) and 0 <= tex_idx < len(textures)):
            tex_cache[tex_idx] = None
            return None
        img_idx = textures[tex_idx].get("source")
        loaded = _load_glb_image_by_idx(img_idx) if isinstance(img_idx, int) else None
        tex_cache[tex_idx] = loaded
        return loaded

    arm = next((o for o in created if o.type == "ARMATURE"), None)
    if arm is not None and hasattr(arm.data, "angelo_vrm"):
        cfg = arm.data.angelo_vrm
        _hydrate_armature_metadata(arm, cfg, meta, doc, bin_chunk, _load_glb_texture, _load_glb_image_by_idx, warnings)

        look_at_meta = meta.get("look_at") or {}
        if look_at_meta.get("type") in ("bone", "expression"):
            cfg.look_at_type = look_at_meta["type"]
        if look_at_meta.get("offset") is not None:
            cfg.first_person_offset = tuple(float(c) for c in look_at_meta["offset"][:3])
        for mkey, attr in (
            ("h_inner", "look_at_h_inner"), ("h_outer", "look_at_h_outer"),
            ("v_down", "look_at_v_down"), ("v_up", "look_at_v_up"),
            ("h_inner_in", "look_at_h_inner_in"), ("h_outer_in", "look_at_h_outer_in"),
            ("v_down_in", "look_at_v_down_in"), ("v_up_in", "look_at_v_up_in"),
        ):
            if mkey in look_at_meta:
                setattr(cfg, attr, float(look_at_meta[mkey]))

        # First-person mesh annotations (mapped strictly to this avatar's imported mesh names).
        cfg.first_person_meshes.clear()
        for fp_item in meta.get("first_person_meshes") or ():
            mapped_m = mesh_name_map.get(fp_item["mesh"], fp_item["mesh"])
            fi = cfg.first_person_meshes.add()
            fi.mesh_name = mapped_m
            fi.annotation = fp_item.get("annotation", "auto")

        # Humanoid bones (check exact match + .001-stripped bone name).
        bone_names = set(arm.data.bones.keys())
        for bkey, bname in meta["humanoid"].items():
            if hasattr(cfg.humanoid, bkey) and bname in bone_names:
                setattr(cfg.humanoid, bkey, bname)

        # Expressions with overrides + material/texture extras preserved for round-trip.
        cfg.expressions.clear()
        expr_extras = {}
        for ename, edef in meta["expressions"].items():
            item = cfg.expressions.add()
            item.name = ename
            item.is_custom = bool(edef.get("is_custom", ename not in VRM1_EXPRESSION_PRESETS))
            item.is_binary = bool(edef.get("is_binary", False))
            item.override_blink = edef.get("override_blink", "none")
            item.override_look_at = edef.get("override_look_at", "none")
            item.override_mouth = edef.get("override_mouth", "none")
            for b in edef.get("binds") or ():
                bnd = item.binds.add()
                bnd.mesh_name = mesh_name_map.get(b["mesh"], b["mesh"])
                bnd.shape_key = b["shape_key"]
                bnd.weight = float(b["weight"])
            if edef.get("material_color_binds") or edef.get("texture_transform_binds"):
                expr_extras[ename] = {
                    k: edef[k] for k in ("material_color_binds", "texture_transform_binds") if edef.get(k)
                }
        if expr_extras:
            arm.data["angelo_vrm_expr_extras"] = json.dumps(expr_extras, ensure_ascii=False)

        # Colliders with FULL multi-group membership preserved.
        col_group_names = [str(g.get("name") or f"Group_{i}") for i, g in enumerate(meta.get("collider_groups") or ())]
        col_idx_to_groups = {}
        for gi, g in enumerate(meta.get("collider_groups") or ()):
            gname = col_group_names[gi]
            for ci in g.get("colliders") or ():
                if isinstance(ci, int):
                    col_idx_to_groups.setdefault(ci, [])
                    if gname not in col_idx_to_groups[ci]:
                        col_idx_to_groups[ci].append(gname)

        cfg.springs.clear()
        for sp in meta["springs"]:
            if not sp.get("joints"):
                continue
            s_item = cfg.springs.add()
            s_item.name = sp["name"]
            s_item.root_bone = sp["joints"][0]["bone"]
            s_item.center_bone = sp.get("center_bone") or ""
            s_item.stiffness = sp["joints"][0]["stiffness"]
            s_item.drag_force = sp["joints"][0]["drag_force"]
            s_item.gravity_power = sp["joints"][0]["gravity_power"]
            if sp["joints"][0].get("gravity_dir"):
                s_item.gravity_dir = tuple(sp["joints"][0]["gravity_dir"][:3])
            s_item.hit_radius = sp["joints"][0]["hit_radius"]
            c_names = [
                col_group_names[ci] if (isinstance(ci, int) and 0 <= ci < len(col_group_names)) else str(ci)
                for ci in (sp.get("collider_groups") or ())
            ]
            s_item.collider_groups = ", ".join(c_names)
            # ALWAYS preserve explicit joint lists on VRM 1.0 imports (including uniform chains & exact endpoints).
            real_joints = [j for j in sp["joints"] if j.get("bone") in bone_names]
            if meta["spec_version"] == "1.0" and len(real_joints) >= 1 and hasattr(s_item, "joints"):
                s_item.joints.clear()
                for j in real_joints:
                    ji = s_item.joints.add()
                    ji.bone = j["bone"]
                    ji.stiffness = float(j["stiffness"])
                    ji.drag_force = float(j["drag_force"])
                    ji.gravity_power = float(j["gravity_power"])
                    if j.get("gravity_dir"):
                        ji.gravity_dir = tuple(j["gravity_dir"][:3])
                    ji.hit_radius = float(j["hit_radius"])

        cfg.colliders.clear()
        for idx, c in enumerate(meta["colliders"]):
            c_item = cfg.colliders.add()
            groups_for_c = col_idx_to_groups.get(idx) or ([str(c.get("group"))] if c.get("group") else [f"Group_{idx}"])
            c_item.group = ", ".join(groups_for_c)
            c_item.shape = c["shape"]
            c_item.bone = c["bone"]
            c_item.radius = c["radius"]
            c_item.offset = tuple(c["offset"][:3])
            c_item.tail = tuple(c["tail"][:3])

        if meta.get("node_constraints"):
            arm.data["angelo_vrm_imported_constraints"] = json.dumps(meta["node_constraints"], ensure_ascii=False)
        if meta.get("extended_colliders"):
            arm.data["angelo_vrm_ext_colliders"] = json.dumps(meta["extended_colliders"], ensure_ascii=False)

    # Hydrate MToon material parameters, auxiliary embedded textures, and live viewport shaders.
    mtoon_map = meta.get("mtoon") or {}
    mtoon_by_idx = meta.get("mtoon_by_index") or []
    hydrated_materials = 0
    if mtoon_map or mtoon_by_idx:
        # Match newly created materials in index/order cleanly (handles duplicate material names & .001 suffixes).
        created_mats = [m for m in bpy.data.materials if m not in before_mats]
        used_idx_entries = set()
        seen_mats = set()
        for obj in created_meshes:
            for slot in obj.material_slots:
                mat = slot.material
                if mat is None or mat.name in seen_mats:
                    continue
                seen_mats.add(mat.name)
                m_cfg = None
                base_n = _strip_blender_suffix(mat.name)
                for idx_i, (orig_name, cfg_i) in enumerate(mtoon_by_idx):
                    if idx_i in used_idx_entries or cfg_i is None:
                        continue
                    if orig_name == mat.name or orig_name == base_n:
                        m_cfg = cfg_i
                        used_idx_entries.add(idx_i)
                        break
                if m_cfg is None:
                    m_cfg = _match_mtoon_entry(mat.name, mtoon_map)
                if m_cfg is not None:
                    if vrm_materials.hydrate_material_mtoon(
                        mat, m_cfg, image_resolver=_load_glb_texture, build_viewport_shader=build_mtoon_shaders,
                    ):
                        hydrated_materials += 1

    return {
        "ok": True,
        "armature": arm.name if arm else "",
        "objects": [o.name for o in created],
        "mtoon_hydrated": hydrated_materials,
        "warnings": warnings,
        "vrm": meta,
    }


def _armature_driven_meshes(arm):
    """Return ONLY meshes parented to or deformed by ``arm`` (never mutate unrelated scene meshes)."""
    if bpy is None or arm is None:
        return []
    out = []
    for obj in bpy.data.objects:
        if obj.type != "MESH" or obj.data is None or obj.data.shape_keys is None:
            continue
        if obj.parent == arm or any(m.type == "ARMATURE" and getattr(m, "object", None) == arm for m in obj.modifiers):
            out.append(obj)
    return out


class VTuberSandbox:
    """Real-time Blender 3D Viewport VTuber preview using the unified parent-aware SpringBone driver."""

    def __init__(self, armature_name, *, receiver=None, webcam=None, fps=60.0):
        self.armature_name = str(armature_name)
        self.receiver = receiver
        self.webcam = webcam
        self.dt = 1.0 / float(max(15.0, min(120.0, fps)))
        self.running = False
        self.driver = None
        self.world = SpringBoneWorld()
        self._last_t = time.monotonic()
        self._saved_shapes = {}  # (obj_name, key_name) -> original float value
        self._saved_poses = {}   # bone_name -> (rotation_mode, quat_tuple, euler_tuple, loc_tuple)
        self._init_world()

    def _init_world(self):
        if bpy is None:
            return
        arm = bpy.data.objects.get(self.armature_name)
        if arm is None or arm.type != "ARMATURE":
            return
        # Always snapshot initial shape-key values & full pose transforms (incl. VMC hips location).
        for obj in _armature_driven_meshes(arm):
            for kb in obj.data.shape_keys.key_blocks:
                self._saved_shapes[(obj.name, kb.name)] = float(kb.value)
        if arm.pose is not None:
            for pb in arm.pose.bones:
                self._saved_poses[pb.name] = (
                    pb.rotation_mode,
                    tuple(pb.rotation_quaternion),
                    tuple(pb.rotation_euler),
                    tuple(pb.location),
                )
        from . import vrm_spring_bake
        self.driver = vrm_spring_bake.ArmatureSpringDriver(arm)
        self.world = self.driver.world

    def restore(self):
        """Restore initial shape-key values and full pose-bone transforms captured before preview started."""
        if bpy is None:
            return
        for (obj_name, kb_name), val in self._saved_shapes.items():
            obj = bpy.data.objects.get(obj_name)
            if obj is not None and obj.type == "MESH" and obj.data and obj.data.shape_keys:
                kb = obj.data.shape_keys.key_blocks.get(kb_name)
                if kb is not None:
                    kb.value = val
        arm = bpy.data.objects.get(self.armature_name)
        if arm is not None and arm.type == "ARMATURE" and arm.pose is not None:
            for bname, (rmode, rq, re, rloc) in self._saved_poses.items():
                pb = arm.pose.bones.get(bname)
                if pb is not None:
                    pb.rotation_mode = rmode
                    pb.rotation_quaternion = Quaternion(rq)
                    pb.rotation_euler = Euler(re)
                    pb.location = Vector(rloc)

    def step(self):
        if bpy is None or not self.running:
            return None
        arm = bpy.data.objects.get(self.armature_name)
        if arm is None or arm.type != "ARMATURE":
            stop_vtuber_sandbox()
            return None
        now = time.monotonic()
        dt = max(1e-3, min(0.05, now - self._last_t))
        self._last_t = now

        shapes, pose = {}, {}
        if self.receiver is not None:
            _, shapes = self.receiver.latest()
            _, pose = self.receiver.latest_pose()
        elif self.webcam is not None:
            _, shapes, pose = self.webcam.latest()

        # Apply expressions ONLY to meshes driven by this armature, skipping unchanged values.
        if shapes:
            vrm_exprs = lipsync.arkit_to_vrm_visemes(shapes)
            for obj in _armature_driven_meshes(arm):
                kbs = obj.data.shape_keys.key_blocks
                for mapping in (shapes, vrm_exprs):
                    for k, v in mapping.items():
                        kb = kbs.get(k)
                        if kb is not None and math.isfinite(v) and abs(kb.value - v) > 1e-4:
                            kb.value = float(v)

        cfg = getattr(arm.data, "angelo_vrm", None)
        if pose and cfg is not None and arm.pose is not None:
            from . import mocap_retarget
            head_bn = getattr(cfg.humanoid, "head", "")
            pb = arm.pose.bones.get(head_bn) if head_bn else None
            if pb is not None and any(k in pose for k in ("headPitch", "headRoll", "headYaw")):
                hp, hr, hy = float(pose.get("headPitch", 0.0)), float(pose.get("headRoll", 0.0)), float(pose.get("headYaw", 0.0))
                if math.isfinite(hp) and math.isfinite(hr) and math.isfinite(hy):
                    pb.rotation_mode = "QUATERNION"
                    q = Quaternion(mocap_retarget.head_pose_to_bone_quat_wxyz(hp, hy, hr))
                    pb.rotation_quaternion = pb.rotation_quaternion.slerp(q, 0.35)
            if pose.get("vmc_bones"):
                self._neutral_hips = mocap_retarget.apply_humanoid_bones(
                    arm, cfg, pose, neutral_hips=getattr(self, "_neutral_hips", None),
                )

        # Advance SpringBones using the exact shared parent-before-child bone-local kernel.
        if self.driver is not None and self.driver.ordered_bones and arm.pose is not None:
            local_quats = self.driver.step(dt)
            for bn, q_local in local_quats.items():
                pb = arm.pose.bones.get(bn)
                if pb is not None:
                    pb.rotation_mode = "QUATERNION"
                    pb.rotation_quaternion = q_local
        return self.dt if self.running else None


_ACTIVE_SANDBOX = None
_ACTIVE_SOURCE = "none"


def _on_load_pre(_dummy=None):
    """Stop active webcam/UDP sandbox cleanly before a new .blend loads (prevents capture leaks)."""
    stop_vtuber_sandbox()


if bpy is not None and hasattr(getattr(bpy, "app", None), "handlers"):
    _persistent = getattr(bpy.app.handlers, "persistent", None)
    if callable(_persistent):
        _on_load_pre = _persistent(_on_load_pre)


def _ensure_load_handler():
    if bpy is None:
        return
    handlers = getattr(getattr(bpy, "app", None), "handlers", None)
    load_pre = getattr(handlers, "load_pre", None)
    if load_pre is not None and _on_load_pre not in load_pre:
        load_pre.append(_on_load_pre)


def unregister_handlers():
    """Stop active sandbox, remove its timer, and detach persistent load_pre handler cleanly."""
    stop_vtuber_sandbox()
    if bpy is None:
        return
    handlers = getattr(getattr(bpy, "app", None), "handlers", None)
    load_pre = getattr(handlers, "load_pre", None)
    if load_pre is not None and _on_load_pre in load_pre:
        try:
            load_pre.remove(_on_load_pre)
        except ValueError:
            pass


@grant_guard.entry
def start_vtuber_sandbox(armature_name, receiver=None, webcam=None, fps=60.0, source="none"):
    global _ACTIVE_SANDBOX, _ACTIVE_SOURCE
    stop_vtuber_sandbox()
    _ensure_load_handler()
    sb = VTuberSandbox(armature_name, receiver=receiver, webcam=webcam, fps=fps)
    sb.running = True
    _ACTIVE_SANDBOX = sb
    _ACTIVE_SOURCE = str(source or "none")
    if bpy is not None:
        bpy.app.timers.register(sb.step, first_interval=sb.dt)
    return sb


def stop_vtuber_sandbox():
    global _ACTIVE_SANDBOX, _ACTIVE_SOURCE
    sb, _ACTIVE_SANDBOX, _ACTIVE_SOURCE = _ACTIVE_SANDBOX, None, "none"
    if sb is not None:
        sb.running = False
        if bpy is not None:
            try:
                if bpy.app.timers.is_registered(sb.step):
                    bpy.app.timers.unregister(sb.step)
            except Exception:
                pass
        if sb.webcam is not None:
            try:
                sb.webcam.stop()
            except Exception:
                pass
        if sb.receiver is not None:
            try:
                sb.receiver.stop()
            except Exception:
                pass
        try:
            sb.restore()
        except Exception:
            pass


def sandbox_active():
    return _ACTIVE_SANDBOX is not None and _ACTIVE_SANDBOX.running


def sandbox_status():
    """Return read-only live status dict for VRM panel & coding-agent readiness inspection."""
    sb = _ACTIVE_SANDBOX
    if sb is None or not sb.running:
        return {"active": False, "source": "none", "armature": "", "endpoint": "", "packets": 0, "last_error": ""}
    endpoint, packets, last_error = "", 0, ""
    if sb.receiver is not None:
        st = sb.receiver.status()
        endpoint = f"{st.get('host', '127.0.0.1')}:{st.get('port', 0)}"
        packets = int(st.get("packets", 0))
        last_error = str(st.get("last_error") or "")
    elif sb.webcam is not None:
        fr, _, _ = sb.webcam.latest()
        endpoint = str(getattr(sb.webcam, "active_backend", "") or "webcam")
        packets = int(fr)
        last_error = str(getattr(sb.webcam, "last_error", "") or "")
    return {
        "active": True,
        "source": _ACTIVE_SOURCE,
        "armature": sb.armature_name,
        "endpoint": endpoint,
        "packets": packets,
        "last_error": last_error,
    }


from .vrm_sandbox_ops import (  # noqa: E402, F401
    ANGELO_OT_face_audio_lipsync,
    ANGELO_OT_import_vrm,
    ANGELO_OT_import_vrma,
    ANGELO_OT_vrm_sandbox_toggle,
    LAN_STREAM_SOURCES as _LAN_STREAM_SOURCES,
    MOCAP_SOURCE_ITEMS as _MOCAP_SOURCE_ITEMS,
    SANDBOX_CLASSES,
    STREAM_PORTS as _STREAM_PORTS,
    WEBCAM_SOURCES as _WEBCAM_SOURCES,
)
