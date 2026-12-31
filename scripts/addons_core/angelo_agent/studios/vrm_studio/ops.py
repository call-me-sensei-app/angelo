# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live Blender 5.3 execution kernels for ``vrm_studio_ops``."""

from __future__ import annotations

import difflib
import time

import bpy

from ... import (
    vrm_export,
    vrm_gather,
    vrm_humanoid,
    vrm_materials,
    vrm_props,
    vrm_sandbox,
    vrm_spec,
    vrm_spring_bake,
    vrm_validate,
    vrm_vrma_import,
)
from ...refusal_codes import RefusalError
from ...v300_path_guard import require_read_path, require_write_path
from ...v330_asset_io_spec import scan_referenced_uris
from .._shared.validation import make_error_receipt, make_measured_receipt

_KIND = "vrm_studio_ops"


def _obj_handle(obj):
    if obj is None:
        return None
    try:
        from ... import scene_queries
        return scene_queries.object_handle(obj)
    except Exception:
        return None


def _resolve_window(context):
    win = getattr(context, "window", None)
    if win is not None:
        return win
    wm = getattr(bpy.context, "window_manager", None)
    wins = getattr(wm, "windows", None) if wm is not None else None
    return wins[0] if wins else None


def _resolve_obj(context, scene, ref):
    if not ref:
        return None
    objs = getattr(context, "objects", None) or {}
    aliases = getattr(context, "aliases", None) or {}
    if isinstance(ref, str) and ref in objs:
        return objs[ref]
    if isinstance(ref, str) and ref in aliases:
        return aliases[ref]
    if isinstance(ref, str) and ref.lstrip("$") in aliases:
        return aliases[ref.lstrip("$")]
    if hasattr(context, "resolve"):
        try:
            return context.resolve(ref)
        except Exception:
            pass
    if scene is not None and ref in scene.objects:
        return scene.objects[ref]
    return bpy.data.objects.get(ref)


def _resolve_armature(context, scene, operation, *, required=True):
    params = operation.get("parameters") or {}
    explicit = params.get("armature")
    op_target = operation.get("target")
    if op_target and (str(op_target).startswith("scn:") or str(op_target) == "scene"):
        op_target = None
    ref = explicit or (op_target if not params.get("target_object") else None)
    if ref:
        obj = _resolve_obj(context, scene, ref)
        if obj is None:
            pool = [o.name for o in (scene.objects if scene is not None else bpy.data.objects) if o.type == "ARMATURE"]
            near = difflib.get_close_matches(str(ref), pool, n=3, cutoff=0.4)
            hint = f" (did you mean: {', '.join(near)})" if near else ""
            raise RefusalError(f"vrm_studio_ops armature {ref!r} was not found{hint}", code="VALIDATION")
        if obj.type != "ARMATURE":
            if not explicit:
                for mod in getattr(obj, "modifiers", ()):
                    if mod.type == "ARMATURE" and mod.object and mod.object.type == "ARMATURE":
                        return mod.object
            raise RefusalError(f"vrm_studio_ops armature {ref!r} has type {obj.type!r}, expected 'ARMATURE'", code="VALIDATION")
        return obj
    arm = vrm_export.find_target_armature(context)
    if arm is None and scene is not None:
        arms = [o for o in scene.objects if o.type == "ARMATURE"]
        if len(arms) == 1:
            arm = arms[0]
        elif arms:
            arm = next((a for a in arms if vrm_gather._read_user_humanoid(a)), arms[0])
    if arm is None and required:
        raise RefusalError(
            "No armature found in scene; pass armature='<name>' or run CREATE_HUMANOID / IMPORT_VRM first.",
            code="VALIDATION",
        )
    return arm


def _register_alias(context, alias, obj):
    if not alias or obj is None:
        return
    aliases = getattr(context, "aliases", None)
    if isinstance(aliases, dict):
        clean = str(alias).lstrip("$")
        aliases[clean] = obj
        aliases["$" + clean] = obj


def _driven_meshes(context, scene, arm, *, selection_only=False):
    vl = getattr(context, "view_layer", None) or bpy.context.view_layer
    sel = set(getattr(context, "selected_objects", ()) or ()) if selection_only else set()
    return vrm_gather._export_meshes(scene, vl, arm, selection_only, sel)


