# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Angelo v3.3.0 Rigging, Skinning & Animation staged Blender kernels.

Implements Blender 5.3.1 staged kernels for ``bone_constraint_manage``, ``ik_setup``,
``bones_from_data``, ``skin_bind``, ``weights_op``, ``driver_set``, and ``keyframes_set``
(Action slot + channelbag aware).
"""

import math
import bpy
from mathutils import Euler
from mathutils.kdtree import KDTree

from . import bone_state, driver_rules, generic_settings, program_names, rna_rules, stage_names, v330_driver_commit
from .action_context import _mesh, _readback
from .action_edit_context import _edit_override
from .action_selectors_v2 import select_vertices_v2
from .refusal_codes import RefusalError, refusal_code, refusal_details
from .safe_math_ast import compile_expr
from .v330_domain_rig_anim_spec import validate_simple_driver_expr


def _require_armature(context, obj, label):
    if obj.type != "ARMATURE": raise RefusalError(f"{label} requires an ARMATURE target, got {obj.type}", code="VALIDATION")
    context.require_private(obj.data)
    return obj

def _require_pose_bone(obj, bone_name):
    pbone = obj.pose.bones.get(bone_name) if obj.pose else None
    if pbone is None:
        raise RefusalError(f"PoseBone '{bone_name}' not found; available: {[b.name for b in (obj.pose.bones if obj.pose else ())][:8]}", code="VALIDATION")
    return pbone

def _logical_name(context, obj, target_ref):
    live = (context.extras.get("live_names") or {}).get(target_ref) or stage_names.public(context.extras, obj.name)
    if isinstance(live, str) and live.startswith("__angelo_copy_"):
        parts = live.split("_", 4)
        if len(parts) > 4 and parts[4]: live = parts[4]
    return live or obj.name

def _ensure_channelbag(context, obj, target_ref=None):
    """Return Blender 5.3 Action channelbag for staged ``obj``, creating Action/Slot/Layer/Strip if needed."""
    lname = _logical_name(context, obj, target_ref)
    if target_ref: program_names.name_new_slot(context.extras, obj, target_ref)
    anim = obj.animation_data or obj.animation_data_create()
    action = anim.action
    if action is None:
        action = context.track_id(bpy.data.actions.new(name=f"{lname}_Action")); anim.action = action
    else:
        context.require_private(action)
    slot = getattr(anim, "action_slot", None)
    if slot is None:
        slot = action.slots.new(id_type="OBJECT", name=lname); anim.action_slot = slot
    layer = action.layers[0] if len(action.layers) else action.layers.new("Base")
    strip = layer.strips[0] if len(layer.strips) else layer.strips.new(type="KEYFRAME")
    return strip.channelbag(slot, ensure=True)

def _bone_data_path(bone, data_path):
    return f"pose.bones[{bone_state.quoted(bone)}].{data_path}" if (bone and not data_path.startswith("pose.bones[")) else data_path

def _mirror_bone_name(name):
    for a, b in ((".L", ".R"), ("_L", "_R"), (".l", ".r"), ("_l", "_r")):
        if name.endswith(a): return name[:-len(a)] + b
        if name.endswith(b): return name[:-len(b)] + a
    return None

def _record_pose_constraint(context, target_ref, bone_name):
    lst = context.extras.setdefault("v330_pose_constraints", {}).setdefault(target_ref, [])
    if bone_name not in lst: lst.append(bone_name)


def apply_bone_constraint_manage(context, obj, operation):
    params = operation["parameters"]
    _require_armature(context, obj, "bone_constraint_manage")
    pbone, op = _require_pose_bone(obj, params["bone"]), params["operation"]
    if op == "ADD":
        if len(pbone.constraints) >= 32: raise RefusalError("At most 32 constraints per PoseBone", code="LIMIT_EXCEEDED")
        try: con = pbone.constraints.new(params["constraint_type"])
        except (TypeError, RuntimeError) as exc:
            raise RefusalError(f"Constraint type unavailable: {params['constraint_type']} ({exc})", code=refusal_code(exc), details=refusal_details(exc)) from exc
        if params.get("name"): con.name = params["name"]
    else:
        con = pbone.constraints.get(params["name"])
        if con is None: raise RefusalError(f"PoseBone '{pbone.name}' has no constraint named '{params['name']}'", code="VALIDATION")
    if op == "REMOVE":
        removed = con.name; pbone.constraints.remove(con); _record_pose_constraint(context, operation["target"], pbone.name)
        return _readback(obj, operation, bone=pbone.name, removed=removed, remaining=len(pbone.constraints))
    if op == "MOVE":
        to_idx = max(0, min(int(params["move_to_index"]), len(pbone.constraints) - 1))
        pbone.constraints.move(list(pbone.constraints).index(con), to_idx); _record_pose_constraint(context, operation["target"], pbone.name)
        return _readback(obj, operation, bone=pbone.name, constraint=con.name, index=to_idx)
    if params.get("influence") is not None: con.influence = float(params["influence"])
    if params.get("target_object") is not None and hasattr(con, "target"): con.target = context.resolve(params["target_object"])
    if params.get("subtarget") is not None and hasattr(con, "subtarget"): con.subtarget = params["subtarget"]
    if params.get("settings"): generic_settings.apply(context, obj, con, params["settings"], "bone constraint")
    _record_pose_constraint(context, operation["target"], pbone.name)
    return _readback(obj, operation, bone=pbone.name, constraint=con.name, type=con.type, influence=float(con.influence))

def _spawn_control_empty(context, name, disp, location):
    emp = bpy.data.objects.new(name, None)
    emp.empty_display_type, emp.empty_display_size, emp.location = disp, 0.15, location
    context.collection.objects.link(emp); context.track_id(emp)
    program_names.name_created(context, emp, name, None, bpy.data.objects.get, requested=False)
    return emp

def apply_ik_setup(context, obj, operation):
    params = operation["parameters"]
    _require_armature(context, obj, "ik_setup")
    pbone = _require_pose_bone(obj, params["tip_bone"])
    target_obj = context.resolve(params["target"]) if params.get("target") else None
    pole_obj = context.resolve(params["pole"]) if params.get("pole") else None
    created = []
    if params.get("create_controls"):
        prefix, wt = params.get("control_prefix") or "IK", obj.matrix_world @ pbone.tail
        if target_obj is None: target_obj = _spawn_control_empty(context, f"{prefix}_{pbone.name}_Target", "SPHERE", wt); created.append(target_obj.name)
        if pole_obj is None: pole_obj = _spawn_control_empty(context, f"{prefix}_{pbone.name}_Pole", "PLAIN_AXES", (wt[0], wt[1] - 0.5, wt[2])); created.append(pole_obj.name)
    ik = pbone.constraints.new("IK")
    ik.name, ik.chain_count, ik.iterations = f"IK_{pbone.name}", int(params["chain_length"]), int(params["iterations"])
    ik.use_tail, ik.use_stretch = bool(params["use_tail"]), bool(params["use_stretch"])
    if target_obj is not None:
        ik.target = target_obj
        if params.get("target_subtarget"): ik.subtarget = params["target_subtarget"]
    if pole_obj is not None:
        ik.pole_target, ik.pole_angle = pole_obj, math.radians(float(params["pole_angle_deg"]))
        if params.get("pole_subtarget"): ik.pole_subtarget = params["pole_subtarget"]
    _record_pose_constraint(context, operation["target"], pbone.name)
    return _readback(obj, operation, bone=pbone.name, constraint=ik.name, chain_length=ik.chain_count, created_controls=created)


def apply_bones_from_data(context, obj, operation):
    params = operation["parameters"]
    _require_armature(context, obj, "bones_from_data")
    arm, specs = obj.data, list(params["bones"])
    if params.get("display_type"): arm.display_type = params["display_type"]
    if params.get("symmetrize"):
        existing_names = set() if params.get("clear_existing") else {b.name for b in arm.bones}
        names, to_add = {b["name"] for b in specs}, []
        for b in list(specs):
            mir = _mirror_bone_name(b["name"])
            if mir and mir not in names: to_add.append((b, mir)); names.add(mir)
        for b, mir in to_add:
            p_mir = _mirror_bone_name(b["parent"]) if b.get("parent") else None
            resolved_parent = p_mir if (p_mir and (p_mir in names or p_mir in existing_names)) else b.get("parent")
            specs.append({**b, "name": mir, "roll": -float(b.get("roll", 0.0)), "parent": resolved_parent,
                          "head": [-float(b["head"][0]), float(b["head"][1]), float(b["head"][2])],
                          "tail": [-float(b["tail"][0]), float(b["tail"][1]), float(b["tail"][2])]})
    created, hidden, obj.hide_viewport = [], obj.hide_viewport, False
    try:
        with _edit_override(context, obj):
            eb = arm.edit_bones
            if params.get("clear_existing"):
                for old in list(eb): eb.remove(old)
            by_name = {}
            for s in specs:
                bone = eb.get(s["name"]) or eb.new(s["name"])
                bone.head, bone.tail, bone.roll = s["head"], s["tail"], float(s.get("roll", 0.0))
                bone.use_deform, bone.bbone_segments = bool(s.get("deform", True)), int(s.get("bbone_segments", 1))
                by_name[s["name"]] = bone; created.append(bone.name)
            for s in specs:
                if s.get("parent"):
                    parent = by_name.get(s["parent"]) or eb.get(s["parent"])
                    if parent is None: raise RefusalError(f"Parent bone '{s['parent']}' not found", code="VALIDATION")
                    by_name[s["name"]].parent, by_name[s["name"]].use_connect = parent, bool(s.get("connect", False))
    finally: obj.hide_viewport = hidden
    return _readback(obj, operation, bone_count=len(arm.bones), created_bones=created[:32])


def _point_seg_dist(pt, a, b):
    ab = (b[0] - a[0], b[1] - a[1], b[2] - a[2])
    denom = ab[0] * ab[0] + ab[1] * ab[1] + ab[2] * ab[2]
    if denom <= 1e-12: return math.dist(pt, a)
    t = max(0.0, min(1.0, sum((pt[i] - a[i]) * ab[i] for i in range(3)) / denom))
    return math.dist(pt, (a[0] + t * ab[0], a[1] + t * ab[1], a[2] + t * ab[2]))

def _skin_diagnostics(obj):
    mesh = obj.data
    unweighted = [v.index for v in mesh.vertices if not any(g.weight > 1e-6 for g in v.groups)]
    unw_set = set(unweighted); adj = {i: [] for i in unw_set}
    for e in mesh.edges:
        if e.vertices[0] in unw_set and e.vertices[1] in unw_set:
            adj[e.vertices[0]].append(e.vertices[1]); adj[e.vertices[1]].append(e.vertices[0])
    visited, islands = set(), 0
    for idx in unw_set:
        if idx not in visited:
            islands += 1; stack = [idx]; visited.add(idx)
            while stack:
                for nb in adj[stack.pop()]:
                    if nb not in visited: visited.add(nb); stack.append(nb)
    return {"vertex_count": len(mesh.vertices), "weighted_vertices": len(mesh.vertices) - len(unweighted),
            "unweighted_vertices": len(unweighted), "unweighted_indices_sample": unweighted[:16], "unweighted_islands": islands}

def apply_skin_bind(context, obj, operation):
    params = operation["parameters"]
    mesh, arm_obj = _mesh(context, obj), context.resolve(params["armature"])
    _require_armature(context, arm_obj, "skin_bind")
    bones = [b for b in arm_obj.data.bones if b.use_deform] or list(arm_obj.data.bones)
    if not bones: raise RefusalError("skin_bind armature has 0 bones", code="VALIDATION")
    method = params["method"]
    groups = {b.name: (obj.vertex_groups.get(b.name) or obj.vertex_groups.new(name=b.name)) for b in bones}
    if method != "EMPTY_GROUPS":
        segs = [(b.name, tuple(arm_obj.matrix_world @ b.head_local), tuple(arm_obj.matrix_world @ b.tail_local),
                 max(1e-3, float(getattr(b, "envelope_distance", 0.25)))) for b in bones]
        max_inf, falloff = int(params["max_influences"]), float(params["falloff"])
        for v in mesh.vertices:
            wp = tuple(obj.matrix_world @ v.co)
            scores = [(1.0 / ((d + 1e-4) ** falloff), bn) for bn, h, t, ed in segs
                      for d in (_point_seg_dist(wp, h, t),) if method != "ENVELOPE" or d <= ed]
            if not scores and method != "ENVELOPE": scores = [(1.0, segs[0][0])]
            scores.sort(reverse=True)
            chosen = scores[:1] if method in ("NEAREST_BONE", "VERTEX") else scores[:max_inf]
            tot = sum(w for w, _ in chosen)
            if tot > 1e-12:
                for w, bn in chosen: groups[bn].add([v.index], (w / tot) if params.get("normalize", True) else min(1.0, w), "REPLACE")
    if params.get("add_modifier", True) and not any(m.type == "ARMATURE" and m.object == arm_obj for m in obj.modifiers):
        obj.modifiers.new(name="Armature", type="ARMATURE").object = arm_obj
    return _readback(obj, operation, method=method, groups_created=len(groups), diagnostics=_skin_diagnostics(obj))


def apply_weights_op(context, obj, operation):
    params = operation["parameters"]
    mesh, op, affected = _mesh(context, obj), params["operation"], 0
    if op == "ASSIGN_BY_SELECTOR":
        vg = obj.vertex_groups.get(params["group"]) or obj.vertex_groups.new(name=params["group"])
        idxs = [v.index for v in select_vertices_v2(mesh, params["selector"], world_matrix=obj.matrix_world, obj=obj)]
        vg.add(idxs, float(params["weight"]), "REPLACE"); affected = len(idxs)
    elif op == "NORMALIZE_ALL":
        for v in mesh.vertices:
            if (tot := sum(g.weight for g in v.groups)) > 1e-9:
                for g in v.groups: g.weight /= tot
                affected += 1
    elif op == "LIMIT_TOTAL":
        lim = int(params["limit"])
        for v in mesh.vertices:
            items = sorted(((g.weight, g.group) for g in v.groups), reverse=True)
            for _, gid in items[lim:]: obj.vertex_groups[gid].remove([v.index])
            affected += int(len(items) > lim)
    elif op == "CLEAN":
        th = float(params["threshold"])
        for v in mesh.vertices:
            for g in list(v.groups):
                if g.weight <= th: obj.vertex_groups[g.group].remove([v.index]); affected += 1
    elif op in ("QUANTIZE", "LEVELS"):
        steps, gain, off = int(params["steps"]), float(params["gain"]), float(params["offset"])
        for v in mesh.vertices:
            for g in v.groups:
                g.weight = round(g.weight * steps) / steps if op == "QUANTIZE" else max(0.0, min(1.0, g.weight * gain + off)); affected += 1
    elif op == "SMOOTH":
        adj = {v.index: [] for v in mesh.vertices}
        for e in mesh.edges: adj[e.vertices[0]].append(e.vertices[1]); adj[e.vertices[1]].append(e.vertices[0])
        fac = float(params["factor"])
        vgs = [obj.vertex_groups[params["group"]]] if params.get("group") and params["group"] in obj.vertex_groups else list(obj.vertex_groups)
        for vg in vgs:
            vals = {v.index: next((g.weight for g in v.groups if g.group == vg.index), 0.0) for v in mesh.vertices}
            for _ in range(int(params["iterations"])):
                vals = {i: w * (1.0 - fac) + (sum(vals[n] for n in adj[i]) / len(adj[i]) if adj[i] else w) * fac for i, w in vals.items()}
            for i, w in vals.items():
                if w > 1e-6: vg.add([i], w, "REPLACE"); affected += 1
    elif op == "MIRROR":
        kd = KDTree(len(mesh.vertices))
        for v in mesh.vertices: kd.insert(v.co, v.index)
        kd.balance()
        vgs = [obj.vertex_groups[params["group"]]] if params.get("group") and params["group"] in obj.vertex_groups else list(obj.vertex_groups)
        snapshots = [(vg.name, {v.index: next((g.weight for g in v.groups if g.group == vg.index), 0.0) for v in mesh.vertices}) for vg in vgs]
        for vg_name, wmap in snapshots:
            dst = obj.vertex_groups.get(_mirror_bone_name(vg_name) or vg_name) or obj.vertex_groups.new(name=_mirror_bone_name(vg_name) or vg_name)
            for v in mesh.vertices:
                if (w := wmap.get(v.index, 0.0)) > 1e-6 and (_mir := kd.find((-v.co[0], v.co[1], v.co[2]))[1]) is not None:
                    dst.add([_mir], w, "REPLACE"); affected += 1
    elif op == "TRANSFER":
        src = context.resolve(params["source_object"]); src_mesh = _mesh(context, src, readonly=True)
        kd = KDTree(len(src_mesh.vertices))
        for v in src_mesh.vertices: kd.insert(src.matrix_world @ v.co, v.index)
        kd.balance()
        for v in mesh.vertices:
            if (nearest := kd.find(obj.matrix_world @ v.co)[1]) is None: continue
            for g in src_mesh.vertices[nearest].groups:
                name = src.vertex_groups[g.group].name
                (obj.vertex_groups.get(name) or obj.vertex_groups.new(name=name)).add([v.index], g.weight, "REPLACE"); affected += 1
    return _readback(obj, operation, weights_operation=op, affected=affected)


def _driver_mod_specs(scale, offset, clamp):
    mods = []
    if scale is not None or offset is not None:
        mods.append({"type": "GENERATOR", "mode": "POLYNOMIAL", "poly_order": 1, "use_additive": False, "mute": False,
                     "coefficients": [0.0 if offset is None else float(offset), 1.0 if scale is None else float(scale)]})
    if clamp is not None and (clamp[0] is not None or clamp[1] is not None):
        mods.append({"type": "LIMITS", "mute": False, "use_min_y": clamp[0] is not None, "use_max_y": clamp[1] is not None,
                     "min_y": 0.0 if clamp[0] is None else float(clamp[0]), "max_y": 0.0 if clamp[1] is None else float(clamp[1])})
    return mods


def apply_driver_set(context, obj, operation):
    params = operation["parameters"]
    op, anim, target_key = params["operation"], obj.animation_data, operation["target"]
    if op == "DELETE_INVALID":
        removed_ch = []
        for fc in list(anim.drivers) if anim is not None else ():
            if not getattr(fc.driver, "is_valid", True):
                removed_ch.append((fc.data_path, int(fc.array_index))); anim.drivers.remove(fc)
        v330_driver_commit.record_touched_channels(context.extras, target_key, removed_ch)
        context.extras.setdefault("v330_drivers", {})[target_key] = True
        return _readback(obj, operation, removed_invalid=len(removed_ch))
    try: rna_rules.screen_path(params["data_path"], struct=True)
    except rna_rules.PropertyPathError as exc: raise RefusalError(str(exc), code="UNSUPPORTED") from exc
    dpath, idx = _bone_data_path(params.get("bone"), params["data_path"]), int(params["index"])
    if op == "REMOVE":
        existing = [(fc.data_path, int(fc.array_index)) for fc in (anim.drivers if anim is not None else ())
                    if fc.data_path == dpath and (idx < 0 or int(fc.array_index) == idx)]
        ok = obj.driver_remove(dpath, idx) if idx >= 0 else obj.driver_remove(dpath)
        v330_driver_commit.record_touched_channels(context.extras, target_key, existing or ([(dpath, idx)] if idx >= 0 else []))
        context.extras.setdefault("v330_drivers", {})[target_key] = True
        return _readback(obj, operation, data_path=dpath, removed=bool(ok))
    expr, scale, offset, clamp = params.get("expression"), params.get("scale"), params.get("offset"), params.get("clamp")
    drv_type = params.get("driver_type") or ("SCRIPTED" if expr is not None else "AVERAGE")
    var_names = [v["name"] for v in params.get("variables", ())]
    canonical_expr = None
    if drv_type == "SCRIPTED":
        try: canonical_expr = validate_simple_driver_expr(expr, var_names=var_names)
        except ValueError as exc: raise RefusalError(str(exc), code="UNSUPPORTED") from exc
    elif expr is not None:
        raise RefusalError(f"driver_set expression requires driver_type='SCRIPTED', got {drv_type}", code="VALIDATION")
    if clamp is not None and clamp[0] is not None and clamp[1] is not None and float(clamp[0]) > float(clamp[1]):
        raise RefusalError("driver_set clamp requires min <= max", code="VALIDATION")
    for vspec in params.get("variables", ()):
        if vspec["type"] == "SINGLE_PROP":
            try: rna_rules.screen_path(vspec["data_path"], struct=True)
            except rna_rules.PropertyPathError as exc: raise RefusalError(str(exc), code="UNSUPPORTED") from exc
    prev_ch = {(fc.data_path, int(fc.array_index)) for fc in (anim.drivers if anim is not None else ())
               if fc.data_path == dpath and (idx < 0 or int(fc.array_index) == idx)}
    had_anim, prev_snaps = v330_driver_commit._snapshot_drivers(obj, channels=prev_ch) if prev_ch else (anim is not None, [])
    v330_driver_commit.remove_matching_drivers(obj, dpath, idx)
    def _rollback_stage(extra_ch=()):
        v330_driver_commit._restore_drivers(obj, had_anim, prev_snaps, {}, channels=prev_ch | set(extra_ch), preserve_use_self=True)
    try: fc = obj.driver_add(dpath, idx) if idx >= 0 else obj.driver_add(dpath)
    except (TypeError, RuntimeError) as exc:
        _rollback_stage()
        raise RefusalError(f"driver_set could not add driver on '{dpath}': {exc}", code="VALIDATION") from exc
    fcurves = fc if isinstance(fc, list) else [fc]
    added_ch = [(it.data_path, int(it.array_index)) for it in fcurves]
    owned_uids = {int(b.session_uid) for b in getattr(context, "owned_ids", ()) if b is not None}
    inside = lambda block: int(block.session_uid) in owned_uids  # noqa: E731
    for item in fcurves:
        drv = item.driver
        drv.type, drv.use_self = drv_type, False
        for old_v in list(drv.variables): drv.variables.remove(old_v)
        for vspec in params.get("variables", ()):
            dv = drv.variables.new(); dv.name, dv.type = vspec["name"], vspec["type"]
            t0 = dv.targets[0]; t0.id = context.resolve(vspec["target"])
            if vspec["type"] == "SINGLE_PROP": t0.data_path = vspec["data_path"]
            else:
                if vspec.get("bone_target"): t0.bone_target = vspec["bone_target"]
                t0.transform_type, t0.transform_space = vspec["transform_type"], vspec["transform_space"]
                if len(dv.targets) > 1 and vspec["type"] in ("LOC_DIFF", "ROTATION_DIFF"):
                    dv.targets[1].transform_space = vspec["transform_space"]
                if vspec.get("target2") and len(dv.targets) > 1:
                    dv.targets[1].id = context.resolve(vspec["target2"])
                    if vspec.get("bone_target2"): dv.targets[1].bone_target = vspec["bone_target2"]
        if canonical_expr is not None:
            drv.expression = canonical_expr
            if drv.expression != canonical_expr:
                _rollback_stage(added_ch)
                raise RefusalError("driver_set expression was truncated or rejected by Blender", code="VALIDATION")
        v330_driver_commit._restore_fmodifiers(item, _driver_mod_specs(scale, offset, clamp))
        simple_ok = drv_type != "SCRIPTED" or (not bool(getattr(drv, "use_self", False)) and bool(getattr(drv, "is_simple_expression", False)))
        prob = None if simple_ok else "an expression rejected by Blender's C simple-expression evaluator"
        st_prob, _named = driver_rules.stage_problem(item, obj, inside) if prob is None else (prob, None)
        if st_prob is not None:
            _rollback_stage(added_ch)
            raise RefusalError(f"driver_set refused non-native or out-of-stage driver: {st_prob}", code="UNSUPPORTED")
    v330_driver_commit.record_touched_channels(context.extras, target_key, added_ch)
    context.extras.setdefault("v330_drivers", {})[target_key] = True
    rb = {"data_path": dpath, "driver_type": drv_type, "driver_count": len(fcurves), "scale": scale, "offset": offset,
          "is_simple_expression": bool(getattr(fcurves[0].driver, "is_simple_expression", False)) if fcurves else False,
          "clamp": list(clamp) if clamp is not None else None}
    if canonical_expr is not None: rb["expression"] = canonical_expr
    return _readback(obj, operation, **rb)


def _apply_pose_rotation(pb, rot_xyz):
    mode, eu = getattr(pb, "rotation_mode", "XYZ"), Euler(rot_xyz, "XYZ")
    if mode == "QUATERNION": pb.rotation_quaternion = eu.to_quaternion(); return "rotation_quaternion"
    if mode == "AXIS_ANGLE": ax, ang = eu.to_quaternion().to_axis_angle(); pb.rotation_axis_angle = (ang, ax.x, ax.y, ax.z); return "rotation_axis_angle"
    pb.rotation_euler = eu.to_matrix().to_euler(mode) if mode != "XYZ" else rot_xyz
    return "rotation_euler"

def apply_keyframes_set(context, obj, operation):
    params = operation["parameters"]
    mode, bag, written = params["mode"], _ensure_channelbag(context, obj, operation["target"]), 0
    if mode in ("TABLE", "EXPR"):
        dpath, idx = _bone_data_path(params.get("bone"), params["data_path"]), max(0, int(params["index"]))
        fc = bag.fcurves.find(dpath, index=idx) or bag.fcurves.new(data_path=dpath, index=idx)
        rows = params["keys"]
        if mode == "EXPR":
            compiled = compile_expr(params["expr"], allowed_vars=("frame", "t", "i", "n", "fps"), require_prefix=True)
            f0, f1, st, fps = int(params["frame_start"]), int(params["frame_end"]), int(params["step"]), float(context.scene.render.fps)
            frames = list(range(f0, f1 + 1, st))
            rows = [[fr, compiled.eval({"frame": float(fr), "t": (fr - f0) / max(1.0, float(f1 - f0)), "i": float(i), "n": float(max(1, len(frames))), "fps": fps}),
                     params["interpolation"], params["easing"]] for i, fr in enumerate(frames)]
        for row in rows:
            kp = fc.keyframe_points.insert(float(row[0]), float(row[1]), options={"FAST"})
            kp.interpolation, kp.easing = row[2] if len(row) >= 3 else params["interpolation"], row[3] if len(row) >= 4 else params["easing"]
            written += 1
        fc.update()
        return _readback(obj, operation, mode=mode, data_path=dpath, keyframes_written=written)
    if mode == "POSE_KEY":
        _require_armature(context, obj, "keyframes_set POSE_KEY")
        pb_list = context.extras.setdefault("posed_bones", {}).setdefault(operation["target"], [])
        pc_map = context.extras.setdefault("posed_channels", {}).setdefault(operation["target"], {})
        for item in params["pose_bones"]:
            pb, frame = _require_pose_bone(obj, item["bone"]), float(item["frame"])
            rot_chan = {"QUATERNION": "rotation_quaternion", "AXIS_ANGLE": "rotation_axis_angle"}.get(getattr(pb, "rotation_mode", "XYZ"), "rotation_euler")
            if item.get("location") is not None: pb.location = item["location"]
            if item.get("rotation") is not None: rot_chan = _apply_pose_rotation(pb, item["rotation"])
            if item.get("scale") is not None: pb.scale = item["scale"]
            raw_chans = [str(c).lower() for c in (item.get("channels") or ())]
            chans = [(rot_chan if c in ("rotation_euler", "rotation_quaternion", "rotation_axis_angle") else c) for c in raw_chans]
            if not chans: chans = [a for k, a in (("location", "location"), ("rotation", rot_chan), ("scale", "scale")) if item.get(k) is not None] or ["location"]
            if pb.name not in pb_list: pb_list.append(pb.name)
            p_chans = pc_map.setdefault(pb.name, [])
            for ch in chans:
                if ch not in p_chans: p_chans.append(ch)
                dp = _bone_data_path(pb.name, ch)
                for c_idx, val in enumerate(list(getattr(pb, ch))):
                    fc = bag.fcurves.find(dp, index=c_idx) or bag.fcurves.new(data_path=dp, index=c_idx)
                    fc.keyframe_points.insert(frame, float(val), options={"FAST"}).interpolation = params["interpolation"]
                    fc.update(); written += 1
        return _readback(obj, operation, mode=mode, keyframes_written=written)
    dpath, idx = _bone_data_path(params.get("bone"), params["data_path"]), max(0, int(params["index"]))
    fc = bag.fcurves.find(dpath, index=idx)
    if fc is None: raise RefusalError(f"No F-Curve '{dpath}[{idx}]' found for fmodifier_add", code="VALIDATION")
    fmod = fc.modifiers.new(type=params["fmodifier_type"])
    if params.get("fmodifier_settings"): generic_settings.apply(context, obj, fmod, params["fmodifier_settings"], "fcurve modifier")
    return _readback(obj, operation, mode=mode, data_path=dpath, fmodifier=fmod.type)


_DISPATCH = {"bone_constraint_manage": apply_bone_constraint_manage, "ik_setup": apply_ik_setup,
             "bones_from_data": apply_bones_from_data, "skin_bind": apply_skin_bind,
             "weights_op": apply_weights_op, "driver_set": apply_driver_set, "keyframes_set": apply_keyframes_set}


def apply_v330_rig_anim_op(context, obj, operation):
    fn = _DISPATCH.get(operation["kind"])
    return fn(context, obj, operation) if fn is not None else None
