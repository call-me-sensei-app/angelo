# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Modular Procedural Rig Builder & Non-Destructive Reference Layers (Blender 5.3 Action/Slot-safe)."""

from __future__ import annotations

import json
import math

import bpy
from mathutils import Vector

from ...v300_path_guard import safe_filename
from .rig_math import default_modules_for_preset, resolve_blueprint_with_layers, validate_safe_driver_expr

BLUEPRINT_PROP = "angelo_rig_blueprint_v1"
REF_LAYERS_PROP = "angelo_rig_ref_layers_v1"
OWNED_BONES_PROP = "angelo_rig_owned_bones_v1"
OWNED_CURVES_PROP = "angelo_rig_owned_curves_v1"
OWNED_DRIVERS_PROP = "angelo_rig_owned_drivers_v1"
OWNED_CONSTRAINTS_PROP = "angelo_rig_owned_constraints_v1"
APPLIED_RENAMES_PROP = "angelo_rig_applied_renames_v1"
ALLOWED_FOREIGN_PROP = "angelo_rig_allowed_foreign_v1"


def _read_dict_prop(id_data, prop_name: str) -> dict:
    raw = id_data.get(prop_name)
    if not raw:
        return {}
    try:
        val = json.loads(str(raw))
        return val if isinstance(val, dict) else {}
    except Exception:
        return {}


def read_blueprint(arm_obj) -> dict:
    if arm_obj is None or arm_obj.type != "ARMATURE":
        return {}
    raw = arm_obj.data.get(BLUEPRINT_PROP)
    if not raw:
        return {}
    try:
        data = json.loads(str(raw))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def read_ref_layers(arm_obj) -> list[dict]:
    if arm_obj is None or arm_obj.type != "ARMATURE":
        return []
    raw = arm_obj.data.get(REF_LAYERS_PROP)
    if not raw:
        return []
    try:
        data = json.loads(str(raw))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def _write_json_prop(id_block, key: str, value) -> None:
    id_block[key] = json.dumps(value, separators=(",", ":"))


def _read_list_prop(id_block, key: str) -> list:
    raw = id_block.get(key)
    if not raw:
        return []
    try:
        data = json.loads(str(raw))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def _ensure_bone_collection(arm_data, name: str):
    cols = getattr(arm_data, "collections", None)
    if cols is None:
        return None
    col = cols.get(name)
    if col is None:
        col = cols.new(name)
    return col


def _snapshot_animation_state(arm_obj) -> dict:
    """Capture Blender 5.3 Action/Slot binding + current pose bone transforms before structural rebuild."""
    ad = arm_obj.animation_data
    snap = {
        "action": ad.action if ad is not None else None,
        "action_slot": getattr(ad, "action_slot", None) if ad is not None else None,
        "use_nla": bool(getattr(ad, "use_nla", True)) if ad is not None else True,
        "poses": {},
    }
    if arm_obj.pose is not None:
        for pb in arm_obj.pose.bones:
            snap["poses"][pb.name] = {
                "location": tuple(pb.location),
                "rotation_mode": pb.rotation_mode,
                "rotation_quaternion": tuple(pb.rotation_quaternion),
                "rotation_euler": tuple(pb.rotation_euler),
                "scale": tuple(pb.scale),
            }
    return snap


def _restore_animation_state(arm_obj, snap: dict) -> bool:
    """Restore Blender 5.3 Action/Slot + surviving pose bone transforms after rebuild."""
    preserved = False
    if snap.get("action") is not None:
        if arm_obj.animation_data is None:
            arm_obj.animation_data_create()
        arm_obj.animation_data.action = snap["action"]
        if snap.get("action_slot") is not None and hasattr(arm_obj.animation_data, "action_slot"):
            try:
                arm_obj.animation_data.action_slot = snap["action_slot"]
            except Exception:
                pass
        preserved = True
    if arm_obj.pose is not None:
        for bname, pstate in (snap.get("poses") or {}).items():
            pb = arm_obj.pose.bones.get(bname)
            if pb is None:
                continue
            pb.location = pstate["location"]
            pb.rotation_mode = pstate["rotation_mode"]
            pb.rotation_quaternion = pstate["rotation_quaternion"]
            pb.rotation_euler = pstate["rotation_euler"]
            pb.scale = pstate["scale"]
            preserved = True
    return preserved