def _avatar_summary(context, arm, scene):
    cfg = getattr(arm.data, "angelo_vrm", None)
    meshes = _driven_meshes(context, scene, arm, selection_only=False)
    hmap = vrm_gather._read_user_humanoid(arm)
    spec_ver = str(cfg.spec_version) if cfg is not None else "1.0"
    req_bones = vrm_spec.required_humanoid_bones(spec_ver)
    missing_req = [b for b in req_bones if b not in hmap]
    mats = []
    seen_m = set()
    for mo in meshes:
        for slot in mo.material_slots:
            mat = slot.material
            if mat is None or mat.as_pointer() in seen_m:
                continue
            seen_m.add(mat.as_pointer())
            mc = getattr(mat, "angelo_vrm_mtoon", None)
            mats.append({
                "name": mat.name,
                "use_custom": bool(mc.use_custom) if mc is not None else False,
                "mtoon_enabled": bool(mc.enabled) if mc is not None else False,
                "alpha_mode": str(mc.alpha_mode) if mc is not None else "AUTO",
                "outline_mode": str(mc.outline_mode) if mc is not None else "none",
            })
    exprs = []
    if cfg is not None:
        for e in cfg.expressions:
            exprs.append({
                "name": e.name,
                "is_custom": bool(e.is_custom),
                "binds": len(e.binds),
                "preview": round(float(e.preview_weight), 4),
            })
    springs = []
    if cfg is not None:
        for s in cfg.springs:
            springs.append({
                "name": s.name,
                "root_bone": s.root_bone,
                "joints": len(s.joints),
                "collider_groups": s.collider_groups,
            })
    return {
        "armature": arm.name,
        "handle": _obj_handle(arm),
        "bone_count": len(arm.data.bones),
        "spec_version": spec_ver,
        "vrma_ready": len(missing_req) == 0,
        "vrm_ready": len(missing_req) == 0 and len(meshes) > 0,
        "metadata": {
            "title": cfg.model_name if cfg else "",
            "version": cfg.version if cfg else "",
            "authors": cfg.authors if cfg else "",
            "avatar_permission": cfg.avatar_permission if cfg else "",
            "commercial_usage": cfg.commercial_usage if cfg else "",
            "modification": cfg.modification if cfg else "",
            "thumbnail_image": cfg.thumbnail.name if (cfg and cfg.thumbnail) else None,
        },
        "humanoid": {
            "mapped_count": len(hmap),
            "required_total": len(req_bones),
            "missing_required": missing_req,
            "bones": dict(hmap),
        },
        "meshes": [
            {
                "name": m.name,
                "handle": _obj_handle(m),
                "vertices": len(m.data.vertices) if m.data else 0,
                "shape_keys": max(0, len(m.data.shape_keys.key_blocks) - 1) if (m.data and m.data.shape_keys) else 0,
            }
            for m in meshes
        ],
        "materials": mats,
        "expressions": exprs,
        "springs": springs,
        "collider_count": len(cfg.colliders) if cfg else 0,
        "look_at": {
            "type": cfg.look_at_type if cfg else "bone",
            "offset": [round(float(v), 4) for v in cfg.first_person_offset] if cfg else [0.0, 0.06, 0.0],
        },
    }


def _enrich_findings(findings):
    out = []
    for f in findings or ():
        code = f.get("code", "")
        row = dict(f)
        if not row.get("fix"):
            fix = vrm_validate.VRM_CARD_FIXES.get(code)
            if fix:
                row["fix"] = str(fix)
        out.append(row)
    return out


def _op_inspect(context, scene, operation, t0):
    arm = _resolve_armature(context, scene, operation, required=False)
    if arm is None:
        return make_measured_receipt(
            _KIND, "INSPECT",
            measured={"armatures": [], "has_armature": False},
            scene_changed=False, undo_steps=0,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            next_ops=["CREATE_HUMANOID", "IMPORT_VRM"],
        )
    summary = _avatar_summary(context, arm, scene)
    summary["all_armatures"] = [o.name for o in (scene.objects if scene else bpy.data.objects) if o.type == "ARMATURE"]
    summary["has_armature"] = True
    return make_measured_receipt(
        _KIND, "INSPECT",
        measured=summary,
        scene_changed=False, undo_steps=0,
        elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        next_ops=(["VALIDATE", "EXPORT_VRM"] if summary["vrm_ready"] else ["AUTO_SETUP", "VALIDATE"]),
    )


def _op_validate(context, scene, operation, t0):
    p = operation.get("parameters") or {}
    arm = _resolve_armature(context, scene, operation, required=False)
    if arm is None:
        return make_measured_receipt(
            _KIND, "VALIDATE",
            measured={"verdict": "errors", "vrm_ready": False, "vrma_ready": False, "findings": [{
                "code": "vrm_no_armature", "severity": "error", "subject": "",
                "message": "Scene has no armature to validate as VRM",
                "fix": str(vrm_validate.VRM_CARD_FIXES.get("vrm_no_armature", "")),
            }]},
            scene_changed=False, undo_steps=0,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            next_ops=["CREATE_HUMANOID", "IMPORT_VRM"],
        )
    spec_ver = p.get("spec_version") or getattr(arm.data.angelo_vrm, "spec_version", "1.0")
    rep = vrm_export.validate_vrm(
        context, armature=arm, spec_version=spec_ver, selection_only=bool(p.get("selection_only", False)),
    )
    findings = _enrich_findings(rep.get("findings"))
    hmap = vrm_gather._read_user_humanoid(arm)
    missing_req = [b for b in vrm_spec.required_humanoid_bones(spec_ver) if b not in hmap]
    meshes = _driven_meshes(context, scene, arm, selection_only=bool(p.get("selection_only", False)))
    vrma_ready = len(missing_req) == 0
    vrm_ready = (rep.get("counts", {}).get("error", 0) == 0) and len(meshes) > 0
    return make_measured_receipt(
        _KIND, "VALIDATE",
        measured={
            "armature": arm.name,
            "handle": _obj_handle(arm),
            "spec_version": spec_ver,
            "verdict": rep.get("verdict", "clean"),
            "counts": rep.get("counts", {}),
            "findings": findings,
            "vrm_ready": vrm_ready,
            "vrma_ready": vrma_ready,
        },
        scene_changed=False, undo_steps=0,
        elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        next_ops=(["EXPORT_VRM"] if vrm_ready else ["AUTO_SETUP", "SET_METADATA"]),
    )


