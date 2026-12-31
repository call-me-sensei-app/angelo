# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Post-export binary GLB + VRM 1.0 / VRM 0.x / VRMA schema & integrity verifier (NO_NUMPY_OK, no Blender)."""

import json
import os

from .vrm_glb import UNSUPPORTED_MESH_EXTS, parse_glb
from .vrm_spec import (
    EXPRESSION_OVERRIDE_TYPES,
    HUMANOID_MANDATORY_PARENT,
    HUMANOID_PARENT,
    NODE_CONSTRAINT_AIM_AXES,
    NODE_CONSTRAINT_ROLL_AXES,
    VRM0_ALLOWED_USER,
    VRM0_EXPRESSION_PRESETS,
    VRM1_AVATAR_PERMISSIONS,
    VRM1_COMMERCIAL_USAGE,
    VRM1_CREDIT_NOTATION,
    VRM1_MODIFICATION,
    required_ancestors,
    required_humanoid_bones,
    vrm0_bone_name,
    vrm0_to_vrm1_bone_name,
)
from .vrm_vrma import verify_vrma_doc


def _issue(code, severity, message):
    return {"code": code, "severity": severity, "subject": "", "message": message}


def _iter_json_strings(obj):
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for k, v in obj.items():
            if isinstance(k, str):
                yield k
            yield from _iter_json_strings(v)
    elif isinstance(obj, list):
        for item in obj:
            yield from _iter_json_strings(item)


def _check_common_glb(doc, bin_data, raw_bytes, forbidden_paths=()):
    issues = []
    if len(raw_bytes) % 4 != 0:
        issues.append(_issue("vrm_glb_alignment", "error", "GLB byte length is not 4-byte aligned."))
    bad_exts = UNSUPPORTED_MESH_EXTS & (set(doc.get("extensionsRequired") or ()) | set(doc.get("extensionsUsed") or ()))
    if bad_exts:
        issues.append(_issue("vrm_unsupported_ext", "error", f"Unsupported extensions: {', '.join(sorted(bad_exts))}."))
    for field in ("buffers", "images"):
        for idx, rec in enumerate(doc.get(field) or ()):
            if rec.get("uri"):
                issues.append(_issue("vrm_external_uri", "error", f"{field}[{idx}] carries an external URI."))
    bin_len = len(bin_data)
    for idx, bv in enumerate(doc.get("bufferViews") or ()):
        off = int(bv.get("byteOffset", 0))
        length = int(bv.get("byteLength", -1))
        if off < 0 or length < 0 or off + length > bin_len:
            issues.append(_issue("vrm_bufferview_oob", "error", f"bufferViews[{idx}] exceeds BIN chunk."))
    accessors = doc.get("accessors") or []
    nodes = doc.get("nodes") or []
    for s_i, skin in enumerate(doc.get("skins") or ()):
        joints = skin.get("joints") or []
        for j in joints:
            if not (isinstance(j, int) and 0 <= j < len(nodes)):
                issues.append(_issue("vrm_skin_joint_oob", "error", f"skins[{s_i}] joint index {j} out of range."))
        ibm = skin.get("inverseBindMatrices")
        if ibm is not None:
            if not (isinstance(ibm, int) and 0 <= ibm < len(accessors)):
                issues.append(_issue("vrm_ibm_oob", "error", f"skins[{s_i}] inverseBindMatrices accessor out of range."))
            elif accessors[ibm].get("count") != len(joints):
                issues.append(_issue("vrm_ibm_count", "error", f"skins[{s_i}] IBM count does not match joint count."))

    # Check decoded JSON strings and raw JSON bytes for local POSIX/Windows filesystem path leaks.
    needles = []
    for raw_n in forbidden_paths:
        if raw_n and len(raw_n) > 3:
            norm = raw_n.replace("\\", "/")
            for cand in (raw_n, norm, norm.replace("/", "\\")):
                if cand and cand not in needles:
                    needles.append(cand)
    if needles:
        leaked = False
        for text in _iter_json_strings(doc):
            low_t = text.replace("\\", "/")
            if any(n in text or n.replace("\\", "/") in low_t for n in needles):
                leaked = True
                break
        if not leaked:
            raw_json = json.dumps(doc, ensure_ascii=False).encode("utf-8", errors="ignore")
            for cand in needles:
                b = cand.encode("utf-8", errors="ignore")
                if b and (b in raw_bytes or b in raw_json):
                    leaked = True
                    break
        if leaked:
            issues.append(_issue("vrm_local_path_leak", "error", "Written VRM contains a local filesystem path."))
    return issues