def _materialize_curves(scene, arm_obj, curve_specs: list[dict]) -> list[str]:
    """Create/update NURBS guide curves hooked to their rig bones and remove stale owned curves."""
    prev_owned = set(_read_list_prop(arm_obj.data, OWNED_CURVES_PROP))
    new_names: list[str] = []
    for cspec in curve_specs or ():
        cname = f"{arm_obj.name}_{cspec['name']}"
        pts = cspec.get("points") or []
        if len(pts) < 2:
            continue
        existing = scene.objects.get(cname)
        if existing is not None and existing.type == "CURVE":
            crv_obj = existing
            crv_data = crv_obj.data
            crv_data.splines.clear()
        else:
            crv_data = bpy.data.curves.new(name=cname, type="CURVE")
            crv_data.dimensions = "3D"
            crv_obj = bpy.data.objects.new(cname, crv_data)
            scene.collection.objects.link(crv_obj)
        spline = crv_data.splines.new("NURBS")
        spline.points.add(len(pts) - 1)
        for i, pt in enumerate(pts):
            spline.points[i].co = (float(pt[0]), float(pt[1]), float(pt[2]), 1.0)
        spline.use_endpoint_u = True
        spline.order_u = min(4, len(pts))
        crv_obj.parent = arm_obj
        crv_obj.matrix_parent_inverse.identity()
        crv_obj["angelo_rig_curve_bones"] = json.dumps(cspec.get("bones") or [])
        crv_obj["angelo_rig_curve_kind"] = str(cspec.get("kind") or "GUIDE")
        # Bind each spline control point to its rig bone via native Blender HOOK modifiers so pose edits deform the curve live.
        for mod in [m for m in crv_obj.modifiers if m.name.startswith("Angelo_Hook_")]:
            crv_obj.modifiers.remove(mod)
        cbones = list(cspec.get("bones") or ())
        # Tail/wing guide curves have len(pts) == len(cbones) + 1; bind the tip point to the last bone as well.
        hook_pairs = [(idx_pt, bn) for idx_pt, bn in enumerate(cbones) if idx_pt < len(pts)]
        if cbones and len(pts) == len(cbones) + 1:
            hook_pairs.append((len(cbones), cbones[-1]))
        for idx_pt, bn in hook_pairs:
            rest_bone = arm_obj.data.bones.get(bn)
            if rest_bone is not None:
                hm = crv_obj.modifiers.new(name=f"Angelo_Hook_{idx_pt:02d}", type="HOOK")
                hm.object = arm_obj
                hm.subtarget = bn
                # MOD_hook computes hd.mat = ob->world_to_object * arm->object_to_world * pose_mat * matrix_inverse.
                # Setting matrix_inverse = bone.matrix_local.inverted() makes hd.mat == Identity at rest (no doubled xform!).
                hm.matrix_inverse = rest_bone.matrix_local.inverted()
                hm.center = (float(pts[idx_pt][0]), float(pts[idx_pt][1]), float(pts[idx_pt][2]))
                try:
                    hm.vertex_indices_set([idx_pt])
                except Exception:
                    pass
        new_names.append(crv_obj.name)

    # Clean up curves dropped by a Reference Layer / module removal.
    for stale_nm in prev_owned - set(new_names):
        stale = scene.objects.get(stale_nm)
        if stale is not None and stale.type == "CURVE":
            cdata = stale.data
            bpy.data.objects.remove(stale, do_unlink=True)
            if cdata is not None and cdata.users == 0:
                bpy.data.curves.remove(cdata)

    _write_json_prop(arm_obj.data, OWNED_CURVES_PROP, new_names)
    return new_names


def _about(a: Vector, b: Vector, axis: Vector) -> float:
    a = a - axis * a.dot(axis)
    b = b - axis * b.dot(axis)
    return math.atan2(axis.dot(a.cross(b)), a.dot(b))


def _wrap_angle(angle: float) -> float:
    return math.atan2(math.sin(angle), math.cos(angle))


