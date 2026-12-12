# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Armature constraint/driver retargeting, shape-key driver cloning, RBF cloning, and ZERO-SCRIPTED security gate."""

from .rig_transfer_expr import compile_linear_scripted_expr  # noqa: F401  re-exported for callers

_LOC_TRANSFORMS = frozenset({"LOC_X", "LOC_Y", "LOC_Z"})


def assert_no_scripted_drivers(*datablocks):
    """Hard security gate verifying ZERO ``SCRIPTED`` drivers exist across every provided datablock."""
    found = []
    for blk in datablocks:
        anim = getattr(blk, "animation_data", None) if blk is not None else None
        if anim is None or not getattr(anim, "drivers", None):
            continue
        for fc in anim.drivers:
            if getattr(getattr(fc, "driver", None), "type", "") == "SCRIPTED":
                found.append("%s:%s" % (getattr(blk, "name", "?"), getattr(fc, "data_path", "")))
    if found:
        raise ValueError("Refused: non-native SCRIPTED driver remained after transfer (%s)" % ", ".join(found[:4]))


def _driver_remove_safe(owner, data_path, array_index):
    try:
        if array_index >= 0:
            owner.driver_remove(data_path, array_index)
        else:
            owner.driver_remove(data_path)
    except TypeError:
        try:
            owner.driver_remove(data_path)
        except Exception:
            pass
    except Exception:
        pass


def _driver_add_safe(owner, data_path, array_index):
    """Add driver handling Blender RNA scalar properties whose ``array_index == 0`` raises ``TypeError``."""
    if array_index >= 0:
        try:
            fc = owner.driver_add(data_path, array_index)
        except TypeError:
            fc = owner.driver_add(data_path)
    else:
        fc = owner.driver_add(data_path)
    return fc[0] if isinstance(fc, (list, tuple)) else fc


def _rebind_id(src_id, id_remap):
    if src_id is None:
        return None
    for old_id, new_id in id_remap:
        if src_id == old_id:
            return new_id
    return src_id


def _is_pure_location_driver(drv):
    if not drv.variables:
        return False
    for v in drv.variables:
        if v.type == "LOC_DIFF":
            continue
        if v.type == "TRANSFORMS" and all(getattr(t, "transform_type", "") in _LOC_TRANSFORMS for t in v.targets):
            continue
        return False
    return True


def _copy_driver_variable(src_var, dst_drv, id_remap):
    dv = dst_drv.variables.new()
    dv.name = src_var.name
    dv.type = src_var.type
    for ti, st in enumerate(src_var.targets):
        if ti >= len(dv.targets):
            break
        dt = dv.targets[ti]
        if src_var.type == "SINGLE_PROP":
            dt.id_type = st.id_type
        dt.id = _rebind_id(st.id, id_remap)
        for attr in ("bone_target", "data_path", "transform_type", "rotation_mode", "transform_space"):
            if hasattr(st, attr) and hasattr(dt, attr):
                setattr(dt, attr, getattr(st, attr))
        if hasattr(st, "use_fallback_value") and hasattr(dt, "use_fallback_value"):
            dt.use_fallback_value = st.use_fallback_value
            dt.fallback_value = st.fallback_value


def _copy_fcurve_keys_and_mods(src_fc, dst_fc, *, x_scale=1.0):
    for mod in list(dst_fc.modifiers):
        dst_fc.modifiers.remove(mod)
    while len(dst_fc.keyframe_points):
        dst_fc.keyframe_points.remove(dst_fc.keyframe_points[-1])
    dst_fc.extrapolation = src_fc.extrapolation
    dst_fc.mute = bool(getattr(src_fc, "mute", False))
    xs = float(x_scale) if abs(float(x_scale)) > 1e-9 else 1.0
    for kp in src_fc.keyframe_points:
        nkp = dst_fc.keyframe_points.insert(float(kp.co.x) * xs, float(kp.co.y))
        nkp.interpolation = kp.interpolation
        nkp.handle_left_type = kp.handle_left_type
        nkp.handle_right_type = kp.handle_right_type
        nkp.handle_left = (float(kp.handle_left[0]) * xs, float(kp.handle_left[1]))
        nkp.handle_right = (float(kp.handle_right[0]) * xs, float(kp.handle_right[1]))
    for smod in src_fc.modifiers:
        try:
            dmod = dst_fc.modifiers.new(smod.type)
        except Exception:
            continue
        for attr in ("use_min_x", "min_x", "use_max_x", "max_x", "use_min_y", "min_y", "use_max_y", "max_y",
                     "mode", "poly_order", "coefficients", "additive"):
            if hasattr(smod, attr) and hasattr(dmod, attr):
                try:
                    val = getattr(smod, attr)
                    if attr in ("min_x", "max_x") and xs != 1.0:
                        val = float(val) * xs
                    setattr(dmod, attr, val)
                except Exception:
                    pass