def _node_parent_map(nodes):
    parent = {}
    for idx, nd in enumerate(nodes):
        for child in nd.get("children") or ():
            parent[child] = idx
    return parent


def _is_ancestor_node(anc_idx, desc_idx, parent_map):
    cur, seen = parent_map.get(desc_idx), set()
    while cur is not None and cur not in seen:
        if cur == anc_idx:
            return True
        seen.add(cur)
        cur = parent_map.get(cur)
    return False


def verify_vrm_file(path, expected_version=None, *, forbidden_paths=()):
    """Read back a written ``.vrm`` file from ``path`` and verify its GLB + VRM 1.0/0.x integrity."""
    with open(path, "rb") as fh:
        raw = fh.read()
    try:
        doc, bin_data = parse_glb(raw)
    except Exception as exc:
        return {"verified": False, "verdict": "errors", "spec_version": expected_version or "unknown",
                "bytes": len(raw), "issues": [_issue("vrm_glb_parse", "error", str(exc))], "stats": {}}

    issues = _check_common_glb(doc, bin_data, raw, forbidden_paths=forbidden_paths)
    exts = doc.get("extensions") or {}
    used = set(doc.get("extensionsUsed") or ())
    nodes, meshes = doc.get("nodes") or [], doc.get("meshes") or []
    images, textures, materials = doc.get("images") or [], doc.get("textures") or [], doc.get("materials") or []
    parent_map = _node_parent_map(nodes)

    if "VRMC_vrm" in exts:
        detected = "1.0"
        if "VRMC_vrm" not in used:
            issues.append(_issue("vrm_ext_not_declared", "error", "VRMC_vrm missing from extensionsUsed."))
        _verify_vrm1(exts, used, nodes, meshes, images, textures, materials, parent_map, issues)
    elif "VRM" in exts:
        detected = "0.0"
        if "VRM" not in used:
            issues.append(_issue("vrm_ext_not_declared", "error", "VRM missing from extensionsUsed."))
        _verify_vrm0(exts["VRM"], nodes, meshes, textures, materials, parent_map, issues)
    else:
        detected = "none"
        issues.append(_issue("vrm_missing_extension", "error", "File contains neither VRMC_vrm (1.0) nor VRM (0.x)."))

    if expected_version and detected != expected_version:
        issues.append(_issue("vrm_version_mismatch", "error", f"Expected VRM {expected_version}, found {detected}."))

    # Verify morph target delta bounds are present, finite, and physically plausible (< 2.0 m displacement).
    accessors = doc.get("accessors") or []
    for mi, mesh in enumerate(meshes):
        for pi, prim in enumerate(mesh.get("primitives") or ()):
            for ti, target in enumerate(prim.get("targets") or ()):
                if "POSITION" not in target:
                    continue
                pos_idx = target.get("POSITION")
                if isinstance(pos_idx, bool) or not isinstance(pos_idx, int) or not (0 <= pos_idx < len(accessors)):
                    issues.append(_issue("vrm_morph_bad_accessor", "error", f"Mesh {mi} prim {pi} morph {ti} POSITION accessor {pos_idx!r} invalid."))
                    continue
                acc = accessors[pos_idx]
                for bound_k in ("min", "max"):
                    bvals = acc.get(bound_k)
                    if not isinstance(bvals, list) or not bvals:
                        issues.append(_issue("vrm_morph_missing_bounds", "warn", f"Mesh {mi} prim {pi} morph {ti} missing {bound_k} bounds."))
                        continue
                    if any(isinstance(v, bool) or not isinstance(v, (int, float)) or v != v or abs(float(v)) == float("inf") for v in bvals):
                        issues.append(_issue("vrm_morph_nonfinite", "error", f"Mesh {mi} prim {pi} morph {ti} has non-finite {bound_k}."))
                    elif max(abs(float(v)) for v in bvals) > 2.0:
                        issues.append(_issue("vrm_morph_unphysical_delta", "warn", f"Mesh {mi} prim {pi} morph {ti} delta exceeds 2.0 m ({bvals})."))

    errors = sum(1 for i in issues if i["severity"] == "error")
    warns = sum(1 for i in issues if i["severity"] == "warn")
    return {
        "verified": errors == 0,
        "verdict": "errors" if errors else ("warnings" if warns else "clean"),
        "spec_version": detected,
        "bytes": len(raw),
        "issues": issues,
        "stats": _collect_stats(doc, detected),
    }