def _op_create_humanoid(context, scene, operation, t0):
    p = operation.get("parameters") or {}
    res = vrm_humanoid.create_vrm_humanoid_armature(
        context,
        name=str(p.get("name") or "VRM_Humanoid"),
        height=float(p.get("height", 1.65)),
        include_fingers=bool(p.get("include_fingers", True)),
        include_face_bones=bool(p.get("add_look_at", True)),
        spec_version=str(p.get("spec_version") or "1.0"),
        add_default_colliders=bool(p.get("add_colliders", True)),
    )
    arm = res.get("armature") or bpy.data.objects.get(res.get("armature_name", ""))
    _register_alias(context, p.get("alias"), arm)
    cfg = arm.data.angelo_vrm if arm is not None else None
    return make_measured_receipt(
        _KIND, "CREATE_HUMANOID",
        changed=[arm.name] if arm is not None else [],
        measured={
            "armature": arm.name if arm is not None else res.get("armature_name"),
            "handle": _obj_handle(arm),
            "bone_count": int(res.get("bone_count", len(arm.data.bones) if arm else 0)),
            "humanoid_bones": len(vrm_gather._read_user_humanoid(arm)) if arm else 0,
            "colliders": len(cfg.colliders) if cfg is not None else 0,
            "vrma_ready": True,
            "vrm_ready": False,
        },
        elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        next_ops=["IMPORT_VRMA", "EXPORT_VRMA", "AUTO_SETUP"],
    )


def _op_auto_setup(context, scene, operation, t0):
    p = operation.get("parameters") or {}
    arm = _resolve_armature(context, scene, operation, required=True)
    if p.get("spec_version"):
        arm.data.angelo_vrm.spec_version = str(p["spec_version"])
    val = vrm_export.auto_setup_vrm(
        context,
        armature=arm,
        include_arkit_custom=bool(p.get("include_arkit_custom", False)),
        reset=bool(p.get("reset", False)),
    )
    cfg = arm.data.angelo_vrm
    return make_measured_receipt(
        _KIND, "AUTO_SETUP",
        changed=[arm.name],
        measured={
            "armature": arm.name,
            "handle": _obj_handle(arm),
            "bones_mapped": len(vrm_gather._read_user_humanoid(arm)),
            "expressions": len(cfg.expressions),
            "springs": len(cfg.springs),
            "colliders": len(cfg.colliders),
            "verdict": val.get("verdict", "clean"),
            "counts": val.get("counts", {}),
            "findings": _enrich_findings(val.get("findings")),
        },
        elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        next_ops=["VALIDATE", "EXPORT_VRM"],
    )


def _op_set_metadata(context, scene, operation, t0):
    p = operation.get("parameters") or {}
    arm = _resolve_armature(context, scene, operation, required=True)
    cfg = arm.data.angelo_vrm
    updated = []
    field_map = {
        "title": "model_name",
        "version": "version",
        "authors": "authors",
        "copyright_info": "copyright_info",
        "contact_info": "contact_info",
        "references": "references",
        "third_party_licenses": "third_party_licenses",
        "spec_version": "spec_version",
        "avatar_permission": "avatar_permission",
        "commercial_usage": "commercial_usage",
        "modification": "modification",
        "allow_violent": "allow_violent",
        "allow_sexual": "allow_sexual",
        "allow_political_religious": "allow_political_religious",
        "allow_antisocial_hate": "allow_antisocial_hate",
        "allow_redistribution": "allow_redistribution",
        "credit_notation": "credit_notation",
        "other_license_url": "other_license_url",
        "other_permission_url": "other_permission_url",
        "look_at_type": "look_at_type",
    }
    for param_k, attr_k in field_map.items():
        if param_k in p and p[param_k] is not None and hasattr(cfg, attr_k):
            setattr(cfg, attr_k, p[param_k])
            updated.append(param_k)
    if p.get("look_at_offset") is not None:
        vec = p["look_at_offset"]
        cfg.first_person_offset = (float(vec[0]), float(vec[1]), float(vec[2]))
        updated.append("look_at_offset")
    if "thumbnail_image" in p:
        tname = p.get("thumbnail_image")
        if tname:
            img = bpy.data.images.get(str(tname))
            if img is None:
                raise RefusalError(f"thumbnail_image {tname!r} not found in bpy.data.images", code="VALIDATION")
            cfg.thumbnail = img
        else:
            cfg.thumbnail = None
        updated.append("thumbnail_image")
    vrm_export.invalidate_validation_cache(arm.data)
    return make_measured_receipt(
        _KIND, "SET_METADATA",
        changed=[arm.name],
        measured={"armature": arm.name, "handle": _obj_handle(arm), "updated_fields": updated},
        elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        next_ops=["VALIDATE", "EXPORT_VRM"],
    )