def _install_compiled_native_driver(dst_owner, data_path, array_index, src_drv, recipe, id_remap, *, x_scale=1.0):
    _driver_remove_safe(dst_owner, data_path, array_index)
    fc = _driver_add_safe(dst_owner, data_path, array_index)
    for mod in list(fc.modifiers):
        fc.modifiers.remove(mod)
    while len(fc.keyframe_points):
        fc.keyframe_points.remove(fc.keyframe_points[-1])

    drv = fc.driver
    drv.type = recipe["driver_type"]
    drv.use_self = False
    want_vars = set(recipe.get("vars") or ())
    if want_vars:
        for sv in src_drv.variables:
            if sv.name in want_vars:
                _copy_driver_variable(sv, drv, id_remap)

    if "constant" in recipe:
        kp = fc.keyframe_points.insert(0.0, float(recipe["constant"]))
        kp.interpolation = "CONSTANT"
        fc.extrapolation = "CONSTANT"
        return True

    xs = float(x_scale) if (abs(float(x_scale)) > 1e-9 and _is_pure_location_driver(drv)) else 1.0
    fc.extrapolation = recipe.get("extrapolation", "CONSTANT")
    interp = recipe.get("interpolation", "LINEAR")
    for xv, yv in recipe.get("keyframes") or ():
        kp = fc.keyframe_points.insert(float(xv) * xs, float(yv))
        kp.interpolation = interp
    c_min, c_max = recipe.get("clamp_min"), recipe.get("clamp_max")
    if c_min is not None or c_max is not None:
        lim = fc.modifiers.new("LIMITS")
        if c_min is not None:
            lim.use_min_y, lim.min_y = True, float(c_min)
        if c_max is not None:
            lim.use_max_y, lim.max_y = True, float(c_max)
    return True


def _retarget_constraint(con, id_remap, *, donor_arm=None, cloned_arm=None, scale_ratio=1.0):
    changed = 0
    for attr in ("target", "pole_target", "space_object"):
        if hasattr(con, attr):
            cur = getattr(con, attr)
            if cur is not None:
                new_t = _rebind_id(cur, id_remap)
                if new_t != cur:
                    setattr(con, attr, new_t)
                    changed += 1
    if con.type == "ARMATURE" and hasattr(con, "targets"):
        for t in con.targets:
            if t.target is not None:
                new_t = _rebind_id(t.target, id_remap)
                if new_t != t.target:
                    t.target = new_t
                    changed += 1
    if con.type == "STRETCH_TO":
        con.rest_length = 0.0
    elif con.type == "CHILD_OF" and donor_arm is not None and cloned_arm is not None and con.target == cloned_arm and con.subtarget:
        db = donor_arm.data.bones.get(con.subtarget)
        cb = cloned_arm.data.bones.get(con.subtarget)
        if db is not None and cb is not None:
            try:
                old_sub_w = donor_arm.matrix_world @ db.matrix_local
                offset = old_sub_w @ con.inverse_matrix
                offset.translation = offset.translation * float(scale_ratio)
                new_sub_w = cloned_arm.matrix_world @ cb.matrix_local
                con.inverse_matrix = new_sub_w.inverted() @ offset
            except Exception:
                pass
    elif abs(float(scale_ratio) - 1.0) > 1e-4:
        sr = float(scale_ratio)
        if con.type == "LIMIT_DISTANCE" and getattr(con, "distance", 0.0) > 0.0:
            con.distance = float(con.distance) * sr
        elif con.type == "LIMIT_LOCATION":
            for a in ("min_x", "max_x", "min_y", "max_y", "min_z", "max_z"):
                setattr(con, a, float(getattr(con, a)) * sr)
        elif con.type == "TRANSFORMATION":
            if getattr(con, "map_from", "") == "LOCATION":
                for a in ("from_min_x", "from_max_x", "from_min_y", "from_max_y", "from_min_z", "from_max_z"):
                    setattr(con, a, float(getattr(con, a)) * sr)
            if getattr(con, "map_to", "") == "LOCATION":
                for a in ("to_min_x", "to_max_x", "to_min_y", "to_max_y", "to_min_z", "to_max_z"):
                    setattr(con, a, float(getattr(con, a)) * sr)
        elif con.type == "FLOOR" and hasattr(con, "offset"):
            con.offset = float(con.offset) * sr
        elif con.type == "SHRINKWRAP" and hasattr(con, "distance"):
            con.distance = float(con.distance) * sr
    return changed