def _verify_vrm1(exts, used, nodes, meshes, images, textures, materials, parent_map, issues):
    vrm = exts["VRMC_vrm"]
    if vrm.get("specVersion") != "1.0":
        issues.append(_issue("vrm1_spec_version", "error", f"VRMC_vrm.specVersion is {vrm.get('specVersion')!r}."))
    meta = vrm.get("meta") or {}
    if not str(meta.get("name") or "").strip():
        issues.append(_issue("vrm1_meta_name", "error", "VRMC_vrm.meta.name is required."))
    if not isinstance(meta.get("authors"), list) or not meta["authors"]:
        issues.append(_issue("vrm1_meta_authors", "error", "VRMC_vrm.meta.authors must be a non-empty list."))
    if not str(meta.get("licenseUrl") or "").strip():
        issues.append(_issue("vrm1_meta_license", "error", "VRMC_vrm.meta.licenseUrl is required."))
    for field, allowed in (("avatarPermission", VRM1_AVATAR_PERMISSIONS), ("commercialUsage", VRM1_COMMERCIAL_USAGE),
                           ("creditNotation", VRM1_CREDIT_NOTATION), ("modification", VRM1_MODIFICATION)):
        if field in meta and meta[field] not in allowed:
            issues.append(_issue("vrm1_meta_enum", "error", f"Invalid VRMC_vrm.meta.{field}: {meta[field]!r}."))
    if "thumbnailImage" in meta:
        ti = meta["thumbnailImage"]
        if not (isinstance(ti, int) and 0 <= ti < len(images)):
            issues.append(_issue("vrm1_thumb_oob", "error", f"thumbnailImage index {ti} out of range."))

    hb = (vrm.get("humanoid") or {}).get("humanBones") or {}
    for req in required_humanoid_bones("1.0"):
        if req not in hb:
            issues.append(_issue("vrm1_missing_bone", "error", f"Missing required humanoid bone '{req}'."))
    bone_nodes, seen_nodes = {}, {}
    for bname, rec in hb.items():
        if bname not in HUMANOID_PARENT:
            issues.append(_issue("vrm1_unknown_bone", "error", f"Unknown VRM 1.0 bone '{bname}'."))
            continue
        ni = (rec or {}).get("node")
        if not (isinstance(ni, int) and 0 <= ni < len(nodes)):
            issues.append(_issue("vrm1_bone_node_oob", "error", f"Humanoid bone '{bname}' node {ni} out of range."))
            continue
        if ni in seen_nodes:
            issues.append(_issue("vrm1_duplicate_bone_node", "error", f"Node {ni} assigned to both '{seen_nodes[ni]}' and '{bname}'."))
        else:
            seen_nodes[ni] = bname
            bone_nodes[bname] = ni
    for child_slot, req_parent in HUMANOID_MANDATORY_PARENT.items():
        if child_slot in bone_nodes and req_parent not in bone_nodes:
            issues.append(_issue("vrm1_missing_parent_bone", "error", f"Bone '{child_slot}' requires '{req_parent}'."))
    for bname, ni in bone_nodes.items():
        for anc in required_ancestors(bname):
            if anc in bone_nodes:
                if not _is_ancestor_node(bone_nodes[anc], ni, parent_map):
                    issues.append(_issue("vrm1_bone_hierarchy", "error", f"Bone '{bname}' is not under '{anc}'."))
                break

    if "firstPerson" in vrm:
        fp = vrm["firstPerson"] or {}
        if "meshAnnotations" in fp:
            anns = fp["meshAnnotations"]
            if not isinstance(anns, list) or len(anns) == 0:
                issues.append(_issue("vrm1_fp_empty", "error", "firstPerson.meshAnnotations must not be empty."))
            else:
                for ai, ann in enumerate(anns):
                    ni = (ann or {}).get("node")
                    if not (isinstance(ni, int) and 0 <= ni < len(nodes)) or "mesh" not in nodes[ni]:
                        issues.append(_issue("vrm1_fp_node_oob", "error", f"firstPerson.meshAnnotations[{ai}] node invalid."))

    exprs = vrm.get("expressions") or {}
    for group_key in ("preset", "custom"):
        for ename, expr in (exprs.get(group_key) or {}).items():
            for ov in ("overrideBlink", "overrideLookAt", "overrideMouth"):
                if ov in expr and expr[ov] not in EXPRESSION_OVERRIDE_TYPES:
                    issues.append(_issue("vrm1_expr_override", "error", f"Expression '{ename}' invalid {ov}: {expr[ov]!r}."))
            if "morphTargetBinds" in expr:
                mbinds = expr["morphTargetBinds"]
                if not isinstance(mbinds, list) or len(mbinds) == 0:
                    issues.append(_issue("vrm1_expr_empty_binds", "error", f"Expression '{ename}' has empty morphTargetBinds."))
                    continue
                for bind in mbinds:
                    ni, ti = bind.get("node"), bind.get("index")
                    if not (isinstance(ni, int) and 0 <= ni < len(nodes)) or "mesh" not in nodes[ni]:
                        issues.append(_issue("vrm1_expr_node_oob", "error", f"Expression '{ename}' bind node invalid."))
                        continue
                    m_idx = nodes[ni]["mesh"]
                    if not (isinstance(m_idx, int) and 0 <= m_idx < len(meshes)):
                        issues.append(_issue("vrm1_expr_mesh_oob", "error", f"Expression '{ename}' mesh index invalid."))
                        continue
                    max_t = max((len(p.get("targets") or ()) for p in (meshes[m_idx].get("primitives") or ())), default=0)
                    if not (isinstance(ti, int) and 0 <= ti < max_t):
                        issues.append(_issue("vrm1_expr_morph_oob", "error", f"Expression '{ename}' morph index {ti} out of range."))

    if "VRMC_springBone" in exts:
        if "VRMC_springBone" not in used:
            issues.append(_issue("vrm1_spring_undeclared", "error", "VRMC_springBone missing from extensionsUsed."))
        sb = exts["VRMC_springBone"]
        cols, cgs = sb.get("colliders") or [], sb.get("colliderGroups") or []
        for ci, col in enumerate(cols):
            if not (isinstance(col.get("node"), int) and 0 <= col["node"] < len(nodes)):
                issues.append(_issue("vrm1_collider_node_oob", "error", f"Spring collider[{ci}] node out of range."))
        for gi, cg in enumerate(cgs):
            for ci in cg.get("colliders") or ():
                if not (isinstance(ci, int) and 0 <= ci < len(cols)):
                    issues.append(_issue("vrm1_cgroup_oob", "error", f"colliderGroups[{gi}] references invalid collider {ci}."))
        for si, sp in enumerate(sb.get("springs") or ()):
            joints = sp.get("joints") or []
            if len(joints) < 2:
                issues.append(_issue("vrm1_spring_short", "error", f"springs[{si}] must have at least 2 joints."))
            prev_ni = None
            for ji, j in enumerate(joints):
                ni = j.get("node")
                if not (isinstance(ni, int) and 0 <= ni < len(nodes)):
                    issues.append(_issue("vrm1_spring_joint_oob", "error", f"springs[{si}].joints[{ji}] node out of range."))
                    prev_ni = None
                    continue
                if prev_ni is not None and not _is_ancestor_node(prev_ni, ni, parent_map):
                    issues.append(_issue(
                        "vrm1_spring_joint_ancestry", "error",
                        f"springs[{si}].joints[{ji}] (node {ni}) is not a descendant of joint {ji - 1} (node {prev_ni}).",
                    ))
                prev_ni = ni
            for gi in sp.get("colliderGroups") or ():
                if not (isinstance(gi, int) and 0 <= gi < len(cgs)):
                    issues.append(_issue("vrm1_spring_cg_oob", "error", f"springs[{si}] colliderGroup {gi} out of range."))

    for mi, mat in enumerate(materials):
        mt = (mat.get("extensions") or {}).get("VRMC_materials_mtoon")
        if mt is not None:
            if "VRMC_materials_mtoon" not in used:
                issues.append(_issue("vrm1_mtoon_undeclared", "error", "VRMC_materials_mtoon missing from extensionsUsed."))
            if mt.get("specVersion") != "1.0":
                issues.append(_issue("vrm1_mtoon_ver", "error", f"materials[{mi}] MToon specVersion invalid."))
            for tfield in ("shadeMultiplyTexture", "matcapTexture", "rimMultiplyTexture", "outlineWidthMultiplyTexture"):
                if tfield in mt:
                    ti = mt[tfield].get("index")
                    if not (isinstance(ti, int) and 0 <= ti < len(textures)):
                        issues.append(_issue("vrm1_mtoon_tex_oob", "error", f"materials[{mi}].{tfield} index out of range."))

    # Node constraints & cycle check
    con_deps = {}
    for ni, nd in enumerate(nodes):
        nc = (nd.get("extensions") or {}).get("VRMC_node_constraint")
        if nc is None:
            continue
        if "VRMC_node_constraint" not in used:
            issues.append(_issue("vrm1_constraint_undeclared", "error", "VRMC_node_constraint missing from extensionsUsed."))
        if nc.get("specVersion") != "1.0":
            issues.append(_issue("vrm1_constraint_ver", "error", f"nodes[{ni}] VRMC_node_constraint specVersion invalid."))
        c = nc.get("constraint") or {}
        kind = next((k for k in ("roll", "aim", "rotation") if k in c), None)
        if kind is None:
            issues.append(_issue("vrm1_constraint_kind", "error", f"nodes[{ni}] constraint missing roll/aim/rotation."))
            continue
        src = (c[kind] or {}).get("source")
        if not (isinstance(src, int) and 0 <= src < len(nodes)) or src == ni:
            issues.append(_issue("vrm1_constraint_source", "error", f"nodes[{ni}] constraint source {src} invalid."))
            continue
        if kind == "roll" and c[kind].get("rollAxis") not in NODE_CONSTRAINT_ROLL_AXES:
            issues.append(_issue("vrm1_constraint_axis", "error", f"nodes[{ni}] invalid rollAxis."))
        if kind == "aim" and c[kind].get("aimAxis") not in NODE_CONSTRAINT_AIM_AXES:
            issues.append(_issue("vrm1_constraint_axis", "error", f"nodes[{ni}] invalid aimAxis."))
        con_deps[ni] = src
    for start in con_deps:
        cur, seen = con_deps.get(start), {start}
        while cur is not None:
            if cur in seen:
                issues.append(_issue("vrm1_constraint_cycle", "error", f"Cyclic VRMC_node_constraint involving node {start}."))
                break
            seen.add(cur)
            cur = con_deps.get(cur)