def _op_configure_humanoid(context, scene, operation, t0):
    p = operation.get("parameters") or {}
    arm = _resolve_armature(context, scene, operation, required=True)
    cfg = arm.data.angelo_vrm
    bones_map = p.get("bones") or {}
    valid_vrm = set(vrm_spec.HUMANOID_BONE_NAMES)
    arm_bones = set(arm.data.bones.keys())
    applied = {}
    for vrm_name, rig_name in bones_map.items():
        if vrm_name not in valid_vrm:
            raise RefusalError(f"Unknown VRM humanoid bone name: {vrm_name!r}", code="VALIDATION")
        rig_s = str(rig_name or "").strip()
        if rig_s and rig_s not in arm_bones:
            raise RefusalError(f"Bone {rig_s!r} does not exist on armature {arm.name!r}", code="VALIDATION")
        setattr(cfg.humanoid, vrm_name, rig_s)
        applied[vrm_name] = rig_s
    vrm_export.invalidate_validation_cache(arm.data)
    return make_measured_receipt(
        _KIND, "CONFIGURE_HUMANOID",
        changed=[arm.name],
        measured={"armature": arm.name, "updated": applied, "mapped_count": len(vrm_gather._read_user_humanoid(arm))},
        elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        next_ops=["VALIDATE"],
    )


def _op_configure_expression(context, scene, operation, t0):
    p = operation.get("parameters") or {}
    arm = _resolve_armature(context, scene, operation, required=True)
    cfg = arm.data.angelo_vrm
    act = str(p.get("expression_action") or "UPSERT").upper()
    if act == "RESET_PREVIEWS":
        vrm_props.reset_expression_previews(arm.data)
        return make_measured_receipt(
            _KIND, "CONFIGURE_EXPRESSION",
            changed=[arm.name],
            measured={"armature": arm.name, "action": act, "expressions": len(cfg.expressions)},
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )
    ename = str(p.get("expression_name") or "").strip()
    if act == "REMOVE":
        idx = next((i for i, e in enumerate(cfg.expressions) if e.name == ename), -1)
        if idx < 0:
            raise RefusalError(f"Expression {ename!r} not found on {arm.name!r}", code="VALIDATION")
        cfg.expressions[idx].preview_weight = 0.0
        vrm_props.apply_expression_previews(arm.data)
        cfg.expressions.remove(idx)
        vrm_export.invalidate_validation_cache(arm.data)
        return make_measured_receipt(
            _KIND, "CONFIGURE_EXPRESSION",
            changed=[arm.name],
            measured={"armature": arm.name, "action": act, "removed": ename, "expressions": len(cfg.expressions)},
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )
    entry = next((e for e in cfg.expressions if e.name == ename), None)
    if act == "SET_PREVIEW":
        if entry is None:
            raise RefusalError(f"Expression {ename!r} not found on {arm.name!r}", code="VALIDATION")
        entry.preview_weight = max(0.0, min(1.0, float(p.get("preview_weight", 1.0))))
        vrm_props.apply_expression_previews(arm.data)
        return make_measured_receipt(
            _KIND, "CONFIGURE_EXPRESSION",
            changed=[arm.name],
            measured={"armature": arm.name, "action": act, "expression": ename, "preview_weight": float(entry.preview_weight)},
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )
    if entry is None:
        entry = cfg.expressions.add()
        entry.name = ename
    entry.is_custom = ename not in vrm_spec.VRM1_EXPRESSION_PRESETS
    for k in ("is_binary", "override_blink", "override_look_at", "override_mouth"):
        if p.get(k) is not None:
            setattr(entry, k, p[k])
    if p.get("binds") is not None:
        entry.binds.clear()
        for b in p["binds"]:
            bi = entry.binds.add()
            bi.mesh_name = str(b["mesh"])
            bi.shape_key = str(b["shape_key"])
            bi.weight = max(0.0, min(1.0, float(b.get("weight", 1.0))))
    if p.get("preview_weight") is not None:
        entry.preview_weight = max(0.0, min(1.0, float(p["preview_weight"])))
        vrm_props.apply_expression_previews(arm.data)
    vrm_export.invalidate_validation_cache(arm.data)
    return make_measured_receipt(
        _KIND, "CONFIGURE_EXPRESSION",
        changed=[arm.name],
        measured={
            "armature": arm.name, "action": act, "expression": ename,
            "is_custom": bool(entry.is_custom), "binds": len(entry.binds),
        },
        elapsed_ms=(time.perf_counter() - t0) * 1000.0,
    )


