# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pre-export VRM 1.0 / VRM 0.x model validator (NO_NUMPY_OK, no Blender).

Mirrors and extends the Blender VRM Add-on's 'Validate VRM Model' checklist so creators and agents get exact,
actionable findings before writing a .vrm file.
"""

import math

from .ui_text import n_
from .vrm_spec import (
    HUMANOID_MANDATORY_PARENT,
    HUMANOID_PARENT,
    VRM0_ALLOWED_USER,
    VRM0_LICENSE_NAMES,
    VRM1_AVATAR_PERMISSIONS,
    VRM1_COMMERCIAL_USAGE,
    VRM1_CREDIT_NOTATION,
    VRM1_MODIFICATION,
    required_ancestors,
    required_humanoid_bones,
)

ERROR, WARN, INFO = "error", "warn", "info"

VRM_CARD_TITLES = {
    "vrm_no_armature": "No armature for VRM avatar",
    "vrm_missing_required_bone": "Required VRM humanoid bone missing",
    "vrm_missing_parent_bone": "Optional VRM bone missing required parent",
    "vrm_unknown_humanoid_bone": "Unknown VRM humanoid bone slot",
    "vrm_bone_not_found": "Assigned VRM bone missing from armature",
    "vrm_duplicate_bone": "Bone assigned to multiple VRM slots",
    "vrm_bone_hierarchy": "Invalid VRM humanoid bone hierarchy",
    "vrm_not_tpose": "Avatar arms deviate from T-pose",
    "vrm_facing_reversed": "Avatar facing auto-oriented for VRM",
    "vrm_unusual_height": "Unusual avatar height",
    "vrm_unapplied_scale": "Armature scale baked on export",
    "vrm_missing_name": "VRM model name is empty",
    "vrm_missing_author": "VRM author is missing",
    "vrm_missing_license_url": "VRM 1.0 licenseUrl is missing",
    "vrm_invalid_meta_enum": "Invalid VRM license metadata",
    "vrm_no_meshes": "No visible meshes for VRM export",
    "vrm_missing_uv": "Mesh has no UV map",
    "vrm_excess_bone_weights": "Mesh exceeds 4 bone weights per vertex",
    "vrm_high_triangles": "High triangle count for mobile VRM",
    "vrm_many_materials": "Many material slots",
    "vrm_expr_missing_mesh": "Expression references missing mesh",
    "vrm_expr_missing_shape_key": "Expression references missing shape key",
    "vrm_collider_missing_bone": "Spring collider references missing bone",
    "vrm_collider_radius": "Spring collider radius must be positive",
    "vrm_spring_no_bones": "Spring chain has no valid bones",
    "vrm_spring_missing_collider_group": "Spring chain references missing collider group",
    "vrm_local_path_leak": "Written VRM contains a local filesystem path",
    "vrm0_mat_count": "VRM 0.x materialProperties count mismatch",
    "vrm_morph_nonfinite": n_("Morph target contains NaN or infinite delta"),
    "vrm_morph_unphysical_delta": n_("Morph target delta exceeds 2 m"),
    "vrm_morph_bad_accessor": n_("Morph target accessor index is invalid"),
    "vrm_morph_missing_bounds": n_("Morph target accessor missing min/max bounds"),
}

VRM_CARD_FIXES = {
    "vrm_missing_required_bone": "Run Auto-Setup VRM or assign the bone in the VRM Humanoid panel",
    "vrm_missing_parent_bone": "Assign the required parent humanoid bone (e.g. chest before upperChest)",
    "vrm_not_tpose": "Pose upper arms horizontally in T-pose before exporting",
    "vrm_missing_uv": "Unwrap UVs on the mesh before exporting",
    "vrm_excess_bone_weights": "Limit vertex weights to 4 bones (Weights > Limit Total)",
    "vrm_local_path_leak": "Pack or strip local image/metadata paths before exporting",
    "vrm_morph_nonfinite": n_("Inspect and clean NaN/Inf vertices in shape keys before exporting"),
    "vrm_morph_unphysical_delta": n_("Clamp extreme shape-key offsets or re-bake relative to Basis"),
    "vrm_morph_bad_accessor": n_("Re-export the VRM to rebuild glTF morph target accessors"),
    "vrm_morph_missing_bounds": n_("Re-export with accessor min/max bounds computed for every morph target"),
}


def _finding(code, severity, subject, message, fix):
    return {"code": code, "severity": severity, "subject": subject, "message": message, "fix": fix}


def _is_descendant(bone, ancestor, parent_map):
    cur = parent_map.get(bone)
    seen = set()
    while cur and cur not in seen:
        if cur == ancestor:
            return True
        seen.add(cur)
        cur = parent_map.get(cur)
    return False


def validate_vrm_facts(facts, spec_version="1.0"):
    """Validate plain scene facts before VRM export.

    ``facts`` keys:
    * ``armature``: str or None
    * ``bone_names``: list[str]
    * ``parent_map``: dict[str, str | None]
    * ``bone_heads``: dict[str, (x,y,z)] (world space, Blender Z-up)
    * ``bone_tails``: dict[str, (x,y,z)] (world space, Blender Z-up)
    * ``humanoid``: dict[vrm1_bone, blender_bone_name]
    * ``meta``: dict
    * ``meshes``: list[{name, triangles, material_count, has_uv, max_influences, shape_keys, skinned}]
    * ``expressions``: dict[name, {binds: [{mesh, shape_key, weight}]}]
    * ``springs``: list[{name, bones, stiffness, drag_force, gravity_power, hit_radius, collider_groups}]
    * ``colliders``: list[{group, bone, shape, radius}]
    * ``unit_scale``: float
    * ``armature_scale``: (sx, sy, sz)
    * ``facing_y``: float (world Y component of forward vector; standard Blender forward is -1.0)
    * ``height_m``: float
    """
    findings = []
    arm = facts.get("armature")
    if not arm:
        findings.append(_finding(
            "vrm_no_armature", ERROR, "",
            "No armature found to export as a VRM humanoid avatar.",
            "Add or select a humanoid armature and skin your character mesh to it.",
        ))
        return _summarize(findings, spec_version)

    bones = set(facts.get("bone_names") or ())
    parent_map = facts.get("parent_map") or {}
    humanoid = facts.get("humanoid") or {}
    meta = facts.get("meta") or {}
    meshes = facts.get("meshes") or []

    # 1. Required humanoid bones (15 for VRM 1.0, 17 including chest & neck for VRM 0.x).
    missing_req = [b for b in required_humanoid_bones(spec_version) if not humanoid.get(b)]
    for req in missing_req:
        findings.append(_finding(
            "vrm_missing_required_bone", ERROR, req,
            f"Required VRM {spec_version} humanoid bone '{req}' is not assigned.",
            "Run Auto-Setup VRM or assign the bone in the VRM Humanoid panel.",
        ))

    # 2. Assigned bones exist, are unique, and obey ancestry.
    seen_targets = {}
    for vrm_bone, bname in humanoid.items():
        if not bname:
            continue
        if vrm_bone not in HUMANOID_PARENT:
            findings.append(_finding(
                "vrm_unknown_humanoid_bone", WARN, vrm_bone,
                f"Unknown VRM humanoid slot '{vrm_bone}'.",
                "Remove invalid humanoid bone mapping.",
            ))
            continue
        if bname not in bones:
            findings.append(_finding(
                "vrm_bone_not_found", ERROR, vrm_bone,
                f"Assigned bone '{bname}' for '{vrm_bone}' does not exist in armature '{arm}'.",
                "Re-run Auto-Setup VRM or pick an existing bone.",
            ))
            continue
        if bname in seen_targets:
            findings.append(_finding(
                "vrm_duplicate_bone", ERROR, bname,
                f"Bone '{bname}' is assigned to both '{seen_targets[bname]}' and '{vrm_bone}'.",
                "Assign a distinct bone to each VRM humanoid slot.",
            ))
        else:
            seen_targets[bname] = vrm_bone

        for anc in required_ancestors(vrm_bone):
            anc_bone = humanoid.get(anc)
            if anc_bone and anc_bone in bones:
                if not _is_descendant(bname, anc_bone, parent_map):
                    findings.append(_finding(
                        "vrm_bone_hierarchy", ERROR, vrm_bone,
                        f"'{vrm_bone}' ({bname}) is not a descendant of '{anc}' ({anc_bone}).",
                        "Fix the bone parenting or humanoid bone assignment.",
                    ))
                break

    for child_slot, req_parent in HUMANOID_MANDATORY_PARENT.items():
        if humanoid.get(child_slot) and not humanoid.get(req_parent):
            findings.append(_finding(
                "vrm_missing_parent_bone", ERROR, child_slot,
                f"'{child_slot}' requires '{req_parent}' to also be assigned per VRM specification.",
                f"Assign '{req_parent}' or clear '{child_slot}' in the VRM Humanoid panel.",
            ))

    # 3. T-pose & coordinate orientation checks.
    heads = facts.get("bone_heads") or {}
    tails = facts.get("bone_tails") or {}
    _check_tpose(findings, humanoid, heads, tails)

    facing_y = facts.get("facing_y")
    if facing_y is not None and facing_y > 0.35:
        findings.append(_finding(
            "vrm_facing_reversed", INFO, arm,
            "Character faces +Y in Blender instead of standard -Y; Angelo will auto-orient it for VRM on export.",
            "No action needed if Normalize Skeleton is enabled, or rotate the character 180° around Z.",
        ))

    height_m = float(facts.get("height_m") or 0.0)
    if height_m > 0.0 and (height_m < 0.3 or height_m > 4.0):
        findings.append(_finding(
            "vrm_unusual_height", WARN, arm,
            f"Avatar height is {height_m:.2f} m (typical humanoid avatars are 0.8–2.2 m).",
            "Check scene unit scale and apply object scale if the avatar is in centimetres.",
        ))

    arm_scale = facts.get("armature_scale") or (1.0, 1.0, 1.0)
    if any(abs(float(s) - 1.0) > 1e-3 for s in arm_scale):
        findings.append(_finding(
            "vrm_unapplied_scale", INFO, arm,
            f"Armature '{arm}' has non-unit scale ({arm_scale[0]:.3f}, {arm_scale[1]:.3f}, {arm_scale[2]:.3f}); "
            "Normalize Skeleton will bake transforms cleanly on export.",
            "Keep Normalize Skeleton enabled or apply transforms (Ctrl+A).",
        ))

    # 4. Metadata checks.
    title = str(meta.get("name") or "").strip()
    if not title:
        findings.append(_finding(
            "vrm_missing_name", ERROR, "meta.name",
            "VRM model name is empty.",
            "Enter a model name in the VRM Metadata panel.",
        ))
    authors = [str(a).strip() for a in (meta.get("authors") or ()) if str(a).strip()]
    if not authors:
        findings.append(_finding(
            "vrm_missing_author", ERROR if spec_version == "1.0" else WARN, "meta.authors",
            "VRM metadata requires at least one author.",
            "Enter an author name in the VRM Metadata panel.",
        ))
    if spec_version == "1.0":
        if not str(meta.get("licenseUrl") or "").strip():
            findings.append(_finding(
                "vrm_missing_license_url", ERROR, "meta.licenseUrl",
                "VRM 1.0 metadata requires a licenseUrl.",
                "Use the default VRM 1.0 license URL (https://vrm.dev/licenses/1.0/).",
            ))
        for field, allowed in (
            ("avatarPermission", VRM1_AVATAR_PERMISSIONS),
            ("commercialUsage", VRM1_COMMERCIAL_USAGE),
            ("creditNotation", VRM1_CREDIT_NOTATION),
            ("modification", VRM1_MODIFICATION),
        ):
            val = meta.get(field)
            if val is not None and val not in allowed:
                findings.append(_finding(
                    "vrm_invalid_meta_enum", ERROR, f"meta.{field}",
                    f"Invalid VRM 1.0 metadata value '{val}' for {field}.",
                    f"Choose one of: {', '.join(allowed)}.",
                ))
    else:
        perm = meta.get("allowedUserName")
        if perm is not None and perm not in VRM0_ALLOWED_USER:
            findings.append(_finding(
                "vrm_invalid_meta_enum", ERROR, "meta.allowedUserName",
                f"Invalid VRM 0.0 allowedUserName '{perm}'.",
                f"Choose one of: {', '.join(VRM0_ALLOWED_USER)}.",
            ))
        lic = meta.get("vrm0LicenseName")
        if lic is not None and lic not in VRM0_LICENSE_NAMES:
            findings.append(_finding(
                "vrm_invalid_meta_enum", ERROR, "meta.vrm0LicenseName",
                f"Invalid VRM 0.0 licenseName '{lic}'.",
                f"Choose one of: {', '.join(VRM0_LICENSE_NAMES)}.",
            ))

    # 5. Mesh, skinning, UV, and budget checks.
    if not meshes:
        findings.append(_finding(
            "vrm_no_meshes", ERROR, arm,
            "No visible meshes found to export with the VRM avatar.",
            "Unhide or select your character meshes.",
        ))
    total_tris = 0
    total_mats = 0
    mesh_shapes = {}
    for m in meshes:
        mname = m["name"]
        total_tris += int(m.get("triangles") or 0)
        total_mats += int(m.get("material_count") or 0)
        mesh_shapes[mname] = set(m.get("shape_keys") or ())
        if not m.get("has_uv") and int(m.get("triangles") or 0) > 0:
            findings.append(_finding(
                "vrm_missing_uv", WARN, mname,
                f"Mesh '{mname}' has no UV map; textured MToon shaders will look flat.",
                "Unwrap UVs for the mesh before exporting.",
            ))
        if int(m.get("max_influences") or 0) > 4:
            findings.append(_finding(
                "vrm_excess_bone_weights", WARN, mname,
                f"Mesh '{mname}' has vertices weighted to more than 4 bones; VRM/glTF keeps top 4 per vertex.",
                "Limit vertex weights to 4 bones (Weights > Limit Total) for exact parity.",
            ))
    if total_tris > 70_000:
        findings.append(_finding(
            "vrm_high_triangles", INFO, arm,
            f"Avatar has {total_tris:,} triangles (mobile/VRChat VRM recommendation is <= 70,000).",
            "Decimate or optimize high-density clothing/hair if targeting mobile or Quest.",
        ))
    if total_mats > 16:
        findings.append(_finding(
            "vrm_many_materials", INFO, arm,
            f"Avatar uses {total_mats} material slots (fewer materials reduce draw calls in VRM apps).",
            "Consider atlasing materials for better real-time performance.",
        ))

    # 6. Expression binding checks.
    for expr_name, expr in (facts.get("expressions") or {}).items():
        for bind in expr.get("binds") or ():
            mname, sk = bind.get("mesh", ""), bind.get("shape_key", "")
            if mname not in mesh_shapes:
                findings.append(_finding(
                    "vrm_expr_missing_mesh", WARN, expr_name,
                    f"Expression '{expr_name}' references missing mesh '{mname}'.",
                    "Remove stale expression binds or re-run Auto-Map Expressions.",
                ))
            elif sk not in mesh_shapes[mname]:
                findings.append(_finding(
                    "vrm_expr_missing_shape_key", WARN, expr_name,
                    f"Expression '{expr_name}' references missing shape key '{sk}' on '{mname}'.",
                    "Update the expression bind or re-run Auto-Map Expressions.",
                ))

    # 7. Spring bone & collider checks.
    collider_groups = {c.get("group") for c in (facts.get("colliders") or ()) if c.get("group")}
    for col in facts.get("colliders") or ():
        if col.get("bone") not in bones:
            findings.append(_finding(
                "vrm_collider_missing_bone", WARN, col.get("group", ""),
                f"Spring collider references missing bone '{col.get('bone')}'.",
                "Assign a valid bone to the collider.",
            ))
        if float(col.get("radius", 0.0)) <= 0.0:
            findings.append(_finding(
                "vrm_collider_radius", WARN, col.get("group", ""),
                "Spring collider radius must be positive.",
                "Set collider radius > 0.",
            ))
    for sp in facts.get("springs") or ():
        sbones = [b for b in (sp.get("bones") or ()) if b in bones]
        if not sbones:
            findings.append(_finding(
                "vrm_spring_no_bones", WARN, sp.get("name", ""),
                f"Spring chain '{sp.get('name')}' has no valid bones in the armature.",
                "Assign a valid root bone to the spring chain.",
            ))
        for cg in sp.get("collider_groups") or ():
            if cg not in collider_groups:
                findings.append(_finding(
                    "vrm_spring_missing_collider_group", WARN, sp.get("name", ""),
                    f"Spring chain '{sp.get('name')}' references unknown collider group '{cg}'.",
                    "Create the collider group or unassign it from the spring chain.",
                ))

    return _summarize(findings, spec_version)


def _check_tpose(findings, humanoid, heads, tails):
    """Warn if upper arms deviate significantly from a horizontal T-pose (e.g. steep A-pose)."""
    for side, upper_key, lower_key in (
        ("left", "leftUpperArm", "leftLowerArm"),
        ("right", "rightUpperArm", "rightLowerArm"),
    ):
        ub = humanoid.get(upper_key)
        lb = humanoid.get(lower_key)
        if not ub or ub not in heads:
            continue
        p0 = heads[ub]
        p1 = heads[lb] if (lb and lb in heads) else tails.get(ub)
        if p1 is None:
            continue
        dx, dy, dz = p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]
        horiz = math.hypot(dx, dy)
        length = math.hypot(horiz, dz)
        if length < 1e-5:
            continue
        tilt_deg = abs(math.degrees(math.atan2(dz, horiz)))
        if tilt_deg > 25.0:
            findings.append(_finding(
                "vrm_not_tpose", WARN, upper_key,
                f"{side.title()} upper arm slopes {tilt_deg:.0f}° from horizontal (VRM recommends a T-pose).",
                "Pose arms horizontally in T-pose before exporting (or enable Bake Current Pose in T-pose).",
            ))


def _summarize(findings, spec_version):
    errors = sum(1 for f in findings if f["severity"] == ERROR)
    warnings = sum(1 for f in findings if f["severity"] == WARN)
    infos = sum(1 for f in findings if f["severity"] == INFO)
    verdict = "errors" if errors else ("warnings" if warnings else "clean")
    return {
        "spec_version": spec_version,
        "valid": errors == 0,
        "verdict": verdict,
        "counts": {"error": errors, "warn": warnings, "info": infos},
        "findings": findings,
    }