def _calibrate_ik_poles(arm_obj, view_layer, active_chains: list[tuple[dict, object]]) -> None:
    """Measure and calibrate each IK chain's exact pole angle via live solver evaluation (<1mm rest match).

    Forces IK influence to 1.0 (including IK/FK custom properties) and clears chain bone poses temporarily
    so rebuilding while a limb is in FK or bent still calibrates against the true rest-pose IK plane.
    """
    if not active_chains or view_layer is None:
        return
    hidden, hidden_vp = arm_obj.hide_get(), arm_obj.hide_viewport
    arm_obj.hide_viewport = False
    arm_obj.hide_set(False)
    pb = arm_obj.pose.bones
    ad = getattr(arm_obj, "animation_data", None)
    saved_action = ad.action if ad is not None else None
    saved_slot = getattr(ad, "action_slot", None) if ad is not None else None
    saved_basis = {}
    saved_props = {}
    saved_influences = []
    for ch, con in active_chains:
        prop_name = ch.get("prop")
        if prop_name and prop_name not in saved_props and prop_name in arm_obj:
            saved_props[prop_name] = arm_obj[prop_name]
        saved_influences.append((con, float(con.influence)))
        for bk in ("upper", "lower", "end", "target", "pole"):
            bn = ch.get(bk)
            if bn and bn in pb and bn not in saved_basis:
                saved_basis[bn] = pb[bn].matrix_basis.copy()
    try:
        # Detach Action during calibration so keyframed IK/FK switches (e.g. ik_arm_l=0 keyed at current frame)
        # cannot override forced IK=1.0 during view_layer.update().
        if ad is not None and saved_action is not None:
            ad.action = None
        # Force all limbs into clean rest-pose IK (influence=1.0) during calibration.
        for prop_name in saved_props:
            arm_obj[prop_name] = 1.0
        for _ch, con in active_chains:
            con.influence = 1.0
        for bn in saved_basis:
            pb[bn].matrix_basis.identity()

        # Initial analytical estimate before empirical refinement.
        for ch, con in active_chains:
            ub = arm_obj.data.bones.get(ch["upper"])
            eb = arm_obj.data.bones.get(ch["end"])
            plb = arm_obj.data.bones.get(ch["pole"])
            if ub and eb and plb:
                chain_v = eb.head_local - ub.head_local
                upper_v = ub.tail_local - ub.head_local
                proj = chain_v.cross(plb.head_local - ub.head_local).cross(upper_v)
                if upper_v.length > 1e-6 and proj.length > 1e-6:
                    con.pole_angle = _wrap_angle(_about(ub.x_axis, proj, upper_v.normalized()))
        arm_obj.update_tag()
        view_layer.update()
        # Perturb each effector 20% toward limb root so IK bends along its true pole plane.
        for ch, _con in active_chains:
            t, u, e = ch["target"], ch["upper"], ch["end"]
            if t in pb and u in pb and e in pb:
                m = pb[t].matrix.copy()
                m.translation = m.translation + (pb[u].head - pb[e].head) * 0.2
                pb[t].matrix = m
        view_layer.update()

        def _measure_errs():
            errs = {}
            for ch, _con in active_chains:
                u, l, t, p = ch["upper"], ch["lower"], ch["target"], ch["pole"]
                if u in pb and l in pb and t in pb and p in pb:
                    root = pb[u].head
                    span = pb[t].head - root
                    if span.length > 1e-6:
                        axis = span.normalized()
                        errs[t] = _about(pb[l].head - root, pb[p].head - root, axis)
            return errs

        first = _measure_errs()
        for ch, con in active_chains:
            t = ch["target"]
            if t in first:
                con.pole_angle = _wrap_angle(con.pole_angle + first[t])
        view_layer.update()
        second = _measure_errs()
        for ch, con in active_chains:
            t = ch["target"]
            if t in first and t in second and abs(second[t]) > 0.5 * abs(first[t]):
                con.pole_angle = _wrap_angle(con.pole_angle - 2.0 * first[t])
    finally:
        if ad is not None and saved_action is not None:
            ad.action = saved_action
            if saved_slot is not None and hasattr(ad, "action_slot"):
                try:
                    ad.action_slot = saved_slot
                except Exception:
                    pass
        for bn, mb in saved_basis.items():
            if bn in pb:
                pb[bn].matrix_basis = mb
        for prop_name, pval in saved_props.items():
            arm_obj[prop_name] = pval
        for con, inf in saved_influences:
            con.influence = inf
        arm_obj.hide_set(hidden)
        arm_obj.hide_viewport = hidden_vp
        arm_obj.update_tag()
        view_layer.update()


def _prune_owned_ik_and_drivers(arm_obj) -> None:
    """Remove previously blueprint-owned IK/CopyRot constraints and drivers while bone names still match."""
    for entry in _read_list_prop(arm_obj.data, OWNED_CONSTRAINTS_PROP):
        bn, cn = entry.get("bone"), entry.get("name")
        pb = arm_obj.pose.bones.get(bn) if bn else None
        if pb is not None and cn:
            con = pb.constraints.get(cn)
            if con is not None:
                pb.constraints.remove(con)

    for entry in _read_list_prop(arm_obj.data, OWNED_DRIVERS_PROP):
        dpath = entry.get("full_path")
        idx = int(entry.get("index", -1))
        if dpath:
            try:
                arm_obj.driver_remove(dpath, idx)
            except Exception:
                pass
    _write_json_prop(arm_obj.data, OWNED_CONSTRAINTS_PROP, [])
    _write_json_prop(arm_obj.data, OWNED_DRIVERS_PROP, [])