def _verify_vrm0(vrm, nodes, meshes, textures, materials, parent_map, issues):
    if vrm.get("specVersion") != "0.0":
        issues.append(_issue("vrm0_spec_version", "error", f"VRM.specVersion is {vrm.get('specVersion')!r}."))
    meta = vrm.get("meta") or {}
    if not str(meta.get("title") or "").strip():
        issues.append(_issue("vrm0_meta_title", "error", "VRM.meta.title is required."))
    if meta.get("allowedUserName") not in VRM0_ALLOWED_USER:
        issues.append(_issue("vrm0_meta_user", "error", f"Invalid VRM.meta.allowedUserName: {meta.get('allowedUserName')!r}."))
    if "texture" in meta and meta["texture"] not in (None, -1):
        ti = meta["texture"]
        if not (isinstance(ti, int) and 0 <= ti < len(textures)):
            issues.append(_issue("vrm0_thumb_oob", "error", f"VRM.meta.texture index {ti} out of range."))

    hb_list = (vrm.get("humanoid") or {}).get("humanBones") or []
    bone_nodes, seen_nodes = {}, {}
    for entry in hb_list:
        b, ni = entry.get("bone"), entry.get("node")
        if not (isinstance(ni, int) and 0 <= ni < len(nodes)):
            issues.append(_issue("vrm0_bone_node_oob", "error", f"VRM 0.0 bone '{b}' node {ni} out of range."))
            continue
        v1 = vrm0_to_vrm1_bone_name(b)
        if v1 is None:
            issues.append(_issue("vrm0_unknown_bone", "error", f"Unknown VRM 0.0 bone '{b}'."))
            continue
        if ni in seen_nodes:
            issues.append(_issue("vrm0_duplicate_bone_node", "error", f"VRM 0.0 node {ni} assigned to both '{seen_nodes[ni]}' and '{b}'."))
        else:
            seen_nodes[ni] = b
            bone_nodes[v1] = ni
    for req in required_humanoid_bones("0.0"):
        if req not in bone_nodes:
            issues.append(_issue("vrm0_missing_bone", "error", f"Missing required VRM 0.0 bone '{vrm0_bone_name(req)}'."))
    for child_slot, req_parent in HUMANOID_MANDATORY_PARENT.items():
        if child_slot in bone_nodes and req_parent not in bone_nodes:
            issues.append(_issue("vrm0_missing_parent_bone", "error", f"VRM 0.0 bone '{vrm0_bone_name(child_slot)}' requires '{vrm0_bone_name(req_parent)}'."))
    for bname, ni in bone_nodes.items():
        for anc in required_ancestors(bname):
            if anc in bone_nodes:
                if not _is_ancestor_node(bone_nodes[anc], ni, parent_map):
                    issues.append(_issue("vrm0_bone_hierarchy", "error", f"VRM 0.0 bone '{bname}' not under '{anc}'."))
                break

    for grp in (vrm.get("blendShapeMaster") or {}).get("blendShapeGroups") or ():
        if grp.get("presetName") not in VRM0_EXPRESSION_PRESETS:
            issues.append(_issue("vrm0_bs_preset", "error", f"Invalid blendShape presetName {grp.get('presetName')!r}."))
        for bind in grp.get("binds") or ():
            mi, ti = bind.get("mesh"), bind.get("index")
            if not (isinstance(mi, int) and 0 <= mi < len(meshes)):
                issues.append(_issue("vrm0_bs_mesh_oob", "error", f"BlendShape '{grp.get('name')}' mesh index invalid."))
                continue
            max_t = max((len(p.get("targets") or ()) for p in (meshes[mi].get("primitives") or ())), default=0)
            if not (isinstance(ti, int) and 0 <= ti < max_t):
                issues.append(_issue("vrm0_bs_morph_oob", "error", f"BlendShape '{grp.get('name')}' morph index {ti} out of range."))

    sec = vrm.get("secondaryAnimation") or {}
    cgs = sec.get("colliderGroups") or []
    for ci, cg in enumerate(cgs):
        if not (isinstance(cg.get("node"), int) and 0 <= cg["node"] < len(nodes)):
            issues.append(_issue("vrm0_cg_node_oob", "error", f"secondaryAnimation.colliderGroups[{ci}] node out of range."))
    for bi, bg in enumerate(sec.get("boneGroups") or ()):
        if "stiffiness" not in bg:
            issues.append(_issue("vrm0_bg_stiffiness", "error", f"boneGroups[{bi}] missing VRM 0.0 'stiffiness' field."))
        if not isinstance(bg.get("gravityDir"), dict):
            issues.append(_issue("vrm0_bg_gdir", "error", f"boneGroups[{bi}].gravityDir must be an {{x,y,z}} object."))
        for ni in bg.get("bones") or ():
            if not (isinstance(ni, int) and 0 <= ni < len(nodes)):
                issues.append(_issue("vrm0_bg_bone_oob", "error", f"boneGroups[{bi}] bone node {ni} out of range."))
        for cgi in bg.get("colliderGroups") or ():
            if not (isinstance(cgi, int) and 0 <= cgi < len(cgs)):
                issues.append(_issue("vrm0_bg_cg_oob", "error", f"boneGroups[{bi}] colliderGroup {cgi} out of range."))

    if len(vrm.get("materialProperties") or ()) != len(materials):
        issues.append(_issue("vrm0_mat_count", "warn", "materialProperties length differs from glTF materials count."))