def _op_configure_spring(context, scene, operation, t0):
    p = operation.get("parameters") or {}
    arm = _resolve_armature(context, scene, operation, required=True)
    cfg = arm.data.angelo_vrm
    act = str(p.get("spring_action") or "UPSERT_CHAIN").upper()
    arm_bones = set(arm.data.bones.keys())
    if act == "CLEAR_SPRINGS":
        cfg.springs.clear()
        vrm_export.invalidate_validation_cache(arm.data)
        return make_measured_receipt(
            _KIND, "CONFIGURE_SPRING", changed=[arm.name],
            measured={"armature": arm.name, "action": act, "springs": 0},
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )
    if act == "REMOVE_CHAIN":
        sname = str(p.get("spring_name") or "").strip()
        idx = next((i for i, s in enumerate(cfg.springs) if s.name == sname), -1)
        if idx < 0:
            raise RefusalError(f"Spring chain {sname!r} not found on {arm.name!r}", code="VALIDATION")
        cfg.springs.remove(idx)
        vrm_export.invalidate_validation_cache(arm.data)
        return make_measured_receipt(
            _KIND, "CONFIGURE_SPRING", changed=[arm.name],
            measured={"armature": arm.name, "action": act, "removed": sname, "springs": len(cfg.springs)},
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )
    if act == "REMOVE_COLLIDER":
        cname = str(p.get("collider_name") or "").strip()
        idx = next((i for i, c in enumerate(cfg.colliders) if f"{c.bone}:{c.group}" == cname or c.group == cname or c.bone == cname), -1)
        if idx < 0:
            raise RefusalError(f"Collider {cname!r} not found on {arm.name!r}", code="VALIDATION")
        cfg.colliders.remove(idx)
        vrm_export.invalidate_validation_cache(arm.data)
        return make_measured_receipt(
            _KIND, "CONFIGURE_SPRING", changed=[arm.name],
            measured={"armature": arm.name, "action": act, "removed": cname, "colliders": len(cfg.colliders)},
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )
    if act == "UPSERT_COLLIDER":
        bname = str(p.get("bone_name") or "").strip()
        if bname not in arm_bones:
            raise RefusalError(f"Bone {bname!r} does not exist on armature {arm.name!r}", code="VALIDATION")
        grp = str(p.get("group") or p.get("collider_name") or bname).strip()
        col = next((c for c in cfg.colliders if c.bone == bname and c.group == grp), None)
        if col is None:
            col = cfg.colliders.add()
        col.bone = bname
        col.group = grp
        if p.get("shape") is not None:
            col.shape = str(p["shape"]).lower()
        if p.get("radius") is not None:
            col.radius = float(p["radius"])
        if p.get("offset") is not None:
            v = p["offset"]
            col.offset = (float(v[0]), float(v[1]), float(v[2]))
        if p.get("tail") is not None:
            v = p["tail"]
            col.tail = (float(v[0]), float(v[1]), float(v[2]))
        vrm_export.invalidate_validation_cache(arm.data)
        return make_measured_receipt(
            _KIND, "CONFIGURE_SPRING", changed=[arm.name],
            measured={"armature": arm.name, "action": act, "collider": f"{col.bone}:{col.group}", "colliders": len(cfg.colliders)},
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )
    # UPSERT_CHAIN
    root_b = str(p.get("root_bone") or "").strip()
    joints_in = p.get("joints") or []
    if not root_b and joints_in:
        root_b = str(joints_in[0]["bone_name"])
    if root_b not in arm_bones:
        raise RefusalError(f"Root bone {root_b!r} does not exist on armature {arm.name!r}", code="VALIDATION")
    sname = str(p.get("spring_name") or root_b).strip()
    sp = next((s for s in cfg.springs if s.name == sname), None)
    if sp is None:
        sp = cfg.springs.add()
        sp.name = sname
    sp.root_bone = root_b
    sp_map = {
        "center_bone": "center_bone",
        "stiffness": "stiffness",
        "drag": "drag_force",
        "gravity_power": "gravity_power",
        "hit_radius": "hit_radius",
        "collider_groups": "collider_groups",
    }
    for pk, ak in sp_map.items():
        if p.get(pk) is not None:
            setattr(sp, ak, p[pk])
    if p.get("gravity_dir") is not None:
        gd = p["gravity_dir"]
        sp.gravity_dir = (float(gd[0]), float(gd[1]), float(gd[2]))
    if joints_in:
        sp.joints.clear()
        for jd in joints_in:
            jb = str(jd["bone_name"])
            if jb not in arm_bones:
                raise RefusalError(f"Joint bone {jb!r} does not exist on armature {arm.name!r}", code="VALIDATION")
            ji = sp.joints.add()
            ji.bone = jb
            ji.stiffness = float(jd.get("stiffness", sp.stiffness))
            ji.drag_force = float(jd.get("drag", sp.drag_force))
            ji.gravity_power = float(jd.get("gravity_power", sp.gravity_power))
            ji.hit_radius = float(jd.get("hit_radius", sp.hit_radius))
            g = jd.get("gravity_dir")
            ji.gravity_dir = (float(g[0]), float(g[1]), float(g[2])) if g is not None else tuple(sp.gravity_dir)
    vrm_export.invalidate_validation_cache(arm.data)
    return make_measured_receipt(
        _KIND, "CONFIGURE_SPRING", changed=[arm.name],
        measured={"armature": arm.name, "action": act, "spring": sp.name, "joints": len(sp.joints), "springs": len(cfg.springs)},
        elapsed_ms=(time.perf_counter() - t0) * 1000.0,
    )