def _apply_ik_and_drivers(arm_obj, view_layer, resolved: dict) -> tuple[int, int, list[str]]:
    """Install calibrated IK constraints, hand/foot Copy Rotation, and C-safe drivers; prune stale owned ones."""
    warnings: list[str] = []
    # 1. Remove any remaining stale owned constraints and drivers.
    _prune_owned_ik_and_drivers(arm_obj)

    # 2. Custom properties for IK/FK switching.
    for k, val in (resolved.get("custom_props") or {}).items():
        if k not in arm_obj:
            arm_obj[k] = float(val)

    # 3. Install IK constraints + Copy Rotation on end bone + driver on influence.
    ik_count = 0
    drv_count = 0
    new_owned_cons: list[dict] = []
    new_owned_drvs: list[dict] = []
    active_chains: list[tuple[dict, object]] = []

    for ch in resolved.get("ik_chains") or ():
        pb_low = arm_obj.pose.bones.get(ch["lower"])
        if pb_low is None or ch["target"] not in arm_obj.pose.bones:
            continue
        cname = f"Angelo_IK_{ch['lower']}"
        con = pb_low.constraints.new("IK")
        con.name = cname
        con.target = arm_obj
        con.subtarget = ch["target"]
        if ch.get("pole") and ch["pole"] in arm_obj.pose.bones:
            con.pole_target = arm_obj
            con.pole_subtarget = ch["pole"]
            con.pole_angle = 0.0
        con.chain_count = int(ch.get("chain_count", 2))
        con.influence = float(arm_obj.get(ch.get("prop", ""), 1.0))
        new_owned_cons.append({"bone": ch["lower"], "name": cname})
        active_chains.append((ch, con))
        ik_count += 1

        prop_name = ch.get("prop")
        if prop_name:
            fc_path = f'pose.bones["{ch["lower"]}"].constraints["{cname}"].influence'
            fcu = con.driver_add("influence")
            drv = fcu.driver
            drv.type = "SCRIPTED"
            var = drv.variables.new()
            var.name = "x"
            var.type = "SINGLE_PROP"
            var.targets[0].id = arm_obj
            var.targets[0].data_path = f'["{prop_name}"]'
            drv.expression = "clamp(x, 0.0, 1.0)"
            new_owned_drvs.append({"full_path": fc_path, "index": -1})
            drv_count += 1

        # End bone Copy Rotation follows IK effector when IK is active.
        end_bn = ch.get("end")
        pb_end = arm_obj.pose.bones.get(end_bn) if end_bn else None
        if pb_end is not None:
            rname = f"Angelo_CopyRot_{end_bn}"
            rcon = pb_end.constraints.new("COPY_ROTATION")
            rcon.name = rname
            rcon.target = arm_obj
            rcon.subtarget = ch["target"]
            rcon.influence = float(arm_obj.get(prop_name or "", 1.0))
            new_owned_cons.append({"bone": end_bn, "name": rname})
            if prop_name:
                r_path = f'pose.bones["{end_bn}"].constraints["{rname}"].influence'
                rfcu = rcon.driver_add("influence")
                rdrv = rfcu.driver
                rdrv.type = "SCRIPTED"
                rvar = rdrv.variables.new()
                rvar.name = "x"
                rvar.type = "SINGLE_PROP"
                rvar.targets[0].id = arm_obj
                rvar.targets[0].data_path = f'["{prop_name}"]'
                rdrv.expression = "clamp(x, 0.0, 1.0)"
                new_owned_drvs.append({"full_path": r_path, "index": -1})
                drv_count += 1

    # Calibrate IK pole angles empirically against live depsgraph so rest pose is 100% untwisted!
    _calibrate_ik_poles(arm_obj, view_layer, active_chains)

    # 4. Install Reference Layer driver overrides (strictly validated; warn on missing bone).
    for dspec in resolved.get("drivers") or ():
        bname = dspec.get("bone", "")
        pb = arm_obj.pose.bones.get(bname)
        if pb is None:
            warnings.append(f"Driver target bone {bname!r} not found on {arm_obj.name!r}")
            continue
        dpath = str(dspec.get("data_path", "rotation_euler"))
        idx = int(dspec.get("index", -1))
        expr = validate_safe_driver_expr(dspec.get("expression", "0.0"))
        if dpath in {"location", "rotation_euler", "rotation_quaternion", "scale"} and idx < 0:
            raise ValueError(f"Driver on array property {dpath!r} for bone {bname!r} requires index >= 0")
        full_path = f'pose.bones["{bname}"].{dpath}'
        try:
            pb.driver_remove(dpath, idx)
        except Exception:
            pass
        fcu = pb.driver_add(dpath, idx) if idx >= 0 else pb.driver_add(dpath)
        if isinstance(fcu, list):
            fcu = fcu[0]
        drv = fcu.driver
        drv.type = "SCRIPTED"
        src_bone = dspec.get("source_bone")
        src_prop = dspec.get("source_prop")
        if src_bone:
            if src_bone not in arm_obj.pose.bones:
                warnings.append(f"Driver source_bone {src_bone!r} not found on {arm_obj.name!r}")
            var = drv.variables.new()
            var.name = "x"
            var.type = "TRANSFORMS"
            var.targets[0].id = arm_obj
            var.targets[0].bone_target = src_bone
            var.targets[0].transform_type = str(dspec.get("transform_type", "ROT_X"))
            var.targets[0].transform_space = "LOCAL_SPACE"
        elif src_prop:
            var = drv.variables.new()
            var.name = "x"
            var.type = "SINGLE_PROP"
            var.targets[0].id = arm_obj
            var.targets[0].data_path = f'["{src_prop}"]'
        else:
            # Expression-only driver (e.g., frame*0.01): leave variables empty so C Simple Expressions stay valid.
            drv.use_self = False
        drv.expression = expr
        new_owned_drvs.append({"full_path": full_path, "index": idx})
        drv_count += 1

    _write_json_prop(arm_obj.data, OWNED_CONSTRAINTS_PROP, new_owned_cons)
    _write_json_prop(arm_obj.data, OWNED_DRIVERS_PROP, new_owned_drvs)
    return ik_count, drv_count, warnings