def _build_id_remap(donor_arm, cloned_arm, donor_mesh, target_mesh):
    id_remap = [(donor_arm, cloned_arm)]
    if donor_arm is not None and getattr(donor_arm, "data", None) is not None and cloned_arm is not None:
        id_remap.append((donor_arm.data, cloned_arm.data))
    if donor_mesh is not None and target_mesh is not None:
        id_remap.append((donor_mesh, target_mesh))
        if getattr(donor_mesh, "data", None) is not None and getattr(target_mesh, "data", None) is not None:
            id_remap.append((donor_mesh.data, target_mesh.data))
            d_sk = getattr(donor_mesh.data, "shape_keys", None)
            t_sk = getattr(target_mesh.data, "shape_keys", None)
            if d_sk is not None and t_sk is not None:
                id_remap.append((d_sk, t_sk))
    return id_remap


def retarget_armature_constraints_and_drivers(
    cloned_arm, donor_arm, target_mesh, donor_mesh=None, *, driver_policy="CONVERT_NATIVE", scale_ratio=1.0,
):
    """Retarget object & pose-bone constraints and drivers on ``cloned_arm`` & ``cloned_arm.data`` (ZERO SCRIPTED)."""
    id_remap = _build_id_remap(donor_arm, cloned_arm, donor_mesh, target_mesh)
    constraints_retargeted = 0
    for con in getattr(cloned_arm, "constraints", ()):
        constraints_retargeted += _retarget_constraint(con, id_remap, donor_arm=donor_arm, cloned_arm=cloned_arm, scale_ratio=scale_ratio)
    if getattr(cloned_arm, "pose", None) is not None:
        for pb in cloned_arm.pose.bones:
            for con in pb.constraints:
                constraints_retargeted += _retarget_constraint(con, id_remap, donor_arm=donor_arm, cloned_arm=cloned_arm, scale_ratio=scale_ratio)

    rebound, converted, skipped = 0, 0, []
    cloned_arm.animation_data_clear()
    if getattr(cloned_arm, "data", None) is not None:
        cloned_arm.data.animation_data_clear()
    for src_owner, dst_owner in ((donor_arm, cloned_arm), (getattr(donor_arm, "data", None), getattr(cloned_arm, "data", None))):
        anim = getattr(src_owner, "animation_data", None) if src_owner is not None else None
        if anim is None or dst_owner is None or not getattr(anim, "drivers", None):
            continue
        if dst_owner.animation_data is None:
            dst_owner.animation_data_create()
        for sfc in list(anim.drivers):
            sdrv, dp, aidx = sfc.driver, sfc.data_path, sfc.array_index
            if sdrv.type == "SCRIPTED":
                vnames = [v.name for v in sdrv.variables]
                recipe = (
                    compile_linear_scripted_expr(sdrv.expression, vnames)
                    if str(driver_policy).upper() == "CONVERT_NATIVE" else None
                )
                if recipe is not None:
                    try:
                        _install_compiled_native_driver(dst_owner, dp, aidx, sdrv, recipe, id_remap, x_scale=scale_ratio)
                        converted += 1
                    except Exception:
                        skipped.append(f"{dp}[{aidx}]" if aidx >= 0 else dp)
                else:
                    skipped.append(f"{dp}[{aidx}]" if aidx >= 0 else dp)
                continue
            _driver_remove_safe(dst_owner, dp, aidx)
            try:
                dfc = _driver_add_safe(dst_owner, dp, aidx)
                ddrv = dfc.driver
                ddrv.type = sdrv.type
                ddrv.use_self = False
                for sv in sdrv.variables:
                    _copy_driver_variable(sv, ddrv, id_remap)
                xs = float(scale_ratio) if _is_pure_location_driver(ddrv) else 1.0
                _copy_fcurve_keys_and_mods(sfc, dfc, x_scale=xs)
                rebound += 1
            except Exception:
                skipped.append(f"{dp}[{aidx}]" if aidx >= 0 else dp)
    return {
        "constraints_retargeted": constraints_retargeted,
        "bone_drivers_rebound": rebound,
        "bone_drivers_converted": converted,
        "skipped_bone_scripted_drivers": skipped,
    }