def verify_vrma_file(path, *, forbidden_paths=()):
    """Read back and strictly verify a written ``.vrma`` (``VRMC_vrm_animation`` 1.0) file."""
    with open(path, "rb") as fh:
        raw = fh.read()
    try:
        doc, bin_data = parse_glb(raw)
    except Exception as exc:
        return {"verified": False, "verdict": "errors", "bytes": len(raw),
                "issues": [_issue("vrma_glb_parse", "error", str(exc))], "stats": {}}
    issues = _check_common_glb(doc, bin_data, raw, forbidden_paths=forbidden_paths)
    stats = verify_vrma_doc(doc, issues, bin_data=bin_data)
    errors = sum(1 for i in issues if i["severity"] == "error")
    warns = sum(1 for i in issues if i["severity"] == "warn")
    return {
        "verified": errors == 0,
        "verdict": "errors" if errors else ("warnings" if warns else "clean"),
        "bytes": len(raw),
        "issues": issues,
        "stats": stats,
    }


def _collect_stats(doc, version):
    exts = doc.get("extensions") or {}
    if version == "1.0":
        vrm = exts.get("VRMC_vrm") or {}
        sb = exts.get("VRMC_springBone") or {}
        expr = vrm.get("expressions") or {}
        return {
            "humanoid_bones": len((vrm.get("humanoid") or {}).get("humanBones") or {}),
            "expressions_preset": len(expr.get("preset") or {}),
            "expressions_custom": len(expr.get("custom") or {}),
            "springs": len(sb.get("springs") or ()),
            "colliders": len(sb.get("colliders") or ()),
            "constraints": sum(1 for n in (doc.get("nodes") or ()) if "VRMC_node_constraint" in (n.get("extensions") or {})),
            "mtoon_materials": sum(1 for m in (doc.get("materials") or ()) if "VRMC_materials_mtoon" in (m.get("extensions") or {})),
            "meshes": len(doc.get("meshes") or ()),
            "images": len(doc.get("images") or ()),
        }
    if version == "0.0":
        vrm = exts.get("VRM") or {}
        sec = vrm.get("secondaryAnimation") or {}
        return {
            "humanoid_bones": len((vrm.get("humanoid") or {}).get("humanBones") or ()),
            "blend_shape_groups": len((vrm.get("blendShapeMaster") or {}).get("blendShapeGroups") or ()),
            "springs": len(sec.get("boneGroups") or ()),
            "colliders": sum(len(cg.get("colliders") or ()) for cg in (sec.get("colliderGroups") or ())),
            "mtoon_materials": sum(1 for m in (vrm.get("materialProperties") or ()) if m.get("shader") == "VRM/MToon"),
            "meshes": len(doc.get("meshes") or ()),
            "images": len(doc.get("images") or ()),
        }
    return {}


def default_forbidden_paths(blend_filepath=""):
    """Standard local folder prefixes that must never leak into an exported VRM/VRMA file."""
    home = os.path.expanduser("~")
    out = []
    if home not in ("", "/", "~"):
        out.append(home)
    if blend_filepath:
        folder = os.path.dirname(blend_filepath)
        if folder and folder not in out:
            out.append(folder)
    return tuple(out)