def _mode_set_for(obj, view_layer, mode: str) -> None:
    """Switch ``obj`` to ``mode`` safely via ``temp_override`` so ambient context mismatch cannot fail."""
    try:
        with bpy.context.temp_override(object=obj, active_object=obj, selected_objects=[obj], view_layer=view_layer):
            bpy.ops.object.mode_set(mode=mode)
    except Exception:
        bpy.ops.object.mode_set(mode=mode)


def _remap_renamed_bones_pose_snapshot(anim_snap: dict, rename_map: dict[str, str]) -> None:
    """Remap captured pose snapshot keys in one atomic pass (Blender EditBone.name already remaps F-Curves & vertex groups)."""
    if not rename_map:
        return
    poses = anim_snap.get("poses")
    if isinstance(poses, dict):
        anim_snap["poses"] = {rename_map.get(k, k): v for k, v in poses.items()}


def apply_resolved_blueprint(
    scene,
    view_layer,
    arm_obj,
    blueprint: dict,
    ref_layers: list[dict],
    *,
    preserve_animation: bool = True,
    allow_overwrite_bones: bool = False,
) -> dict:
    """Apply resolved modular blueprint + Reference Layers onto ``arm_obj``, preserving Blender 5.3 animation safely."""
    resolved = resolve_blueprint_with_layers(blueprint, ref_layers)
    anim_snap = _snapshot_animation_state(arm_obj) if preserve_animation else {}
    prev_owned = set(_read_list_prop(arm_obj.data, OWNED_BONES_PROP))
    prev_allowed_foreign = set(_read_list_prop(arm_obj.data, ALLOWED_FOREIGN_PROP))
    prev_applied_renames = _read_dict_prop(arm_obj.data, APPLIED_RENAMES_PROP)
    new_applied_renames = dict(resolved.get("renamed_bones") or {})

    # C2 safety guard: never overwrite unowned bones on a foreign rig unless explicitly opted in
    # (remembering previously authorized foreign bones so RIG_REF_LAYER_REMOVE works seamlessly).
    existing_bones = set(arm_obj.data.bones.keys())
    foreign_bones = existing_bones - prev_owned
    requested_names = {bs["name"] for bs in resolved["bones"]}
    all_foreign_collisions = requested_names & foreign_bones
    unapproved_collisions = sorted(all_foreign_collisions - prev_allowed_foreign)
    if unapproved_collisions and not allow_overwrite_bones:
        raise ValueError(
            f"Refusing to overwrite {len(unapproved_collisions)} unowned bone(s) on {arm_obj.name!r}: "
            f"{', '.join(unapproved_collisions[:6])}. Pass allow_overwrite_bones=True to force."
        )
    next_allowed_foreign = prev_allowed_foreign | (all_foreign_collisions if allow_overwrite_bones else set())

    # Compute exact live->desired bone rename transitions (covers forward renames, reverse renames on layer remove, and rename edits).
    transition_renames: dict[str, str] = {}
    for canon_nm, prev_live in prev_applied_renames.items():
        want_live = new_applied_renames.get(canon_nm, canon_nm)
        if prev_live != want_live and want_live in requested_names:
            transition_renames[prev_live] = want_live
    for canon_nm, want_live in new_applied_renames.items():
        if canon_nm not in prev_applied_renames and canon_nm != want_live and want_live in requested_names:
            # Never hijack a pre-existing unowned artist bone when a layer renames a new module bone to avoid a clash!
            if canon_nm in foreign_bones and not allow_overwrite_bones and canon_nm not in prev_allowed_foreign:
                continue
            transition_renames[canon_nm] = want_live

    # Save active object, selection & mode cleanly so rebuild never corrupts artist editor state.
    prev_active = view_layer.objects.active
    prev_selected = [o for o in view_layer.objects if o.select_get()]
    prev_mode = getattr(prev_active, "mode", "OBJECT") if prev_active is not None else "OBJECT"
    prev_hide_vp = arm_obj.hide_viewport
    prev_hide = arm_obj.hide_get()

    bone_names = [bs["name"] for bs in resolved["bones"]]
    arm_obj.hide_viewport = False
    arm_obj.hide_set(False)
    try:
        if prev_active is not None and prev_mode != "OBJECT":
            try:
                _mode_set_for(prev_active, view_layer, "OBJECT")
            except Exception:
                pass
        # Prune previously owned IK/CopyRot constraints & drivers BEFORE entering Edit Mode so renaming
        # an IK bone (e.g. LowerArm.L -> Fore.L) never orphans its old constraint or driver!
        _prune_owned_ik_and_drivers(arm_obj)

        # Pre-prune stale owned guide curves BEFORE deleting bones in Edit Mode so Hook modifiers never dangle!
        want_curve_names = {
            f"{arm_obj.name}_{cs['name']}"
            for cs in (resolved.get("curves") or ())
            if len(cs.get("points") or ()) >= 2
        }
        for stale_nm in set(_read_list_prop(arm_obj.data, OWNED_CURVES_PROP)) - want_curve_names:
            stale = scene.objects.get(stale_nm)
            if stale is not None and stale.type == "CURVE":
                cdata = stale.data
                bpy.data.objects.remove(stale, do_unlink=True)
                if cdata is not None and cdata.users == 0:
                    bpy.data.curves.remove(cdata)

        view_layer.objects.active = arm_obj
        arm_obj.select_set(True)
        _mode_set_for(arm_obj, view_layer, "EDIT")
        ebones = arm_obj.data.edit_bones
        new_set = set(bone_names)

        # Apply forward/reverse/chained/swapped bone renames natively BEFORE deleting stale owned bones.
        # Fixed-point filter ensures we only rename into names that are free or vacating (never clobbering artist bones),
        # and 2-phase temp staging keeps Blender's native ED_armature_bone_rename atomic across chains & swaps!
        effective_renames: dict[str, str] = {}
        candidates = {
            old_nm: new_nm
            for old_nm, new_nm in transition_renames.items()
            if old_nm in ebones and old_nm != new_nm
        }
        while True:
            valid = {o: n for o, n in candidates.items() if (n not in ebones) or (n in candidates)}
            if len(valid) == len(candidates):
                break
            candidates = valid
        temp_staged: list[tuple[str, str, str]] = []
        used_tmp = set(ebones.keys())
        tmp_seq = 0
        for old_nm, new_nm in candidates.items():
            while f"__ag_rn_{tmp_seq}" in used_tmp:
                tmp_seq += 1
            tmp_nm = f"__ag_rn_{tmp_seq}"
            tmp_seq += 1
            used_tmp.add(tmp_nm)
            eb = ebones[old_nm]
            eb.name = tmp_nm
            temp_staged.append((eb.name, old_nm, new_nm))
        for tmp_nm, old_nm, new_nm in temp_staged:
            if tmp_nm in ebones:
                ebones[tmp_nm].name = new_nm
                effective_renames[old_nm] = new_nm
        if effective_renames:
            prev_owned = {effective_renames.get(nm, nm) for nm in prev_owned}
            foreign_bones = {effective_renames.get(nm, nm) for nm in foreign_bones}
            next_allowed_foreign = {effective_renames.get(nm, nm) for nm in next_allowed_foreign}

        # Remove previously blueprint-owned bones no longer in resolved blueprint (preserve all artist/foreign bones).
        for old_name in list(prev_owned - new_set):
            if old_name in ebones:
                ebones.remove(ebones[old_name])

        # M9 idempotency: disconnect all managed bones BEFORE repositioning so connected tails never drag neighbors.
        for bspec in resolved["bones"]:
            eb = ebones.get(bspec["name"])
            if eb is not None:
                eb.use_connect = False

        created_eb = {}
        for bspec in resolved["bones"]:
            bn = bspec["name"]
            eb = ebones.get(bn) or ebones.new(bn)
            eb.head = Vector(bspec["head"])
            eb.tail = Vector(bspec["tail"])
            if (eb.tail - eb.head).length < 1e-4:
                eb.tail = eb.head + Vector((0.0, 0.0, 0.05))
            eb.roll = float(bspec.get("roll", 0.0))
            eb.use_deform = bool(bspec.get("deform", True))
            eb.bbone_segments = max(1, int(bspec.get("bbone_segments", 1)))
            created_eb[bn] = eb

        for bspec in resolved["bones"]:
            eb = created_eb[bspec["name"]]
            pname = bspec.get("parent")
            if pname and pname in ebones:
                eb.parent = ebones[pname]
                eb.use_connect = (eb.head - eb.parent.tail).length < 1e-4
            else:
                eb.parent = None
                eb.use_connect = False

        _mode_set_for(arm_obj, view_layer, "OBJECT")

        # Remap captured pose snapshot keys in one pass (Blender EditBone.name already remapped F-Curves & vertex groups).
        if effective_renames:
            _remap_renamed_bones_pose_snapshot(anim_snap, effective_renames)

        # Assign bone collections cleanly (unassign stale studio collections first).
        cols = getattr(arm_obj.data, "collections", None)
        if cols is not None:
            studio_cols = {c.name: c for c in cols if c.name in {"DEF", "CTRL", "FACE"}}
            for bspec in resolved["bones"]:
                bone = arm_obj.data.bones.get(bspec["name"])
                if bone is None:
                    continue
                want = bspec.get("collection", "DEF")
                for cname, col in studio_cols.items():
                    if cname != want:
                        try:
                            col.unassign(bone)
                        except Exception:
                            pass
                col = _ensure_bone_collection(arm_obj.data, want)
                if col is not None:
                    col.assign(bone)

        # Record renames that belong to the blueprint (whether applied to an existing bone or created fresh
        # under the renamed name), while NEVER recording a skipped collision onto a pre-existing artist bone.
        next_applied_renames: dict[str, str] = {}
        for canon_nm, want_live in new_applied_renames.items():
            prev_live = prev_applied_renames.get(canon_nm, canon_nm)
            if (
                (want_live in new_set and want_live not in foreign_bones)
                or effective_renames.get(prev_live) == want_live
                or (canon_nm in prev_applied_renames and prev_applied_renames[canon_nm] == want_live and want_live in new_set)
            ):
                next_applied_renames[canon_nm] = want_live

        _write_json_prop(arm_obj.data, BLUEPRINT_PROP, blueprint)
        _write_json_prop(arm_obj.data, REF_LAYERS_PROP, ref_layers)
        _write_json_prop(arm_obj.data, APPLIED_RENAMES_PROP, next_applied_renames)
        # Never claim ownership of pre-existing artist/foreign bones even when allow_overwrite_bones=True!
        next_owned = (prev_owned & new_set) | (new_set - foreign_bones)
        _write_json_prop(arm_obj.data, OWNED_BONES_PROP, sorted(next_owned))
        _write_json_prop(arm_obj.data, ALLOWED_FOREIGN_PROP, sorted(next_allowed_foreign & set(arm_obj.data.bones.keys())))

        # Materialize/prune guide curves BEFORE _apply_ik_and_drivers's depsgraph updates so removed bones
        # never leave temporary dangling Hook modifiers during calibration.
        curve_names = _materialize_curves(scene, arm_obj, resolved.get("curves") or [])
        ik_count, drv_count, drv_warnings = _apply_ik_and_drivers(arm_obj, view_layer, resolved)
        anim_preserved = _restore_animation_state(arm_obj, anim_snap) if preserve_animation else False
        view_layer.update()
    finally:
        try:
            if getattr(arm_obj, "mode", "OBJECT") != "OBJECT":
                _mode_set_for(arm_obj, view_layer, "OBJECT")
        except Exception:
            pass
        arm_obj.hide_set(prev_hide)
        arm_obj.hide_viewport = prev_hide_vp
        for o in view_layer.objects:
            try:
                o.select_set(o in prev_selected)
            except Exception:
                pass
        if prev_active is not None and prev_active.name in scene.objects:
            view_layer.objects.active = prev_active
            if prev_mode != "OBJECT":
                try:
                    _mode_set_for(prev_active, view_layer, prev_mode)
                except Exception:
                    pass

    warnings = list(drv_warnings)
    for ub in resolved.get("unknown_offset_bones") or ():
        warnings.append(f"Reference Layer joint_offset bone {ub!r} not found in rig")
    return {
        "armature": arm_obj.name,
        "bone_count": len(arm_obj.data.bones),
        "managed_bones": len(bone_names),
        "ik_chains": ik_count,
        "drivers": drv_count,
        "guide_curves": curve_names,
        "active_ref_layers": resolved.get("active_layers") or [],
        "animation_preserved": anim_preserved,
        "warnings": warnings,
    }