def _op_configure_mtoon(context, scene, operation, t0):
    p = operation.get("parameters") or {}
    mats = []
    if p.get("material"):
        m = bpy.data.materials.get(str(p["material"]))
        if m is None:
            raise RefusalError(f"Material {p['material']!r} not found", code="VALIDATION")
        mats.append(m)
    elif p.get("target_object"):
        obj = _resolve_obj(context, scene, p["target_object"])
        if obj is None or obj.type != "MESH":
            raise RefusalError(f"target_object {p['target_object']!r} must resolve to a MESH", code="VALIDATION")
        for slot in obj.material_slots:
            if slot.material is not None and slot.material not in mats:
                if bool(p.get("make_single_user", False)) and slot.material.users > 1:
                    slot.material = slot.material.copy()
                mats.append(slot.material)
    else:
        arm = _resolve_armature(context, scene, operation, required=True)
        for mo in _driven_meshes(context, scene, arm, selection_only=False):
            for slot in mo.material_slots:
                if slot.material is not None and slot.material not in mats:
                    if bool(p.get("make_single_user", False)) and slot.material.users > 1:
                        slot.material = slot.material.copy()
                    mats.append(slot.material)
    if not mats:
        raise RefusalError("No materials found to configure as VRM MToon", code="VALIDATION")
    updated = []
    for mat in mats:
        if getattr(mat, "library", None) is not None or getattr(mat, "override_library", None) is not None:
            raise RefusalError(f"Material {mat.name!r} is linked or library-overridden", code="READ_ONLY")
        mc = mat.angelo_vrm_mtoon
        was_custom = bool(mc.use_custom)
        mc.use_custom = True
        mc.enabled = True
        if p.get("base_color_factor") is not None:
            c = p["base_color_factor"]
            mc.base_color_factor = (float(c[0]), float(c[1]), float(c[2]), float(c[3]) if len(c) > 3 else 1.0)
        if p.get("shade_color") is not None:
            c = p["shade_color"]
            mc.shade_color = (float(c[0]), float(c[1]), float(c[2]))
        if p.get("double_sided") is not None:
            mc.double_sided = "TRUE" if bool(p["double_sided"]) else "FALSE"
        scalar_map = {
            "shading_shift": "shading_shift",
            "shading_toony": "shading_toony",
            "gi_equalization": "gi_equalization",
            "alpha_mode": "alpha_mode",
            "alpha_cutoff": "alpha_cutoff",
            "emissive_strength": "emissive_strength",
            "rim_fresnel": "rim_fresnel_power",
            "rim_lift": "rim_lift",
            "rim_mix": "rim_lighting_mix",
            "outline_mode": "outline_mode",
            "outline_width": "outline_width",
            "outline_lighting_mix": "outline_lighting_mix",
            "shade_uses_base_tex": "shade_uses_base_tex",
            "uv_anim_scroll_x": "uv_anim_scroll_x",
            "uv_anim_scroll_y": "uv_anim_scroll_y",
            "uv_anim_rotation": "uv_anim_rotation",
        }
        for pk, ak in scalar_map.items():
            if p.get(pk) is not None:
                setattr(mc, ak, p[pk])
        for ck in ("emissive_color", "rim_color", "outline_color"):
            if p.get(ck) is not None:
                c = p[ck]
                setattr(mc, ck, (float(c[0]), float(c[1]), float(c[2])))
        if not was_custom or bool(p.get("rebuild_nodes", False)):
            vrm_materials.build_mtoon_viewport_material(mat)
        else:
            vrm_materials.sync_mtoon_viewport_material(mat)
        updated.append(mat.name)
    return make_measured_receipt(
        _KIND, "CONFIGURE_MTOON",
        changed=updated,
        measured={"materials": updated, "count": len(updated)},
        elapsed_ms=(time.perf_counter() - t0) * 1000.0,
    )