def clone_and_retarget_shape_key_drivers(
    donor_mesh, target_mesh, donor_arm, target_arm, transferred_key_names, *,
    driver_policy="CONVERT_NATIVE", scale_ratio=1.0, key_name_map=None,
):
    """Clone & retarget shape-key drivers from ``donor_mesh`` onto ``target_mesh`` (ZERO SCRIPTED drivers)."""
    src_sk = getattr(getattr(donor_mesh, "data", None), "shape_keys", None)
    dst_sk = getattr(getattr(target_mesh, "data", None), "shape_keys", None)
    if src_sk is None or dst_sk is None or not transferred_key_names:
        return {"drivers_rebound": 0, "drivers_converted": 0, "skipped_scripted_drivers": []}
    anim = getattr(src_sk, "animation_data", None)
    if anim is None or not getattr(anim, "drivers", None):
        return {"drivers_rebound": 0, "drivers_converted": 0, "skipped_scripted_drivers": []}

    kmap = dict(key_name_map) if key_name_map else {k: k for k in transferred_key_names}
    id_remap = _build_id_remap(donor_arm, target_arm, donor_mesh, target_mesh)
    rebound, converted, skipped = 0, 0, []
    for sfc in anim.drivers:
        dp = str(sfc.data_path or "")
        matched_src = None
        for skn in kmap:
            esc = skn.replace('"', '\\"')
            if dp == f'key_blocks["{esc}"].value' or dp == f"key_blocks['{skn}'].value":
                matched_src = skn
                break
        if matched_src is None:
            continue
        dst_key = kmap[matched_src]
        if dst_key not in dst_sk.key_blocks:
            continue

        sdrv = sfc.driver
        norm_dp = 'key_blocks["%s"].value' % dst_key.replace('"', '\\"')
        if sdrv.type == "SCRIPTED":
            vnames = [v.name for v in sdrv.variables]
            recipe = (
                compile_linear_scripted_expr(sdrv.expression, vnames)
                if str(driver_policy).upper() == "CONVERT_NATIVE" else None
            )
            if recipe is not None:
                _install_compiled_native_driver(dst_sk, norm_dp, -1, sdrv, recipe, id_remap, x_scale=scale_ratio)
                converted += 1
            else:
                skipped.append(dst_key)
            continue

        _driver_remove_safe(dst_sk, norm_dp, -1)
        dfc = _driver_add_safe(dst_sk, norm_dp, -1)
        ddrv = dfc.driver
        ddrv.type = sdrv.type
        ddrv.use_self = False
        for sv in sdrv.variables:
            dv = _copy_driver_variable(sv, ddrv, id_remap)
            for dtgt in getattr(dv, "targets", ()):
                tdp = str(getattr(dtgt, "data_path", "") or "")
                for skn, dkn in kmap.items():
                    if skn != dkn and (f'key_blocks["{skn}"]' in tdp or f"key_blocks['{skn}']" in tdp):
                        dtgt.data_path = tdp.replace(f'key_blocks["{skn}"]', f'key_blocks["{dkn}"]').replace(f"key_blocks['{skn}']", f"key_blocks['{dkn}']")
        xs = float(scale_ratio) if _is_pure_location_driver(ddrv) else 1.0
        _copy_fcurve_keys_and_mods(sfc, dfc, x_scale=xs)
        rebound += 1

    return {"drivers_rebound": rebound, "drivers_converted": converted, "skipped_scripted_drivers": skipped}


def clone_rbf_metadata(
    donor_mesh, target_mesh, target_arm, transferred_key_names, *, defer_handler=False, key_name_map=None,
):
    """Merge Angelo Pose-Space RBF corrective metadata from ``donor_mesh`` onto ``target_mesh``."""
    from . import pose_space_rbf as rbf

    entries = rbf._read_rbf_table(donor_mesh)
    if not entries or not transferred_key_names:
        return 0
    kmap = dict(key_name_map) if key_name_map else {k: k for k in transferred_key_names}
    existing = list(rbf._read_rbf_table(target_mesh) or ())
    by_key = {str(e.get("shape_key") or ""): dict(e) for e in existing if isinstance(e, dict)}
    added = 0
    for e in entries:
        sk_n = e.get("shape_key")
        if sk_n in kmap:
            dst_n = kmap[sk_n]
            ne = dict(e)
            ne["shape_key"] = dst_n
            ne["armature"] = target_arm.name
            by_key[str(dst_n)] = ne
            added += 1
    if not added:
        return 0
    rbf._write_rbf_table(target_mesh, list(by_key.values()))
    if not defer_handler:
        rbf.ensure_rbf_runtime_handler()
        rbf.apply_mesh_rbf_runtime(target_mesh, arm_override=target_arm)
    return added


def retarget_rbf_armature_name(target_mesh, old_arm_name, new_arm_name):
    """Update committed armature name inside Pose-Space RBF metadata on ``target_mesh`` after staged rename."""
    from . import pose_space_rbf as rbf

    if not old_arm_name or not new_arm_name or old_arm_name == new_arm_name:
        return
    entries = rbf._read_rbf_table(target_mesh)
    if not entries:
        return
    changed = False
    out = []
    for e in entries:
        ne = dict(e)
        if ne.get("armature") == old_arm_name:
            ne["armature"] = new_arm_name
            changed = True
        out.append(ne)
    if changed:
        rbf._write_rbf_table(target_mesh, out)