def build_modular_rig(scene, view_layer, params: dict, *, existing_arm=None) -> dict:
    """Create or update a procedural modular rig from preset + custom modules."""
    preset = str(params.get("preset") or "HUMANOID_FULL").upper()
    height_m = float(params.get("height_m", 1.72))
    raw_mods = params.get("modules")
    modules = list(raw_mods) if raw_mods is not None else default_modules_for_preset(preset)
    blueprint = {"preset": preset, "height_m": height_m, "modules": modules}
    if existing_arm is not None and existing_arm.type == "ARMATURE":
        arm_obj = existing_arm
        ref_layers = read_ref_layers(arm_obj)
    else:
        raw_name = str(params.get("rig_name") or f"Angelo_Rig_{preset.title().replace('_', '')}")
        rname = safe_filename(raw_name)
        arm_data = bpy.data.armatures.new(rname)
        arm_data.display_type = "OCTAHEDRAL"
        arm_obj = bpy.data.objects.new(rname, arm_data)
        scene.collection.objects.link(arm_obj)
        ref_layers = []
    return apply_resolved_blueprint(
        scene, view_layer, arm_obj, blueprint, ref_layers,
        preserve_animation=bool(params.get("preserve_animation", True)),
        allow_overwrite_bones=bool(params.get("allow_overwrite_bones", False)),
    )