def _op_bake_springs(context, scene, operation, t0):
    p = operation.get("parameters") or {}
    arm = _resolve_armature(context, scene, operation, required=True)
    f0 = int(p["frame_start"]) if p.get("frame_start") is not None else int(scene.frame_start)
    f1 = int(p["frame_end"]) if p.get("frame_end") is not None else int(scene.frame_end)
    bake_mode = str(p.get("bake_mode") or "REPLACE_RANGE").upper()
    if bool(p.get("dry_run", False)):
        cfg = arm.data.angelo_vrm
        ordered, _bcfg, _ccfg, skipped_h = vrm_spring_bake.resolve_spring_bones(arm)
        return make_measured_receipt(
            _KIND, "BAKE_SPRINGS",
            measured={
                "dry_run": True,
                "armature": arm.name,
                "frame_start": f0,
                "frame_end": f1,
                "bake_mode": bake_mode,
                "spring_chains": len(cfg.springs),
                "spring_bones": len(ordered),
                "skipped_humanoid_bones": skipped_h,
                "colliders": len(cfg.colliders),
            },
            scene_changed=False, undo_steps=0,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )
    substeps = max(1, int(p.get("substeps", 2)))
    fps = float(scene.render.fps) / max(1e-6, float(scene.render.fps_base))
    res = vrm_spring_bake.bake_vrm_springs(
        scene,
        arm,
        frame_start=f0,
        frame_end=f1,
        substep_hz=max(60.0, fps * substeps),
        bake_mode=bake_mode,
    )
    return make_measured_receipt(
        _KIND, "BAKE_SPRINGS",
        changed=[arm.name],
        measured=dict(res, armature=arm.name),
        warnings=list(res.get("warnings") or ()),
        elapsed_ms=(time.perf_counter() - t0) * 1000.0,
    )


def _op_import_vrm(context, scene, operation, t0):
    p = operation.get("parameters") or {}
    safe_path = require_read_path(p["filepath"], forbid_symlinks=True)
    scan_referenced_uris(safe_path, "VRM")
    res = vrm_sandbox.import_vrm_file(
        str(safe_path),
        context=context,
        build_mtoon_shaders=bool(p.get("apply_mtoon", True)),
    )
    arm_name = res.get("armature")
    arm = bpy.data.objects.get(arm_name) if arm_name else None
    if bool(p.get("auto_setup", False)) and arm is not None:
        vrm_export.auto_setup_vrm(context, armature=arm, reset=False)
    _register_alias(context, p.get("alias"), arm)
    measured = dict(res)
    if arm is not None:
        measured["handle"] = _obj_handle(arm)
    return make_measured_receipt(
        _KIND, "IMPORT_VRM",
        changed=[n for n in ([arm_name] + list(res.get("meshes") or ())) if n],
        measured=measured,
        warnings=list(res.get("warnings") or ()),
        elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        next_ops=["INSPECT", "VALIDATE", "IMPORT_VRMA", "EXPORT_VRM"],
    )


def _op_import_vrma(context, scene, operation, t0):
    p = operation.get("parameters") or {}
    arm = _resolve_armature(context, scene, operation, required=False)
    safe_path = require_read_path(p["filepath"], forbid_symlinks=True)
    scan_referenced_uris(safe_path, "VRMA")
    res = vrm_vrma_import.import_vrma_file(
        str(safe_path),
        context=context,
        armature=arm,
        frame_start=int(p["frame_start"]) if p.get("frame_start") is not None else int(scene.frame_start),
        apply_expressions=bool(p.get("apply_expressions", True)),
        apply_look_at=bool(p.get("apply_look_at", True)),
        action_mode=str(p.get("action_mode") or "STASH").upper(),
    )
    target_arm = bpy.data.objects.get(res.get("armature", "")) or arm
    return make_measured_receipt(
        _KIND, "IMPORT_VRMA",
        changed=[target_arm.name] if target_arm is not None else [],
        measured=dict(res, handle=_obj_handle(target_arm)),
        warnings=list(res.get("warnings") or ()),
        elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        next_ops=["BAKE_SPRINGS", "EXPORT_VRMA"],
    )


def _op_export_vrm(context, scene, operation, t0):
    p = operation.get("parameters") or {}
    arm = _resolve_armature(context, scene, operation, required=True)
    spec_ver = p.get("spec_version") or getattr(arm.data.angelo_vrm, "spec_version", "1.0")
    sel_only = bool(p.get("selection_only", False))
    if bool(p.get("dry_run", False)):
        rep = vrm_export.validate_vrm(context, armature=arm, spec_version=spec_ver, selection_only=sel_only)
        return make_measured_receipt(
            _KIND, "EXPORT_VRM",
            measured={
                "dry_run": True,
                "armature": arm.name,
                "spec_version": spec_ver,
                "verdict": rep.get("verdict"),
                "counts": rep.get("counts"),
                "findings": _enrich_findings(rep.get("findings")),
            },
            scene_changed=False, undo_steps=0,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )
    safe_path = require_write_path(p["filepath"], forbid_symlinks=True)
    rep = vrm_export.export_vrm(
        _resolve_window(context), str(safe_path), armature=arm, spec_version=spec_ver, selection_only=sel_only,
        normalize_bones=bool(p.get("normalize_bones", True)) if p.get("normalize_bones") is not None else True,
        bake_pose=bool(p.get("bake_pose", False)) if p.get("bake_pose") is not None else False,
        export_mtoon=bool(p.get("export_mtoon", True)) if p.get("export_mtoon") is not None else True,
        export_springs=bool(p.get("export_springs", True)) if p.get("export_springs") is not None else True,
    )
    return make_measured_receipt(
        _KIND, "EXPORT_VRM",
        artifacts=[str(safe_path)],
        external_effects=[f"write_file:{safe_path}"],
        scene_changed=False, undo_steps=0,
        measured={
            "armature": arm.name,
            "path": str(safe_path),
            "spec_version": spec_ver,
            "bytes": rep.get("bytes", 0),
            "artifact_sha256": rep.get("artifact_sha256"),
            "verified": rep.get("verified"),
            "verdict": rep.get("verdict"),
            "preflight_counts": (rep.get("preflight") or {}).get("counts"),
            "readback_counts": (rep.get("readback") or {}).get("counts"),
            "findings": _enrich_findings(
                list((rep.get("preflight") or {}).get("findings") or ())
                + list((rep.get("readback") or {}).get("findings") or ())
            ),
        },
        elapsed_ms=(time.perf_counter() - t0) * 1000.0,
    )


def _op_export_vrma(context, scene, operation, t0):
    p = operation.get("parameters") or {}
    arm = _resolve_armature(context, scene, operation, required=True)
    act = None
    if p.get("action"):
        act = bpy.data.actions.get(str(p["action"]))
        if act is None:
            raise RefusalError(f"Action {p['action']!r} not found", code="VALIDATION")
    if bool(p.get("dry_run", False)):
        hmap = vrm_gather._read_user_humanoid(arm)
        missing_req = [b for b in vrm_spec.required_humanoid_bones("1.0") if b not in hmap]
        return make_measured_receipt(
            _KIND, "EXPORT_VRMA",
            measured={
                "dry_run": True,
                "armature": arm.name,
                "action": act.name if act else (arm.animation_data.action.name if (arm.animation_data and arm.animation_data.action) else None),
                "vrma_ready": len(missing_req) == 0,
                "missing_required_bones": missing_req,
            },
            scene_changed=False, undo_steps=0,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )
    safe_path = require_write_path(p["filepath"], forbid_symlinks=True)
    prev_act = arm.animation_data.action if arm.animation_data else None
    try:
        if act is not None:
            if arm.animation_data is None:
                arm.animation_data_create()
            arm.animation_data.action = act
        rep = vrm_export.export_vrma(
            _resolve_window(context),
            str(safe_path),
            armature=arm,
            frame_start=p.get("frame_start"),
            frame_end=p.get("frame_end"),
            export_expressions=bool(p.get("export_expressions", True)) if p.get("export_expressions") is not None else True,
            export_look_at=bool(p.get("export_look_at", True)) if p.get("export_look_at") is not None else True,
        )
    finally:
        if act is not None and arm.animation_data is not None:
            arm.animation_data.action = prev_act
    return make_measured_receipt(
        _KIND, "EXPORT_VRMA",
        artifacts=[str(safe_path)],
        external_effects=[f"write_file:{safe_path}"],
        scene_changed=False, undo_steps=0,
        measured={
            "armature": arm.name,
            "path": str(safe_path),
            "bytes": rep.get("bytes", 0),
            "artifact_sha256": rep.get("artifact_sha256"),
            "verified": rep.get("verified"),
            "verdict": rep.get("verdict"),
            "stats": rep.get("stats", {}),
            "findings": _enrich_findings(list((rep.get("readback") or {}).get("findings") or ())),
        },
        elapsed_ms=(time.perf_counter() - t0) * 1000.0,
    )


_DISPATCH = {
    "INSPECT": _op_inspect,
    "VALIDATE": _op_validate,
    "CREATE_HUMANOID": _op_create_humanoid,
    "AUTO_SETUP": _op_auto_setup,
    "SET_METADATA": _op_set_metadata,
    "CONFIGURE_HUMANOID": _op_configure_humanoid,
    "CONFIGURE_EXPRESSION": _op_configure_expression,
    "CONFIGURE_SPRING": _op_configure_spring,
    "CONFIGURE_MTOON": _op_configure_mtoon,
    "BAKE_SPRINGS": _op_bake_springs,
    "IMPORT_VRM": _op_import_vrm,
    "IMPORT_VRMA": _op_import_vrma,
    "EXPORT_VRM": _op_export_vrm,
    "EXPORT_VRMA": _op_export_vrma,
}


def apply_vrm_studio_ops(context, operation):
    """Execute ``vrm_studio_ops`` live inside Blender 5.3."""
    t0 = time.perf_counter()
    p = operation.get("parameters") or {}
    op = str(p.get("operation") or "").upper()
    fn = _DISPATCH.get(op)
    if fn is None:
        return make_error_receipt(_KIND, "UNSUPPORTED_OP", f"Unknown vrm_studio_ops operation {op!r}", field="operation")
    scene = getattr(context, "scene", None) or bpy.context.scene
    try:
        return fn(context, scene, operation, t0)
    except RefusalError as err:
        return make_error_receipt(_KIND, err.code, str(err))
    except (ValueError, RuntimeError, OSError) as err:
        return make_error_receipt(_KIND, "VALIDATION", str(err))