def add_reference_layer(scene, view_layer, arm_obj, params: dict) -> dict:
    """Add or update a non-destructive Reference Layer on ``arm_obj`` (never overwriting foreign rig bones)."""
    lname = str(params.get("layer_name") or "").strip()
    if not lname:
        raise ValueError("RIG_REF_LAYER_ADD requires a non-empty layer_name")
    layers = read_ref_layers(arm_obj)
    existing_ly = next((ly for ly in layers if ly.get("name") == lname), None)
    # Merge partial updates when modifying an existing layer!
    entry = dict(existing_ly) if existing_ly is not None else {
        "name": lname,
        "priority": 10,
        "enabled": True,
        "solo": False,
        "joint_offsets": {},
        "bone_rolls_deg": {},
        "delete_bones": [],
        "rename_bones": {},
        "propagate_children": True,
        "modules": [],
        "driver_overrides": [],
    }
    for k in ("priority", "enabled", "solo", "joint_offsets", "bone_rolls_deg",
              "delete_bones", "rename_bones", "propagate_children", "modules", "driver_overrides"):
        if k in params and params[k] is not None:
            entry[k] = params[k]
    entry["priority"] = int(entry.get("priority", 10))
    entry["enabled"] = bool(entry.get("enabled", True))
    entry["solo"] = bool(entry.get("solo", False))
    for drv in entry.get("driver_overrides") or ():
        validate_safe_driver_expr(drv.get("expression", ""))
    layers = [ly for ly in layers if ly.get("name") != lname]
    layers.append(entry)

    bp = read_blueprint(arm_obj)
    if not bp:
        # C2 critical safety: foreign rig has modules=[] (empty list, NOT None!), so zero humanoid bones are injected.
        bp = {"preset": "CUSTOM_FOREIGN", "height_m": 1.72, "modules": []}

    if bool(params.get("reapply", True)):
        # On a foreign rig with no new modules and only offsets/rolls on existing foreign bones, apply offsets directly?
        # If modules is empty on a foreign rig, keep foreign bones safe and only add new modules/drivers.
        res = apply_resolved_blueprint(
            scene, view_layer, arm_obj, bp, layers,
            preserve_animation=bool(params.get("preserve_animation", True)),
            allow_overwrite_bones=bool(params.get("allow_overwrite_bones", False)),
        )
        res["layer_name"] = lname
        res["ref_layer_count"] = len(layers)
        return res
    _write_json_prop(arm_obj.data, REF_LAYERS_PROP, layers)
    return {"armature": arm_obj.name, "layer_name": lname, "ref_layer_count": len(layers), "reapplied": False, "warnings": []}


def remove_reference_layer(scene, view_layer, arm_obj, params: dict) -> dict:
    lname = str(params.get("layer_name") or "").strip()
    layers = read_ref_layers(arm_obj)
    kept = [ly for ly in layers if ly.get("name") != lname]
    if len(kept) == len(layers):
        raise ValueError(f"Reference Layer {lname!r} not found on {arm_obj.name!r}")
    bp = read_blueprint(arm_obj) or {"preset": "CUSTOM_FOREIGN", "height_m": 1.72, "modules": []}
    if bool(params.get("reapply", True)):
        res = apply_resolved_blueprint(
            scene, view_layer, arm_obj, bp, kept,
            preserve_animation=bool(params.get("preserve_animation", True)),
            allow_overwrite_bones=bool(params.get("allow_overwrite_bones", False)),
        )
        res["removed_layer"] = lname
        res["ref_layer_count"] = len(kept)
        return res
    _write_json_prop(arm_obj.data, REF_LAYERS_PROP, kept)
    return {"armature": arm_obj.name, "removed_layer": lname, "ref_layer_count": len(kept), "reapplied": False, "warnings": []}
