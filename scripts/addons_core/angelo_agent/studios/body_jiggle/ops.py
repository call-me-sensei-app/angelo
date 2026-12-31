# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live execution engine for Angelo v4.0.0 Body Jiggle Studio (``body_jiggle_ops`` + interactive TEST_BOUNCE)."""

import math
import time
import uuid
import numpy as np

try:
    import bpy
    from mathutils import Matrix, Quaternion, Vector
except ImportError:  # Host unit tests outside Blender.
    bpy = None
    Matrix = Quaternion = Vector = None

from ...refusal_codes import RefusalError
from ...ui_text import iface_, n_
from .._shared.validation import make_measured_receipt
from . import bake as bj_bake, coupled_ipc as bj_coupled, export as bj_export, gn_builder, regions as bj_regions, sample as bj_sample, solver as bj_solver, weights as bj_weights
from .spec import (
    JIGGLE_LAYER_NAME,
    JIGGLE_MODIFIER_NAME,
    REGION_KEYS,
    REGION_SPECS,
    STATE_VERSION,
    resolve_region_params,
)

# In-memory anchor trajectory cache keyed by armature session_uid -> {hash, regions_sig, sample_data}
_TRAJECTORY_CACHE = {}

# Active interactive TEST_BOUNCE timer state (restored on exit, load_pre, and save_pre!)
_BOUNCE_PREVIEW = None

_OVERRIDE_KEYS = (
    "amount", "frequency_hz", "damping_ratio", "gravity_scale",
    "squash_strength", "tilt_share", "limit_scale", "asymmetry",
)


def _normalize_envelope_target(scene, operation_target):
    """Treat envelope ``operation['target']`` as an object name only when it is not a Scene handle."""
    if not isinstance(operation_target, str) or not operation_target.strip():
        return None
    if operation_target.startswith("scn:"):
        return None
    if scene is not None and operation_target == getattr(scene, "name", None):
        return None
    return operation_target


def _resolve_armature_and_body(
    scene,
    params,
    *,
    operation_target=None,
    allow_active_fallback=True,
    use_saved_garments=False,
):
    """Resolve ``(arm_obj, body_obj, garments)`` strictly honoring explicit names & ``operation['target']``."""
    arm_ref = params.get("armature")
    tgt_ref = params.get("target_object")
    op_tgt = _normalize_envelope_target(scene, operation_target)

    if not arm_ref and not tgt_ref and op_tgt:
        tgt_ref = op_tgt

    arm_obj = None
    body_obj = None
    if isinstance(arm_ref, str) and arm_ref.strip():
        arm_obj = scene.objects.get(arm_ref)
        if arm_obj is None:
            raise RefusalError(
                f"Armature '{arm_ref}' was not found in the active scene.",
                code="VALIDATION",
                details={"reason": "NOT_FOUND", "field": "armature", "name": arm_ref},
            )
        if arm_obj.type != "ARMATURE":
            raise RefusalError(
                f"Object '{arm_ref}' is type '{arm_obj.type}', expected ARMATURE.",
                code="VALIDATION",
                details={"reason": "WRONG_TYPE", "field": "armature", "name": arm_ref},
            )

    if isinstance(tgt_ref, str) and tgt_ref.strip():
        t_obj = scene.objects.get(tgt_ref)
        if t_obj is None:
            raise RefusalError(
                f"Target object '{tgt_ref}' was not found in the active scene.",
                code="VALIDATION",
                details={"reason": "NOT_FOUND", "field": "target_object", "name": tgt_ref},
            )
        if t_obj.type == "ARMATURE":
            if arm_obj is None:
                arm_obj = t_obj
            elif arm_obj != t_obj:
                raise RefusalError(
                    f"Target '{tgt_ref}' is a different armature than armature='{arm_obj.name}'.",
                    code="VALIDATION",
                    details={"reason": "CONFLICTING_TARGET"},
                )
        elif t_obj.type == "MESH":
            body_obj = t_obj
        else:
            raise RefusalError(
                f"Target object '{tgt_ref}' is type '{t_obj.type}', expected MESH or ARMATURE.",
                code="VALIDATION",
                details={"reason": "WRONG_TYPE", "field": "target_object", "name": tgt_ref},
            )

    if arm_obj is None and body_obj is not None:
        arm_obj = bj_sample.find_armature_for_mesh(body_obj)

    if arm_obj is None and allow_active_fallback and bpy is not None and not arm_ref and not tgt_ref:
        vl = getattr(bpy.context, "view_layer", None)
        active = getattr(getattr(vl, "objects", None), "active", None)
        if active is not None:
            if active.type == "ARMATURE":
                arm_obj = active
            elif active.type == "MESH":
                # Use active mesh only to locate its driving armature; let saved body or choose_body_mesh pick the body
                # so selecting a shirt/garment never replaces the real body mesh!
                arm_obj = bj_sample.find_armature_for_mesh(active)

    state = bj_sample.read_jiggle_state(arm_obj) if arm_obj is not None else None

    if arm_obj is not None and body_obj is not None:
        # Validate that an explicit mesh target is actually driven by arm_obj!
        if not bj_sample.mesh_driven_by_armature(body_obj, arm_obj):
            raise RefusalError(
                f"Mesh '{body_obj.name}' is not driven by armature '{arm_obj.name}'.",
                code="VALIDATION",
                details={"reason": "NOT_DRIVEN_BY_ARMATURE", "mesh": body_obj.name, "armature": arm_obj.name},
            )
        # If an explicit target happens to be one of the rig's saved garments (e.g. user ran with shirt targeted),
        # resolve to the saved body mesh instead of clobbering the body with a garment.
        if state is not None:
            saved_body = bj_sample.find_mesh_by_uid_or_name(
                scene, state.get("body_uid"), state.get("body_object"), arm_obj=arm_obj,
            )
            saved_g_uids = set((state.get("garment_uids") or {}).values())
            saved_g_names = set(state.get("garments") or ())
            if saved_body is not None and body_obj != saved_body and (
                body_obj.name in saved_g_names or body_obj.get(bj_sample.JIGGLE_MESH_UID_PROP) in saved_g_uids
            ):
                body_obj = saved_body

    if arm_obj is not None and body_obj is None:
        if state is not None:
            body_obj = bj_sample.find_mesh_by_uid_or_name(
                scene, state.get("body_uid"), state.get("body_object"), arm_obj=arm_obj,
            )
        if body_obj is None:
            body_obj = bj_sample.choose_body_mesh(scene, arm_obj)

    # Garments: explicit parameter wins (including explicit [] = zero garments);
    # else reuse saved garments on update/adjust/remove; else auto-discover
    explicit_garments = params.get("garments")
    if isinstance(explicit_garments, (list, tuple)):
        for gref in explicit_garments:
            if isinstance(gref, str) and gref not in scene.objects:
                raise RefusalError(
                    f"Garment mesh '{gref}' was not found in the active scene.",
                    code="VALIDATION",
                    details={"reason": "NOT_FOUND", "field": "garments", "name": gref},
                )
        garments = (
            bj_sample.resolve_garments_for_rig(scene, arm_obj, body_obj, explicit_garments=explicit_garments)
            if len(explicit_garments) > 0 else []
        )
    elif use_saved_garments and state is not None:
        garments = []
        seen = {body_obj.name} if body_obj is not None else set()
        saved_uids = state.get("garment_uids") or {}
        saved_names = list(state.get("garments") or ())
        for gnm in saved_names:
            go = bj_sample.find_mesh_by_uid_or_name(scene, saved_uids.get(gnm), gnm, arm_obj=arm_obj)
            if go is None:
                # Allow saved loose garments in COUPLED_IPC mode that are not bound to an Armature modifier
                go = bj_sample.find_mesh_by_uid_or_name(scene, saved_uids.get(gnm), gnm, arm_obj=None)
            if go is not None and go.name not in seen:
                seen.add(go.name)
                garments.append(go)
    else:
        garments = bj_sample.resolve_garments_for_rig(scene, arm_obj, body_obj, explicit_garments=())
    return arm_obj, body_obj, garments


def _check_armature_state_writable(arm_obj):
    if arm_obj is None:
        return
    if arm_obj.library is not None or (arm_obj.override_library is not None and not getattr(arm_obj, "is_editable", True)):
        raise RefusalError(
            f"Armature '{arm_obj.name}' is linked/non-editable and cannot store Body Jiggle state.",
            code="READ_ONLY",
            details={"reason": "ARMATURE_LINKED"},
        )


def _check_mesh_writable_for_mesh_mode(meshes):
    for o in meshes:
        if o is None or o.type != "MESH":
            continue
        if o.library is not None or (o.override_library is not None and not getattr(o, "is_editable", True)):
            raise RefusalError(f"Mesh object '{o.name}' is linked/non-editable and cannot receive Body Jiggle modifier.", code="READ_ONLY")
        if o.data is None or o.data.library is not None or o.data.override_library is not None:
            raise RefusalError(f"Mesh data on '{o.name}' is linked or library-overridden; cannot write weight attributes.", code="READ_ONLY")


def _check_mesh_writable_for_bone_mode(meshes):
    for o in meshes:
        if o is None or o.type != "MESH":
            continue
        if o.library is not None or o.data is None or o.data.library is not None:
            raise RefusalError(f"Mesh '{o.name}' is linked and cannot receive Bone-mode weights.", code="READ_ONLY")


def _apply_region_overrides(regions_dict, overrides_list, body_height):
    """Apply explicit region adjustments (enabled, center_offset [world delta], radii, radius_scale)."""
    if not overrides_list:
        return regions_dict
    out = {k: dict(v) for k, v in regions_dict.items()}
    for item in overrides_list:
        if not isinstance(item, dict):
            continue
        rkey = str(item.get("region") or "").upper()
        if rkey not in out:
            continue
        reg = dict(out[rkey])
        if item.get("enabled") is not None:
            reg["enabled"] = bool(item["enabled"])
            if reg["enabled"]:
                reg["needs_check"] = False
        if item.get("center_offset") is not None and len(item["center_offset"]) == 3:
            off = [float(x) for x in item["center_offset"]]
            reg["base_world"] = [round(reg["base_world"][i] + off[i], 6) for i in range(3)]
            reg["apex_world"] = [round(reg["apex_world"][i] + off[i], 6) for i in range(3)]
            reg["needs_check"] = False
        if item.get("radii") is not None and len(item["radii"]) == 3:
            rads = [max(0.008, float(x)) for x in item["radii"]]
            reg["radii"] = [round(x, 6) for x in rads]
            reg["radius_mean"] = round(0.5 * (rads[0] + rads[2]), 6)
            reg["needs_check"] = False
        elif item.get("radius_scale") is not None:
            sc = max(0.25, min(3.0, float(item["radius_scale"])))
            rads = [max(0.008, float(x) * sc) for x in reg["radii"]]
            reg["radii"] = [round(x, 6) for x in rads]
            reg["radius_mean"] = round(0.5 * (rads[0] + rads[2]), 6)
            reg["needs_check"] = False
        out[rkey] = reg
    return out


def _is_ue_mannequin_rig(arm_obj):
    if arm_obj is None or arm_obj.type != "ARMATURE":
        return False
    bnames = {b.name.lower() for b in arm_obj.data.bones}
    return {"pelvis", "spine_01", "spine_02", "thigh_l", "upperarm_l"}.issubset(bnames)


def _has_flesh_modifier(meshes):
    return any(any(m.type == "FLESH" for m in o.modifiers) for o in meshes if o is not None and o.type == "MESH")


def _regions_geom_sig(regions_dict):
    parts = []
    for rkey in REGION_KEYS:
        r = regions_dict.get(rkey) or {}
        parts.append((
            rkey, bool(r.get("enabled", False)), r.get("anchor_bone", ""),
            tuple(round(float(x), 4) for x in r.get("base_world", (0, 0, 0))),
            tuple(round(float(x), 4) for x in r.get("apex_world", (0, 0, 0))),
        ))
    return repr(parts)


def _get_or_sample_trajectories(scene, arm_obj, regions_dict, frame_start, frame_end, *, force_resample=False):
    anc_bones = sorted({r.get("anchor_bone", "") for r in regions_dict.values() if r.get("enabled") and r.get("anchor_bone")})
    anim_hash = bj_sample.compute_anchor_animation_hash(scene, arm_obj, anc_bones, frame_start, frame_end)
    reg_sig = _regions_geom_sig(regions_dict)
    uid = int(getattr(arm_obj, "session_uid", id(arm_obj)))
    cached = _TRAJECTORY_CACHE.get(uid)
    if (
        not force_resample
        and cached is not None
        and cached.get("anim_hash") == anim_hash
        and cached.get("reg_sig") == reg_sig
    ):
        return cached["data"], anim_hash, True
    data = bj_sample.sample_anchor_trajectories(scene, arm_obj, regions_dict, frame_start, frame_end)
    _TRAJECTORY_CACHE[uid] = {"anim_hash": anim_hash, "reg_sig": reg_sig, "data": data}
    return data, anim_hash, False


def _solve_all_regions(sample_data, regions_dict, preset, support, overrides, *, body_height, loop, bone_info=None, flesh_attenuation=0.35, has_flesh=False):
    solved = {}
    squash_atten = (1.0 - float(flesh_attenuation)) if has_flesh else 1.0
    unit_scale = float(sample_data.get("unit_scale", 1.0))
    for rkey in REGION_KEYS:
        reg = regions_dict.get(rkey)
        if not reg or not reg.get("enabled", False):
            continue
        if rkey not in sample_data["positions"]:
            continue
        p = resolve_region_params(rkey, preset=preset, support=support, overrides=overrides)
        binfo = (bone_info or {}).get(rkey) or {}
        allow_trans = not bool(binfo.get("connected", False))
        allow_scale = bool(binfo.get("axes_aligned", True))
        sol = bj_solver.solve_region_trajectory(
            sample_data["positions"][rkey],
            sample_data["rotations"][rkey],
            sample_data["rest_rotations"][rkey],
            p,
            fps=sample_data["fps"],
            body_height=body_height,
            radius=float(reg.get("radius_mean", 0.06)),
            lever_length=float(reg.get("lever_length", 0.06)),
            medial_gap=float(reg.get("medial_gap", 0.03)),
            medial_sign=reg.get("medial_sign"),
            unit_scale=unit_scale,
            loop=loop,
            allow_translate=allow_trans,
            allow_scale=allow_scale,
            squash_atten=squash_atten,
        )
        solved[rkey] = sol
    return solved


def _format_region_summary(regions_dict, bone_info=None):
    binfo_map = bone_info or {}
    out = {}
    for k in REGION_KEYS:
        r = (regions_dict or {}).get(k)
        if not r:
            continue
        out[k] = {
            "enabled": bool(r.get("enabled", False)),
            "classification": r.get("classification"),
            "needs_check": bool(r.get("needs_check", False)),
            "anchor_bone": r.get("anchor_bone"),
            "bone_name": binfo_map.get(k, {}).get("bone_name") or r.get("existing_bone"),
            "base_world": list(r.get("base_world") or ()),
            "apex_world": list(r.get("apex_world") or ()),
            "radii": list(r.get("radii") or ()),
            "radius_mean": r.get("radius_mean"),
            "lever_length": r.get("lever_length"),
        }
    return out


def preflight_body_jiggle_staged(scene, params, *, operation_target=None, planned_mode=None):
    """Shared read-only preflight used by PREVIEW staging and dry_run=True to fail fast before commit."""
    op = str(params.get("operation") or "INSPECT").upper()
    if op in ("INSPECT", "TEST_BOUNCE"):
        return {"will_create": [], "warnings": [], "mode": None}

    arm_obj, body_obj, garments = _resolve_armature_and_body(
        scene, params, operation_target=operation_target, allow_active_fallback=False,
        use_saved_garments=(op in ("UPDATE", "ADJUST_REGIONS", "REMOVE")),
    )
    if arm_obj is None:
        raise RefusalError(
            "Body Jiggle requires a rigged character armature (pass armature or target_object).",
            code="VALIDATION",
            details={"reason": "NOT_FOUND"},
        )
    if op in ("SETUP", "UPDATE", "ADJUST_REGIONS") and body_obj is None:
        raise RefusalError(
            f"No character mesh driven by armature '{arm_obj.name}' was found.",
            code="VALIDATION",
            details={"reason": "MISSING_MESH"},
        )

    prev_state = bj_sample.read_jiggle_state(arm_obj)
    if op == "EXPORT_PHYSICS":
        if not prev_state and not planned_mode:
            raise RefusalError(
                f"Armature '{arm_obj.name}' has no Body Jiggle setup; run SETUP first.",
                code="CHECK_FAILED",
                details={"reason": "NOT_CONFIGURED"},
            )
        cur_mode = str(planned_mode or (prev_state or {}).get("mode", "MESH")).upper()
        emode = str(params.get("export_mode") or "RUNTIME").upper()
        if cur_mode != "BONE":
            raise RefusalError(
                f"{emode} physics export requires Bone mode (current mode is '{cur_mode}'). "
                "Run UPDATE with mode='BONE' first; Angelo never converts your rig silently.",
                code="CHECK_FAILED",
                details={"reason": "REQUIRES_BONES"},
            )
        return {"will_create": [], "warnings": [], "mode": cur_mode, "armature": arm_obj.name}

    if op == "REMOVE":
        _check_armature_state_writable(arm_obj)
        return {"will_create": [], "warnings": [], "mode": (prev_state or {}).get("mode"), "armature": arm_obj.name}

    # SETUP / UPDATE / ADJUST_REGIONS
    _check_armature_state_writable(arm_obj)
    raw_mode = str(params.get("mode") or ("AUTO" if not prev_state else prev_state.get("mode", "MESH"))).upper()
    mode = (prev_state.get("mode", "MESH") if prev_state else "MESH") if raw_mode == "AUTO" else raw_mode
    all_meshes = [o for o in ([body_obj] + list(garments)) if o is not None]
    if mode in ("MESH", "COUPLED_IPC"):
        _check_mesh_writable_for_mesh_mode(all_meshes)
        if mode == "COUPLED_IPC":
            from ...ipc_physics_bridge import ipc_backend_info
            if not ipc_backend_info().get("available"):
                raise RefusalError(
                    "COUPLED_IPC mode requires Angelo's native Exact IPC solver (bf_intern_angelo_deformable); "
                    "use mode='MESH' or mode='BONE' instead.",
                    code="UNSUPPORTED",
                    details={"reason": "IPC_UNAVAILABLE"},
                )
    else:
        _check_mesh_writable_for_bone_mode(all_meshes)
        bj_bake.preflight_bone_mode(
            arm_obj,
            (prev_state or {}).get("regions") or {},
            existing_injected=(prev_state or {}).get("injected_bones") or (),
        )

    will_create = []
    if mode == "MESH":
        if not prev_state or prev_state.get("mode") != "MESH":
            will_create.append(f"{arm_obj.name}_JiggleProxies")
            will_create.append(f"{arm_obj.name}_Angelo_JiggleMesh")
    elif mode == "COUPLED_IPC":
        will_create.append(f"{arm_obj.name}_JiggleProxies")
        for mo in all_meshes:
            will_create.append(f"{arm_obj.name}_{mo.name}_JiggleIPC_Bake")
    else:
        for rk in REGION_KEYS:
            bn = REGION_SPECS[rk]["bone_name"]
            if bn not in arm_obj.data.bones:
                will_create.append(f"{arm_obj.name}:{bn}")
    return {
        "will_create": will_create,
        "warnings": [],
        "mode": mode,
        "armature": arm_obj.name,
        "body_object": body_obj.name if body_obj else None,
        "garments": [g.name for g in garments],
    }


def inspect_body_jiggle(scene, params, *, operation_target=None, allow_active_fallback=True):
    """Read-only inspection of Body Jiggle configuration, staleness, and auto-detected regions."""
    arm_obj, body_obj, garments = _resolve_armature_and_body(
        scene, params, operation_target=operation_target, allow_active_fallback=allow_active_fallback,
        use_saved_garments=True,
    )
    if arm_obj is None:
        return {
            "configured": False,
            "armature": None,
            "body_object": body_obj.name if body_obj else None,
            "garments": [g.name for g in garments],
            "note": "Select a rigged character mesh or armature to inspect or set up Body Jiggle.",
        }

    state = bj_sample.read_jiggle_state(arm_obj)
    if state is not None:
        regions_w = bj_sample.resolve_regions_to_world(arm_obj, state.get("regions") or {})
        anc_bones = sorted({
            r.get("anchor_bone", "")
            for r in regions_w.values()
            if r.get("enabled") and r.get("anchor_bone")
        })
        fs = int(state.get("frame_start", scene.frame_start))
        fe = int(state.get("frame_end", scene.frame_end))
        live_hash = bj_sample.compute_anchor_animation_hash(scene, arm_obj, anc_bones, fs, fe)
        anim_changed = live_hash != state.get("anim_hash")
        all_meshes = [o for o in ([body_obj] + garments) if o is not None]
        return {
            "configured": True,
            "setup_uid": state.get("setup_uid"),
            "armature": arm_obj.name,
            "body_object": body_obj.name if body_obj else state.get("body_object"),
            "garments": [g.name for g in garments],
            "mode": state.get("mode", "MESH"),
            "preset": state.get("preset", "NATURAL"),
            "support": state.get("support", "NONE"),
            "amount": float(state.get("amount", 1.0)),
            "loop": bool(state.get("loop", False)),
            "cloth_fabric": state.get("cloth_fabric"),
            "fabric_zone_mode": state.get("fabric_zone_mode"),
            "frame_start": fs,
            "frame_end": fe,
            "animation_changed": bool(anim_changed),
            "has_flesh": _has_flesh_modifier(all_meshes),
            "regions": _format_region_summary(regions_w, state.get("bone_info")),
            "metrics": state.get("metrics") or {},
            "warnings": state.get("warnings") or [],
        }

    # Not configured yet: run dry detection so user/agent can preview regions & existing bones
    det = None
    if body_obj is not None:
        verts_w, _nrms = bj_sample.read_mesh_rest_arrays(body_obj)
        bones_w, deform_flags = bj_sample.read_armature_bones_world(arm_obj)
        det = bj_regions.detect_body_regions(
            verts_w, bones_w,
            enable_breast=bool(params.get("enable_breast", True)),
            enable_glute=bool(params.get("enable_glute", True)),
            force_enable=bool(params.get("force_enable", False)),
            deform_flags=deform_flags,
        )
    return {
        "configured": False,
        "armature": arm_obj.name,
        "body_object": body_obj.name if body_obj else None,
        "garments": [g.name for g in garments],
        "recommended_mode": "MESH",
        "existing_jiggle_bones": (det or {}).get("existing_jiggle_bones", {}),
        "detection": {
            "body_height": (det or {}).get("body_height"),
            "breast_classification": (det or {}).get("breast_classification"),
            "glute_classification": (det or {}).get("glute_classification"),
            "skirt_detected": (det or {}).get("skirt_detected", False),
            "anchor_bones": (det or {}).get("anchor_bones", {}),
            "regions": _format_region_summary((det or {}).get("regions") or {}),
        } if det else None,
        "warnings": (det or {}).get("warnings", []),
    }


def _collect_overrides(params, prev_overrides=None, *, is_update=False):
    """Collect physics overrides; SETUP starts fresh and explicit None clears saved overrides."""
    ov = dict(prev_overrides or {}) if is_update else {}
    for k in _OVERRIDE_KEYS:
        if k in params:
            if params[k] is None:
                ov.pop(k, None)
            else:
                ov[k] = params[k]
    return ov


def _restore_mesh_backups_for_state(scene, state, *, arm_obj=None, delete_injected_groups=True, handled_out=None):
    """Restore backed-up weights for every mesh tracked by ``state`` using armature-scoped UID lookup + topology check.

    Returns ``(restored_vertices, unresolved_meshes, warnings)``.
    """
    st = state or {}
    setup_uid = st.get("setup_uid") or ""
    injected = tuple(st.get("injected_bones") or ()) if delete_injected_groups else ()
    backed_uids = set(st.get("backed_up_mesh_uids") or ())
    restored = 0
    unresolved = []
    warnings = []

    mesh_entries = []
    body_uid = st.get("body_uid") or ""
    if body_uid or st.get("body_object"):
        mesh_entries.append((body_uid, st.get("body_object")))
    g_uids = st.get("garment_uids") or {}
    for gnm in (st.get("garments") or ()):
        guid = g_uids.get(gnm) or ""
        mesh_entries.append((guid, gnm))

    legacy_backups = st.get("weight_backups") or {}
    handled_objs = set()
    restored_names = set()

    for m_uid, m_name in mesh_entries:
        expects_backup = bool((m_uid and m_uid in backed_uids) or (m_name in legacy_backups))
        mo = bj_sample.find_mesh_by_uid_or_name(scene, m_uid, m_name, arm_obj=arm_obj)
        # If UID matched an already-handled mesh (e.g. legacy same-rig duplicate UID), fall back to exact object name!
        if mo is not None and mo.name in handled_objs and m_name and m_name != mo.name:
            cand = scene.objects.get(m_name)
            if cand is not None and cand.type == "MESH" and (arm_obj is None or bj_sample.mesh_driven_by_armature(cand, arm_obj)):
                mo = cand
        if mo is None:
            if expects_backup:
                unresolved.append(m_name or m_uid)
                warnings.append(f"Mesh '{m_name or m_uid}' with saved weight backup is missing from scene; keeping injected bones to avoid skinning loss.")
            continue
        if mo.name in handled_objs:
            continue
        handled_objs.add(mo.name)
        ext_bk = bj_sample.read_mesh_weight_backup(mo)
        bk_weights = None
        if ext_bk is not None and (not setup_uid or ext_bk.get("setup_uid") in (setup_uid, "")):
            cur_topo = bj_sample.mesh_topology_sig(mo)
            if ext_bk.get("topo") and ext_bk["topo"] != cur_topo:
                unresolved.append(mo.name)
                warnings.append(
                    f"Topology on '{mo.name}' changed since Body Jiggle setup ({ext_bk['topo']} -> {cur_topo}); "
                    "skipping index-based weight restore and keeping injected bones so skinning is preserved."
                )
                continue
            bk_weights = ext_bk.get("weights") or {}
        elif m_name in legacy_backups:
            bk_weights = legacy_backups[m_name]
        elif expects_backup:
            # Expected a matching backup on this mesh, but none matched setup_uid -> refuse deleting bones!
            unresolved.append(mo.name)
            warnings.append(
                f"Weight backup on '{mo.name}' did not match setup '{setup_uid}'; keeping injected bones so skinning is preserved."
            )
            continue

        if bk_weights is not None:
            restored += bj_sample.restore_vertex_weights(mo, bk_weights, injected_bone_names=injected)
            restored_names.add(mo.name)
            if delete_injected_groups:
                bj_sample.clear_mesh_weight_backup(mo)

    for m_nm, bk_weights in legacy_backups.items():
        if m_nm in handled_objs:
            continue
        mo = scene.objects.get(m_nm)
        if mo is None or (arm_obj is not None and not bj_sample.mesh_driven_by_armature(mo, arm_obj)):
            unresolved.append(m_nm)
            warnings.append(f"Mesh '{m_nm}' with legacy weight backup was renamed or deleted; keeping injected bones.")
            continue
        handled_objs.add(mo.name)
        restored += bj_sample.restore_vertex_weights(mo, bk_weights, injected_bone_names=injected)
        restored_names.add(mo.name)

    if handled_out is not None:
        handled_out.update(restored_names)
    return restored, unresolved, warnings


def _resolve_rigid_anchor_cluster(arm_obj, rkey, anchor_name):
    """Return ``(primary_anchor, *rigid_siblings)`` sharing the same rigid pelvis frame (e.g. Rigify DEF-pelvis.L/R).

    Only includes un-keyed, non-independently-constrained deform pelvis siblings rigidly attached to the same
    hips hierarchy so weight stealing preserves the exact 0.0 mm zero-jiggle pose-drift invariant.
    """
    if not anchor_name or arm_obj is None or arm_obj.type != "ARMATURE":
        return (anchor_name,) if anchor_name else ()
    cluster = [anchor_name]
    meta = REGION_SPECS.get(rkey) or {}
    if meta.get("kind") != "GLUTE":
        return tuple(cluster)

    # Identify the rigid hips root name (e.g. DEF-spine <-> ORG-spine <-> hips)
    anc_low = anchor_name.lower()
    anc_roots = {anchor_name}
    if anc_low.startswith(("def-", "def_")):
        stem = anchor_name[4:]
        for pfx in ("ORG-", "ORG_", "MCH-", "MCH_", ""):
            cand = f"{pfx}{stem}"
            if cand in arm_obj.data.bones:
                anc_roots.add(cand)
    b_anc = arm_obj.data.bones.get(anchor_name)
    if b_anc is not None and b_anc.parent is not None and b_anc.parent.name.lower() not in ("root", "master", "rig"):
        anc_roots.add(b_anc.parent.name)

    # Collect any explicitly animated pose bones so we never absorb an independently animated pelvis bone
    animated_bones = set()
    ad = getattr(arm_obj, "animation_data", None)
    act = getattr(ad, "action", None) if ad is not None else None
    slot = getattr(ad, "action_slot", None) if ad is not None else None
    if act is not None and slot is not None:
        for lay in getattr(act, "layers", ()):
            if lay.name == JIGGLE_LAYER_NAME or len(lay.strips) == 0:
                continue
            bag = lay.strips[0].channelbag(slot, ensure=False)
            if bag is None:
                continue
            for fc in bag.fcurves:
                if 'pose.bones["' in fc.data_path:
                    try:
                        animated_bones.add(fc.data_path.split('pose.bones["', 1)[1].split('"]', 1)[0])
                    except Exception:
                        pass

    from .spec import tokenize_bone_name
    for b in arm_obj.data.bones:
        if b.name == anchor_name or not b.use_deform:
            continue
        if b.name in animated_bones:
            continue
        toks = set(tokenize_bone_name(b.name))
        if "pelvis" not in toks:
            continue
        # Walk up at most 3 ancestors to verify rigid attachment to the same hips/spine frame
        cur = b.parent
        attached = False
        for _ in range(3):
            if cur is None:
                break
            if cur.name in anc_roots:
                attached = True
                break
            cur = cur.parent
        if not attached:
            continue
        pb = arm_obj.pose.bones.get(b.name) if arm_obj.pose is not None else None
        if pb is not None and any(not getattr(c, "mute", False) for c in pb.constraints):
            continue
        cluster.append(b.name)
    return tuple(cluster)


def _build_injected_anchor_map(*bone_info_maps):
    """Build ``{injected_bone_name: anchor_bone_name}`` from one or more ``bone_info`` dicts."""
    jb_to_anchor = {}
    for bi_src in bone_info_maps:
        for _rk, bi in (bi_src or {}).items():
            if not bi.get("reused") and bi.get("bone_name") and bi.get("anchor_bone"):
                jb_to_anchor[bi["bone_name"]] = bi["anchor_bone"]
    return jb_to_anchor


def _clean_untracked_jiggle_weights(mesh_obj, setup_uid, injected_bones, jb_to_anchor):
    """Clean inherited BONE-mode jiggle weights/backup on an untracked mesh (e.g. shirt duplicated from body)."""
    if mesh_obj is None or mesh_obj.type != "MESH" or mesh_obj.data is None:
        return
    inj_set = set(injected_bones or ()) | set((jb_to_anchor or {}).keys())
    ext_bk = bj_sample.read_mesh_weight_backup(mesh_obj)
    if ext_bk is not None and (not setup_uid or ext_bk.get("setup_uid") in (setup_uid, "")):
        cur_topo = bj_sample.mesh_topology_sig(mesh_obj)
        if not ext_bk.get("topo") or ext_bk["topo"] == cur_topo:
            bj_sample.restore_vertex_weights(mesh_obj, ext_bk.get("weights") or {}, injected_bone_names=inj_set)
            bj_sample.clear_mesh_weight_backup(mesh_obj)
            return
        # Topology changed after duplicating a jiggled mesh (e.g. faces deleted to carve a shirt):
        # drop stale index-based backup and fold any inherited jiggle weights back into their anchor bone.
        bj_sample.clear_mesh_weight_backup(mesh_obj)

    present_inj = [jb for jb in inj_set if mesh_obj.vertex_groups.get(jb) is not None and jb in (jb_to_anchor or {})]
    if not present_inj:
        return
    present_set = set(present_inj)
    vgs = {vg.index: vg.name for vg in mesh_obj.vertex_groups}
    all_vgs = {vg.name: vg for vg in mesh_obj.vertex_groups}
    for v in mesh_obj.data.vertices:
        adds = {}
        for g in v.groups:
            gn = vgs.get(g.group)
            if gn in present_set and g.weight > 1e-6:
                anc = jb_to_anchor[gn]
                adds[anc] = adds.get(anc, 0.0) + float(g.weight)
        if adds:
            cur_anc = {vgs.get(g.group): float(g.weight) for g in v.groups if vgs.get(g.group) in adds}
            for anc, delta in adds.items():
                vg = all_vgs.get(anc)
                if vg is None:
                    vg = mesh_obj.vertex_groups.new(name=anc)
                    all_vgs[anc] = vg
                    vgs[vg.index] = anc
                vg.add([v.index], min(1.0, cur_anc.get(anc, 0.0) + delta), "REPLACE")
    for jb in present_inj:
        vg = mesh_obj.vertex_groups.get(jb)
        if vg is not None:
            mesh_obj.vertex_groups.remove(vg)


def setup_or_update_body_jiggle(
    scene,
    params,
    *,
    is_update=False,
    is_region_adjust=False,
    operation_target=None,
    allow_active_fallback=True,
):
    """Execute SETUP, UPDATE, or ADJUST_REGIONS atomically in Mesh mode or Bone mode."""
    stop_test_bounce_preview()

    arm_obj, body_obj, garments = _resolve_armature_and_body(
        scene, params,
        operation_target=operation_target,
        allow_active_fallback=allow_active_fallback,
        use_saved_garments=(is_update or is_region_adjust),
    )
    if arm_obj is None:
        raise RefusalError(
            "Body Jiggle requires a rigged character armature (select a character mesh or armature).",
            code="VALIDATION",
            details={"reason": "NOT_FOUND"},
        )
    if body_obj is None:
        raise RefusalError(
            f"No character mesh driven by armature '{arm_obj.name}' was found.",
            code="VALIDATION",
            details={"reason": "MISSING_MESH"},
        )

    _check_armature_state_writable(arm_obj)
    prev_state = bj_sample.read_jiggle_state(arm_obj)
    if (is_update or is_region_adjust) and prev_state is None:
        is_update = False

    # Resolve mode: AUTO preserves existing mode on both UPDATE and re-SETUP; fresh setup defaults to MESH.
    raw_mode = str(params.get("mode") or ("AUTO" if not prev_state else prev_state.get("mode", "MESH"))).upper()
    if raw_mode == "AUTO":
        mode = prev_state.get("mode", "MESH") if prev_state else "MESH"
    else:
        mode = raw_mode

    preset = str(params.get("preset") or (prev_state.get("preset") if (is_update and prev_state) else "NATURAL")).upper()
    support = str(params.get("support") or (prev_state.get("support") if (is_update and prev_state) else "NONE")).upper()
    amount = float(params["amount"]) if params.get("amount") is not None else float((prev_state or {}).get("amount", 1.0) if is_update else 1.0)
    loop = bool(params["loop"]) if params.get("loop") is not None else bool((prev_state or {}).get("loop", False) if is_update else False)
    max_inf = int(params.get("max_influences") or (prev_state or {}).get("max_influences", 4))
    flesh_atten = float(params["flesh_attenuation"]) if params.get("flesh_attenuation") is not None else float((prev_state or {}).get("flesh_attenuation", 0.35))
    overrides = _collect_overrides(params, prev_overrides=(prev_state or {}).get("overrides"), is_update=(is_update or is_region_adjust))
    overrides["amount"] = amount

    prev_mode = prev_state.get("mode") if prev_state else None
    mode_switched = bool(prev_state and prev_mode != mode)
    setup_uid = (prev_state.get("setup_uid") if prev_state else None) or uuid.uuid4().hex[:12]

    all_meshes = [body_obj] + list(garments)
    warnings = []

    # 1. PREFLIGHT ALL REFUSALS BEFORE ANY WRITE (atomic safety!)
    if mode in ("MESH", "COUPLED_IPC"):
        _check_mesh_writable_for_mesh_mode(all_meshes)
        if mode == "COUPLED_IPC":
            from ...ipc_physics_bridge import ipc_backend_info
            if not ipc_backend_info().get("available"):
                raise RefusalError(
                    "COUPLED_IPC mode requires Angelo's native Exact IPC solver (bf_intern_angelo_deformable); "
                    "use mode='MESH' or mode='BONE' instead.",
                    code="UNSUPPORTED",
                    details={"reason": "IPC_UNAVAILABLE"},
                )
    else:
        _check_mesh_writable_for_bone_mode(all_meshes)

    # 2. Detect or reuse anatomical regions (preserving anchor-local & manual edits unless redetect=True)
    verts_w, nrms_w = bj_sample.read_mesh_rest_arrays(body_obj)
    bones_w, deform_flags = bj_sample.read_armature_bones_world(arm_obj)
    redetect = bool(params.get("redetect", False))
    keep_adjusted = bool(prev_state and prev_state.get("regions_adjusted") and not redetect)
    need_detect = (prev_state is None) or (not prev_state.get("regions")) or (not is_update and not is_region_adjust and not keep_adjusted)
    prev_enabled_map = {rk: bool((prev_state.get("regions") or {}).get(rk, {}).get("enabled", False)) for rk in REGION_KEYS} if prev_state else {}

    if need_detect:
        det = bj_regions.detect_body_regions(
            verts_w, bones_w,
            enable_breast=bool(params.get("enable_breast", True)),
            enable_glute=bool(params.get("enable_glute", True)),
            force_enable=bool(params.get("force_enable", False)),
            deform_flags=deform_flags,
        )
        regions_dict = det["regions"]
        body_height = float(det["body_height"])
        warnings.extend(det.get("warnings") or ())
        regions_adjusted = False
    else:
        regions_dict = bj_sample.resolve_regions_to_world(arm_obj, prev_state["regions"])
        body_height = float(prev_state.get("body_height", 1.7))
        regions_adjusted = bool(prev_state.get("regions_adjusted", False))
        if "enable_breast" in params and params["enable_breast"] is not None:
            for rk in ("BREAST_L", "BREAST_R"):
                if rk in regions_dict:
                    regions_dict[rk]["enabled"] = bool(params["enable_breast"])
        if "enable_glute" in params and params["enable_glute"] is not None:
            for rk in ("GLUTE_L", "GLUTE_R"):
                if rk in regions_dict:
                    regions_dict[rk]["enabled"] = bool(params["enable_glute"])

    if params.get("region_overrides"):
        regions_dict = _apply_region_overrides(regions_dict, params["region_overrides"], body_height)
        regions_adjusted = True
    if is_region_adjust:
        regions_adjusted = True

    # Encode anchor-bone-local coords so moving the character later never drifts region placement!
    regions_dict = bj_sample.encode_regions_anchor_local(arm_obj, regions_dict)

    # Run full Bone-mode preflight NOW (with resolved regions) BEFORE tearing down old mode or touching bones/weights!
    if mode == "BONE":
        bj_bake.preflight_bone_mode(
            arm_obj, regions_dict, existing_injected=(prev_state or {}).get("injected_bones") or (),
        )

    # Check enabled-set or garment-set changes by resolved object (so renaming a garment never strips it!)
    cur_enabled_map = {rk: bool(regions_dict.get(rk, {}).get("enabled", False)) for rk in REGION_KEYS}
    regions_enabled_changed = (prev_state is not None) and (cur_enabled_map != prev_enabled_map)
    prev_garment_objs = []
    if prev_state is not None:
        pg_uids = prev_state.get("garment_uids") or {}
        for gnm in (prev_state.get("garments") or ()):
            go = bj_sample.find_mesh_by_uid_or_name(scene, pg_uids.get(gnm), gnm, arm_obj=arm_obj)
            if go is not None and go not in prev_garment_objs:
                prev_garment_objs.append(go)
    active_mesh_set = set(all_meshes)
    garments_changed = (prev_state is not None) and (set(prev_garment_objs) != set(garments))
    removed_garments = [g for g in prev_garment_objs if g not in active_mesh_set]

    # Collect old meshes for deferred mode-switch teardown (ONLY executed AFTER the new mode commits cleanly!)
    old_mode_meshes = []
    if mode_switched:
        for uid_k, nm_k in [(prev_state.get("body_uid"), prev_state.get("body_object"))] + [
            ((prev_state.get("garment_uids") or {}).get(gnm), gnm) for gnm in (prev_state.get("garments") or ())
        ]:
            mo = bj_sample.find_mesh_by_uid_or_name(scene, uid_k, nm_k, arm_obj=arm_obj)
            if mo is not None and mo not in old_mode_meshes:
                old_mode_meshes.append(mo)

    # Compute rest weights on body + transfer lockstep weights to garments whenever regions/garments/mode changed
    need_weights = (
        need_detect or is_region_adjust or mode_switched or regions_enabled_changed or garments_changed
        or (mode == "COUPLED_IPC")
        or (mode == "BONE" and not (prev_state or {}).get("bone_info"))
    )
    body_rweights = None
    garment_rweights = {}
    if need_weights:
        body_rweights = bj_weights.compute_body_weights(verts_w, nrms_w, regions_dict)
        for g_obj in garments:
            gv, _gn = bj_sample.read_mesh_rest_arrays(g_obj)
            garment_rweights[g_obj.name] = bj_weights.transfer_garment_weights(gv, verts_w, body_rweights, regions_dict)

    fs, fe = bj_sample.resolve_frame_range(
        scene, arm_obj,
        frame_start=params.get("frame_start") if params.get("frame_start") is not None else ((prev_state or {}).get("frame_start") if is_update else None),
        frame_end=params.get("frame_end") if params.get("frame_end") is not None else ((prev_state or {}).get("frame_end") if is_update else None),
    )

    has_flesh = _has_flesh_modifier(all_meshes)
    if has_flesh:
        warnings.append(
            f"Flesh modifier detected on character: squash-stretch attenuated by {int(round(flesh_atten * 100))}% "
            "and modifier order enforced (Armature -> Angelo_BodyJiggle -> Flesh -> Subsurf)."
        )

    # Ensure unique UIDs across body and every garment on EVERY run (handles shirts duplicated from body!),
    # while preserving body_obj's existing UID on updates so saved backups always resolve cleanly.
    prev_body_uid = (prev_state or {}).get("body_uid") or ""
    prev_g_uids = (prev_state or {}).get("garment_uids") or {}
    prev_g_uid_values = {u for u in prev_g_uids.values() if isinstance(u, str) and u}
    body_uid = bj_sample.ensure_mesh_uid(
        body_obj, scene=scene, force_dedupe=(prev_state is None or body_obj.get(bj_sample.JIGGLE_MESH_UID_PROP) != prev_body_uid),
    )
    claimed_uids = {body_uid}
    garment_uids = {}
    for g in garments:
        cur_g_uid = g.get(bj_sample.JIGGLE_MESH_UID_PROP)
        is_known_g = (
            prev_state is not None
            and isinstance(cur_g_uid, str)
            and bool(cur_g_uid)
            and (cur_g_uid == prev_g_uids.get(g.name) or cur_g_uid in prev_g_uid_values)
            and cur_g_uid not in claimed_uids
        )
        g_uid = bj_sample.ensure_mesh_uid(
            g, scene=scene, force_dedupe=(not is_known_g), exclude_uids=claimed_uids,
        )
        garment_uids[g.name] = g_uid
        claimed_uids.add(g_uid)
    state_rev = int((prev_state or {}).get("state_rev", 0)) + 1

    metrics = {}
    state_out = {
        "version": STATE_VERSION,
        "setup_uid": setup_uid,
        "state_rev": state_rev,
        "owner_armature_name": arm_obj.name,
        "owner_armature_uid": int(getattr(arm_obj, "session_uid", 0)),
        "mode": mode,
        "body_object": body_obj.name,
        "body_uid": body_uid,
        "garments": [g.name for g in garments],
        "garment_uids": garment_uids,
        "body_height": body_height,
        "preset": preset,
        "support": support,
        "amount": amount,
        "loop": loop,
        "max_influences": max_inf,
        "flesh_attenuation": flesh_atten,
        "overrides": overrides,
        "frame_start": fs,
        "frame_end": fe,
        "regions": regions_dict,
        "regions_adjusted": regions_adjusted,
        "vrm_springs_added": list((prev_state or {}).get("vrm_springs_added") or ()) if not mode_switched else [],
    }

    if mode == "MESH":
        anc_names = [r.get("anchor_bone", "") for r in regions_dict.values() if r.get("enabled")]
        warnings.extend(bj_sample.detect_b_bone_warnings(arm_obj, anc_names))

        sample_data, anim_hash, cache_hit = _get_or_sample_trajectories(
            scene, arm_obj, regions_dict, fs, fe, force_resample=(not is_update),
        )
        if sample_data.get("was_rest_position"):
            warnings.append(
                f"Armature '{arm_obj.name}' is in Rest Position; temporarily evaluated in Pose Position for baking."
            )
        solved = _solve_all_regions(
            sample_data, regions_dict, preset, support, overrides,
            body_height=body_height, loop=loop, has_flesh=has_flesh, flesh_attenuation=flesh_atten,
        )
        if any(s.get("nyquist_clamped") for s in solved.values()):
            warnings.append(
                f"Frequency clamped to Nyquist limit ({sample_data['fps'] * 0.25:.1f} Hz at {sample_data['fps']:.0f} fps) to prevent aliasing."
            )
        proxies, proxy_map, proxy_names, col_name = gn_builder.ensure_jiggle_proxies(
            scene, arm_obj, regions_dict, setup_uid=setup_uid,
            prev_proxy_map=(prev_state or {}).get("proxy_map"),
        )
        try:
            if need_weights:
                gn_builder.write_region_weight_attributes(body_obj, body_rweights)
                for g_obj in garments:
                    gn_builder.write_region_weight_attributes(g_obj, garment_rweights[g_obj.name])

            dmax_map = {}
            for rkey, reg in regions_dict.items():
                if reg.get("enabled"):
                    p = resolve_region_params(rkey, preset=preset, support=support, overrides=overrides)
                    rad = max(0.02, float(reg.get("radius_mean", 0.06)))
                    dmax_map[rkey] = max(0.015, max(p["limit_out"], p["limit_down"], p["limit_lat"]) * rad * 1.35)

            gn_strength = 0.0 if amount <= 0.0 else 1.0
            for mo in all_meshes:
                gn_builder.attach_jiggle_gn_modifier(mo, proxies, regions_dict, strength=gn_strength, dmax_by_region=dmax_map)

            bake_res = bj_bake.bake_mesh_mode_curves(arm_obj, proxies, solved, sample_data["frames"], setup_uid=setup_uid)
        except Exception:
            if mode_switched or prev_state is None:
                try:
                    gn_builder.remove_mesh_mode_artifacts(
                        scene, arm_obj, all_meshes,
                        state={"setup_uid": setup_uid, "proxy_map": proxy_map, "proxy_objects": proxy_names, "proxy_collection": col_name},
                    )
                except Exception:
                    pass
            raise

        # Deferred BONE / COUPLED_IPC -> MESH teardown ONLY AFTER MESH setup succeeded!
        if mode_switched and prev_mode == "COUPLED_IPC":
            bj_coupled.remove_ipc_bake_artifacts(scene, arm_obj, [], state=prev_state)
        if mode_switched and prev_mode == "BONE":
            restored_m = set()
            _r_cnt, unres, r_warns = _restore_mesh_backups_for_state(
                scene, prev_state, arm_obj=arm_obj, delete_injected_groups=True, handled_out=restored_m,
            )
            warnings.extend(r_warns)
            unres_set = set(unres)
            prev_jb_map = _build_injected_anchor_map(prev_state.get("bone_info"))
            prev_inj = prev_state.get("injected_bones") or ()
            for mo in all_meshes:
                if mo.name not in restored_m and mo.name not in unres_set:
                    _clean_untracked_jiggle_weights(mo, prev_state.get("setup_uid"), prev_inj, prev_jb_map)
            bj_bake.remove_bone_mode_artifacts(arm_obj, prev_state, delete_injected_bones=(not unres))
            bj_export.remove_vrm_jiggle_springs(arm_obj, prev_state)

        for rg in removed_garments:
            mod = rg.modifiers.get(JIGGLE_MODIFIER_NAME)
            if mod is not None:
                rg.modifiers.remove(mod)
            for rk in REGION_KEYS:
                attr = rg.data.attributes.get(REGION_SPECS[rk]["attr_name"])
                if attr is not None:
                    rg.data.attributes.remove(attr)

        state_out.update({
            "anim_hash": anim_hash,
            "proxy_map": proxy_map,
            "proxy_objects": proxy_names,
            "proxy_collection": col_name,
            "mesh_action": bake_res["action"],
        })
        metrics = {
            "cache_hit": cache_hit,
            "keys_written": bake_res["keys_written"],
            "frames": len(sample_data["frames"]),
            "peak_offset_mm": {rk: round(s["peak_offset_m"] * 1000.0, 3) for rk, s in solved.items()},
            "cuts": {rk: s["cuts"] for rk, s in solved.items() if s["cuts"]},
        }

    elif mode == "COUPLED_IPC":
        # Two-Way Cloth <-> Soft-Tissue Exact IPC Mode (animated rig targets + volumetric FLESH_TISSUE + frictional cloth)
        cloth_fabric = str(params.get("cloth_fabric") or (prev_state or {}).get("cloth_fabric") or "SILK_CHIFFON").upper()
        fabric_zone_mode = str(params.get("fabric_zone_mode") or (prev_state or {}).get("fabric_zone_mode") or "UNIFORM").upper()
        fabric_zones = params.get("fabric_zones")
        if fabric_zones is None and is_update and prev_state:
            fabric_zones = prev_state.get("fabric_zones") or []
        ipc_substeps = int(params.get("ipc_substeps") or (prev_state or {}).get("ipc_substeps") or 4)
        ipc_device = str(params.get("ipc_device") or (prev_state or {}).get("ipc_device") or "AUTO").upper()
        measure_cushion = bool(params.get("measure_cushioning", True))
        if not garments:
            warnings.append(
                "No garments resolved for COUPLED_IPC mode; running volumetric FLESH_TISSUE soft-tissue simulation "
                "on body only. Pass garments=[...] to enable two-way cloth <-> soft-tissue frictional contact."
            )

        anc_bones = sorted({
            r.get("anchor_bone", "")
            for r in regions_dict.values()
            if r.get("enabled") and r.get("anchor_bone")
        })
        anim_hash = bj_sample.compute_anchor_animation_hash(scene, arm_obj, anc_bones, fs, fe)
        gravity_z = -9.80665 * float(overrides.get("gravity_scale", 1.0))

        ipc_res = bj_coupled.run_coupled_body_garment_ipc(
            scene, arm_obj, body_obj, garments, regions_dict, body_rweights,
            frame_start=fs,
            frame_end=fe,
            preset=preset,
            support=support,
            amount=amount,
            cloth_fabric=cloth_fabric,
            fabric_zone_mode=fabric_zone_mode,
            fabric_zones=fabric_zones,
            ipc_substeps=ipc_substeps,
            ipc_device=ipc_device,
            gravity_z=gravity_z,
            measure_cushioning=measure_cushion,
            setup_uid=setup_uid,
            install_playback=True,
        )

        # Deferred teardown of prior MESH or BONE artifacts AFTER COUPLED_IPC succeeded!
        if mode_switched and prev_mode == "MESH":
            gn_builder.remove_mesh_mode_artifacts(scene, arm_obj, [], state=prev_state)
        elif mode_switched and prev_mode == "BONE":
            restored_m = set()
            _r_cnt, unres, r_warns = _restore_mesh_backups_for_state(
                scene, prev_state, arm_obj=arm_obj, delete_injected_groups=True, handled_out=restored_m,
            )
            warnings.extend(r_warns)
            unres_set = set(unres)
            prev_jb_map = _build_injected_anchor_map(prev_state.get("bone_info"))
            prev_inj = prev_state.get("injected_bones") or ()
            for mo in all_meshes:
                if mo.name not in restored_m and mo.name not in unres_set:
                    _clean_untracked_jiggle_weights(mo, prev_state.get("setup_uid"), prev_inj, prev_jb_map)
            bj_bake.remove_bone_mode_artifacts(arm_obj, prev_state, delete_injected_bones=(not unres))
            bj_export.remove_vrm_jiggle_springs(arm_obj, prev_state)
        elif prev_state and prev_mode == "COUPLED_IPC":
            new_bakes = set(ipc_res.get("bake_objects") or ())
            stale_bakes = [b for b in (prev_state.get("ipc_bake_objects") or ()) if b not in new_bakes]
            if stale_bakes:
                bj_coupled.remove_ipc_bake_artifacts(scene, arm_obj, [], state={"ipc_bake_objects": stale_bakes})

        for rg in removed_garments:
            mod = rg.modifiers.get(JIGGLE_MODIFIER_NAME)
            if mod is not None:
                rg.modifiers.remove(mod)

        state_out.update({
            "anim_hash": anim_hash,
            "proxy_collection": ipc_res.get("proxy_collection"),
            "ipc_bake_objects": ipc_res.get("bake_objects") or [],
            "cloth_fabric": cloth_fabric,
            "fabric_zone_mode": fabric_zone_mode,
            "fabric_zones": list(fabric_zones or ()),
            "ipc_substeps": ipc_substeps,
            "ipc_device": ipc_device,
        })
        metrics = ipc_res.get("metrics") or {}

    else:
        # BONE MODE (full transactional rollback: snapshots full weights, raw backups & bone rest transforms before any write!)
        if _is_ue_mannequin_rig(arm_obj):
            warnings.append(
                "Unreal Mannequin skeleton detected: injecting leaf jiggle bones modifies the Skeleton asset. "
                "Use mode='MESH' if you must keep the stock Mannequin bone hierarchy untouched."
            )

        newly_created_bones = []
        # Full pre-transaction snapshot for EVERY active or detached mesh + existing injected bones!
        pre_tx_meshes = []
        tx_mesh_list = list(all_meshes)
        for rg in removed_garments:
            if rg not in tx_mesh_list:
                tx_mesh_list.append(rg)
        for snap_mo in tx_mesh_list:
            raw_bk = snap_mo.get(bj_sample.JIGGLE_BACKUP_ATTR) if bj_sample.JIGGLE_BACKUP_ATTR in snap_mo else None
            orig_vgs = {vg.name for vg in snap_mo.vertex_groups}
            full_vw = bj_sample.extract_vertex_weights(snap_mo)
            pre_tx_meshes.append((snap_mo, raw_bk, orig_vgs, full_vw))

        pre_tx_bones = {}
        existing_inj_names = [b for b in ((prev_state or {}).get("injected_bones") or ()) if b in arm_obj.data.bones]
        if is_region_adjust and existing_inj_names:
            for bn in existing_inj_names:
                b_orig = arm_obj.data.bones[bn]
                z_axis = b_orig.matrix_local.to_3x3() @ Vector((0.0, 0.0, 1.0))
                pre_tx_bones[bn] = (b_orig.head_local.copy(), b_orig.tail_local.copy(), z_axis.normalized())

        try:
            # If re-weighting in Bone mode, restore pre-jiggle backups first so repeated edits never stack
            restored_objs = set()
            if need_weights and prev_state and prev_mode == "BONE":
                _rc, _unres, r_warns = _restore_mesh_backups_for_state(
                    scene, prev_state, arm_obj=arm_obj, delete_injected_groups=False, handled_out=restored_objs,
                )
                warnings.extend(r_warns)

            region_to_bone, injected_bones, newly_created_bones, bone_info = bj_bake.inject_or_resolve_jiggle_bones(
                scene, arm_obj, regions_dict,
                existing_injected=(prev_state or {}).get("injected_bones") or (),
                update_injected_positions=bool(is_region_adjust),
            )
            for rk, binfo in bone_info.items():
                if binfo["connected"]:
                    warnings.append(f"Bone '{binfo['bone_name']}' is connected; driving tilt/squash only (no translation).")
                if not binfo["axes_aligned"]:
                    warnings.append(f"Reused bone '{binfo['bone_name']}' axes differ from canonical frame; non-uniform squash disabled to prevent shear.")

            backed_up_uids = set((prev_state or {}).get("backed_up_mesh_uids") or ())
            truncated_total = 0
            static_delta_max = 0.0
            lockstep_residual_max = 0.0

            if need_weights:
                deform_set = {b.name for b in arm_obj.data.bones if b.use_deform}
                inject_r2a = {
                    rk: _resolve_rigid_anchor_cluster(arm_obj, rk, bone_info[rk]["anchor_bone"])
                    for rk in bone_info if not bone_info[rk]["reused"]
                }
                inject_r2j = {rk: bone_info[rk]["bone_name"] for rk in bone_info if not bone_info[rk]["reused"]}
                # Map every injected bone (current or prior) -> anchor bone (prior anchor wins so inherited
                # weights fold back to the exact bone they were originally split from!)
                jb_to_anchor = _build_injected_anchor_map(bone_info, (prev_state or {}).get("bone_info"))
                all_known_injected = set(injected_bones) | set((prev_state or {}).get("injected_bones") or ())
                for _mo in all_meshes:
                    if _mo.name not in restored_objs:
                        _clean_untracked_jiggle_weights(_mo, setup_uid, all_known_injected, jb_to_anchor)
                if inject_r2j:
                    touched_groups = {
                        a for cluster in inject_r2a.values() for a in cluster
                    } | set(inject_r2j.values())
                    active_body_idx = np.flatnonzero(sum(body_rweights[rk] for rk in inject_r2j) > 1e-6)
                    body_vw = bj_sample.extract_vertex_weights(body_obj, active_indices=active_body_idx)
                    b_red = bj_weights.compute_bone_weight_redistribution(
                        body_vw, body_rweights, inject_r2a, inject_r2j,
                        max_influences=max_inf, deform_bone_set=deform_set,
                    )
                    if len(b_red["modified_indices"]) == 0:
                        flat_anchors = sorted({a for cluster in inject_r2a.values() for a in cluster})
                        raise RefusalError(
                            f"Bone mode injected {sorted(inject_r2j.values())}, but 0 body vertices were weighted to "
                            f"anchor bones {flat_anchors}; verify armature skinning or use mode='MESH'.",
                            code="CHECK_FAILED",
                            details={"reason": "ZERO_ANCHOR_WEIGHTS", "anchors": flat_anchors},
                        )
                    # Save backup BEFORE modifying vertex weights!
                    bj_sample.write_mesh_weight_backup(body_obj, setup_uid, b_red["backup"])
                    backed_up_uids.add(body_uid)
                    bj_sample.write_vertex_weights(body_obj, b_red["modified_indices"], b_red["weights"], touched_groups)
                    truncated_total += b_red["truncated_count"]
                    static_delta_max = max(static_delta_max, b_red["static_delta_max"])

                    for g_obj in garments:
                        g_rw = garment_rweights[g_obj.name]
                        active_g_idx = np.flatnonzero(sum(g_rw[rk] for rk in inject_r2j) > 1e-6)
                        g_vw = bj_sample.extract_vertex_weights(g_obj, active_indices=active_g_idx)
                        res_val = bj_weights.compute_lockstep_residual(g_vw, g_rw, inject_r2a)
                        lockstep_residual_max = max(lockstep_residual_max, res_val)
                        g_red = bj_weights.compute_bone_weight_redistribution(
                            g_vw, g_rw, inject_r2a, inject_r2j,
                            max_influences=max_inf, deform_bone_set=deform_set,
                        )
                        if g_red["modified_indices"]:
                            bj_sample.write_mesh_weight_backup(g_obj, setup_uid, g_red["backup"])
                            backed_up_uids.add(garment_uids[g_obj.name])
                            bj_sample.write_vertex_weights(g_obj, g_red["modified_indices"], g_red["weights"], touched_groups)
                        truncated_total += g_red["truncated_count"]
                        static_delta_max = max(static_delta_max, g_red["static_delta_max"])

                    if lockstep_residual_max > 0.25:
                        warnings.append(
                            f"Garment lockstep residual is {lockstep_residual_max:.2f} (garment weights differ from chest/hips anchor); "
                            "consider mode='MESH' for exact cloth/body lockstep."
                        )

            sample_data, anim_hash, cache_hit = _get_or_sample_trajectories(
                scene, arm_obj, regions_dict, fs, fe, force_resample=(not is_update or mode_switched),
            )
            if sample_data.get("was_rest_position"):
                warnings.append(
                    f"Armature '{arm_obj.name}' is in Rest Position; temporarily evaluated in Pose Position for baking."
                )
            solved = _solve_all_regions(
                sample_data, regions_dict, preset, support, overrides,
                body_height=body_height, loop=loop, bone_info=bone_info, has_flesh=has_flesh, flesh_attenuation=flesh_atten,
            )
            if any(s.get("nyquist_clamped") for s in solved.values()):
                warnings.append(
                    f"Frequency clamped to Nyquist limit ({sample_data['fps'] * 0.25:.1f} Hz at {sample_data['fps']:.0f} fps) to prevent aliasing."
                )
            bake_res = bj_bake.bake_bone_mode_layer(
                scene, arm_obj, regions_dict, bone_info, solved, sample_data["frames"],
                amount=amount,
                prev_bone_info=(prev_state or {}).get("bone_info"),
                prev_saved_poses=(prev_state or {}).get("saved_reused_poses"),
            )
        except Exception:
            # Complete transactional rollback: restore EVERY mesh's full live weights, exact backup property,
            # remove newly injected bones, AND restore moved existing injected bone rest positions!
            for snap_mo, raw_bk, orig_vgs, full_vw in pre_tx_meshes:
                try:
                    full_map = {str(vi): full_vw[vi] for vi in range(len(full_vw))}
                    extra_vgs = [vg.name for vg in snap_mo.vertex_groups if vg.name not in orig_vgs]
                    bj_sample.restore_vertex_weights(snap_mo, full_map, injected_bone_names=extra_vgs)
                    if raw_bk is None:
                        bj_sample.clear_mesh_weight_backup(snap_mo)
                    else:
                        snap_mo[bj_sample.JIGGLE_BACKUP_ATTR] = raw_bk
                except Exception:
                    pass
            if newly_created_bones or pre_tx_bones:
                try:
                    tok = bj_bake._enter_armature_edit_mode(arm_obj)
                    try:
                        ebones = arm_obj.data.edit_bones
                        for bname in newly_created_bones:
                            eb = ebones.get(bname)
                            if eb is not None:
                                ebones.remove(eb)
                        for bn, (h_l, t_l, z_l) in pre_tx_bones.items():
                            eb = ebones.get(bn)
                            if eb is not None:
                                eb.head = h_l
                                eb.tail = t_l
                                eb.align_roll(z_l)
                    finally:
                        bj_bake._exit_armature_edit_mode(arm_obj, tok)
                except Exception:
                    pass
            raise

        # Deferred MESH / COUPLED_IPC -> BONE teardown ONLY AFTER BONE setup succeeded!
        if mode_switched and prev_mode == "MESH":
            gn_builder.remove_mesh_mode_artifacts(scene, arm_obj, old_mode_meshes, state=prev_state)
        elif mode_switched and prev_mode == "COUPLED_IPC":
            bj_coupled.remove_ipc_bake_artifacts(scene, arm_obj, old_mode_meshes, state=prev_state)
        prev_jb_map = _build_injected_anchor_map(bone_info, (prev_state or {}).get("bone_info"))
        prev_inj_set = set((prev_state or {}).get("injected_bones") or ()) | set(injected_bones)
        for rg in removed_garments:
            _clean_untracked_jiggle_weights(rg, (prev_state or {}).get("setup_uid"), prev_inj_set, prev_jb_map)
            rg_uid = rg.get(bj_sample.JIGGLE_MESH_UID_PROP)
            if rg_uid:
                backed_up_uids.discard(rg_uid)

        prev_anchors = list((prev_state or {}).get("base_anchors_added") or ())
        merged_anchors = [list(pair) for pair in dict.fromkeys(
            [tuple(p) for p in prev_anchors] + [tuple(p) for p in bake_res["base_anchors_added"]]
        )]
        state_out.update({
            "anim_hash": anim_hash,
            "bone_info": bone_info,
            "injected_bones": injected_bones,
            "backed_up_mesh_uids": sorted(backed_up_uids),
            "bone_action": bake_res["action"],
            "bone_slot": bake_res["slot"],
            "bone_layer": bake_res["layer"],
            "base_anchors_added": merged_anchors,
            "saved_reused_poses": bake_res["saved_reused_poses"],
        })
        metrics = {
            "cache_hit": cache_hit,
            "keys_written": bake_res["keys_written"],
            "frames": len(sample_data["frames"]),
            "truncated_vertices": truncated_total,
            "static_delta_max": static_delta_max,
            "lockstep_residual_max": lockstep_residual_max,
            "peak_offset_mm": {rk: round(s["peak_offset_m"] * 1000.0, 3) for rk, s in solved.items()},
            "cuts": {rk: s["cuts"] for rk, s in solved.items() if s["cuts"]},
        }

    enabled_list = [rk for rk in REGION_KEYS if regions_dict.get(rk, {}).get("enabled")]
    needs_check_list = [rk for rk in REGION_KEYS if regions_dict.get(rk, {}).get("needs_check")]
    if not enabled_list:
        warnings.append(
            "No breast/glute lobes passed automatic protrusion check (flat, pectoral, or loosely clothed silhouette). "
            "Open Adjust Regions or pass force_enable=True / region_overrides to enable manually."
        )

    state_out["metrics"] = metrics
    state_out["warnings"] = warnings
    bj_sample.write_jiggle_state(arm_obj, state_out)
    bpy.context.view_layer.update()

    return {
        "setup_uid": setup_uid,
        "armature": arm_obj.name,
        "body_object": body_obj.name,
        "garments": [g.name for g in garments],
        "mode": mode,
        "preset": preset,
        "support": support,
        "amount": amount,
        "frame_start": fs,
        "frame_end": fe,
        "enabled_regions": enabled_list,
        "needs_check_regions": needs_check_list,
        "regions": _format_region_summary(regions_dict, state_out.get("bone_info")),
        "metrics": metrics,
        "warnings": warnings,
    }


def run_test_bounce_readonly(scene, params, *, operation_target=None, allow_active_fallback=True):
    """Read-only synthetic 2-hop bounce simulation returning peak offset & settle time per region."""
    arm_obj, body_obj, _garments = _resolve_armature_and_body(
        scene, params, operation_target=operation_target, allow_active_fallback=allow_active_fallback,
    )
    state = bj_sample.read_jiggle_state(arm_obj) if arm_obj is not None else None
    if state is not None:
        regions_dict = bj_sample.resolve_regions_to_world(arm_obj, state.get("regions") or {})
        body_height = float(state.get("body_height", 1.7))
        preset = str(params.get("preset") or state.get("preset", "NATURAL")).upper()
        support = str(params.get("support") or state.get("support", "NONE")).upper()
        overrides = _collect_overrides(params, prev_overrides=state.get("overrides"), is_update=True)
    elif body_obj is not None:
        verts_w, _n = bj_sample.read_mesh_rest_arrays(body_obj)
        bones_w, df = bj_sample.read_armature_bones_world(arm_obj) if arm_obj else ([], {})
        det = bj_regions.detect_body_regions(
            verts_w, bones_w,
            enable_breast=bool(params.get("enable_breast", True)),
            enable_glute=bool(params.get("enable_glute", True)),
            force_enable=bool(params.get("force_enable", False)),
            deform_flags=df,
        )
        regions_dict = det["regions"]
        body_height = float(det["body_height"])
        preset = str(params.get("preset") or "NATURAL").upper()
        support = str(params.get("support") or "NONE").upper()
        overrides = _collect_overrides(params, is_update=False)
    else:
        raise RefusalError("TEST_BOUNCE requires a character armature or mesh.", code="VALIDATION", details={"reason": "NOT_FOUND"})

    hops = int(params.get("test_hops") or 2)
    period = float(params.get("test_period_s") or 0.5)
    unit_scale = float(getattr(getattr(scene, "unit_settings", None), "scale_length", 1.0) or 1.0)
    region_results = {}
    for rkey in REGION_KEYS:
        reg = regions_dict.get(rkey)
        if not reg or not reg.get("enabled", False):
            continue
        p = resolve_region_params(rkey, preset=preset, support=support, overrides=overrides)
        rest_rot = np.column_stack([reg["axis_x_world"], reg["axis_y_world"], reg["axis_z_world"]])
        pos, rot, fps_val = bj_solver.generate_test_bounce_trajectory(
            reg["apex_world"], rest_rot, body_height=body_height, fps=60.0, hops=hops, hop_period_s=period,
        )
        sol = bj_solver.solve_region_trajectory(
            pos, rot, rest_rot, p,
            fps=fps_val, body_height=body_height,
            radius=float(reg.get("radius_mean", 0.06)),
            lever_length=float(reg.get("lever_length", 0.06)),
            medial_gap=float(reg.get("medial_gap", 0.03)),
            medial_sign=reg.get("medial_sign"),
            unit_scale=unit_scale,
        )
        region_results[rkey] = {
            "peak_offset_mm": round(sol["peak_offset_m"] * 1000.0, 3),
            "settle_time_s": sol["settle_time_s"],
            "effective_hz": sol["effective_hz"],
            "frames": len(pos),
        }

    return {
        "armature": arm_obj.name if arm_obj else None,
        "preset": preset,
        "support": support,
        "hops": hops,
        "period_s": period,
        "regions": region_results,
    }


def stop_test_bounce_preview(*_args):
    """Stop any live viewport TEST_BOUNCE timer and restore exact transforms & pose_position."""
    global _BOUNCE_PREVIEW
    prev = _BOUNCE_PREVIEW
    _BOUNCE_PREVIEW = None
    if prev is None or bpy is None:
        return False
    for obj_name, (mat, rot_mode) in (prev.get("saved_empties") or {}).items():
        o = bpy.data.objects.get(obj_name)
        if o is not None:
            try:
                o.rotation_mode = rot_mode
                o.matrix_basis = mat.copy()
            except ReferenceError:
                pass
    arm = bpy.data.objects.get(prev.get("armature_name") or "")
    if arm is not None and arm.pose is not None:
        for bname, (loc, q, e, sc) in (prev.get("saved_bones") or {}).items():
            pb = arm.pose.bones.get(bname)
            if pb is not None:
                pb.location = loc
                pb.rotation_quaternion = q
                pb.rotation_euler = e
                pb.scale = sc
        restore_pose = prev.get("restore_pose_position")
        if restore_pose and getattr(arm, "data", None) is not None:
            try:
                arm.data.pose_position = restore_pose
            except Exception:
                pass
    on_done = prev.get("on_done")
    if callable(on_done):
        try:
            on_done()
        except Exception:
            pass
    try:
        bpy.context.view_layer.update()
    except Exception:
        pass
    return True


if bpy is not None:
    stop_test_bounce_preview._bpy_persistent = True


def start_test_bounce_preview(scene, arm_obj, *, hops=2, period_s=0.5, restore_pose_position=None, on_done=None):
    """Run non-destructive live viewport bounce preview via bpy.app.timers (zero keyframes; restores on save_pre/load_pre)."""
    global _BOUNCE_PREVIEW
    stop_test_bounce_preview()
    state = bj_sample.read_jiggle_state(arm_obj)
    if not state:
        return False, iface_(n_("Set up Body Jiggle first before testing bounce."))

    from ... import app_hooks
    app_hooks.add_handler(bpy.app.handlers.load_pre, stop_test_bounce_preview)
    app_hooks.add_handler(bpy.app.handlers.save_pre, stop_test_bounce_preview)

    regions_dict = bj_sample.resolve_regions_to_world(arm_obj, state.get("regions") or {})
    mode = state.get("mode", "MESH")
    body_height = float(state.get("body_height", 1.7))
    preset = state.get("preset", "NATURAL")
    support = state.get("support", "NONE")
    overrides = state.get("overrides") or {}
    bone_info = state.get("bone_info") or {}
    proxy_map = state.get("proxy_map") or {}
    flesh_atten = float(state.get("flesh_attenuation", 0.35))
    body_obj = bj_sample.find_mesh_by_uid_or_name(scene, state.get("body_uid"), state.get("body_object"), arm_obj=arm_obj)
    has_flesh = _has_flesh_modifier([body_obj] if body_obj else ())
    squash_atten = (1.0 - flesh_atten) if has_flesh else 1.0
    unit_scale = float(getattr(getattr(scene, "unit_settings", None), "scale_length", 1.0) or 1.0)

    solved_preview = {}
    saved_empties = {}
    saved_bones = {}
    n_frames = 0

    for rkey in REGION_KEYS:
        reg = regions_dict.get(rkey)
        if not reg or not reg.get("enabled", False):
            continue
        p = resolve_region_params(rkey, preset=preset, support=support, overrides=overrides)
        binfo = bone_info.get(rkey) or {}
        allow_trans = True if mode == "MESH" else (not bool(binfo.get("connected", False)))
        allow_scale = True if mode == "MESH" else bool(binfo.get("axes_aligned", True))
        rest_rot = np.column_stack([reg["axis_x_world"], reg["axis_y_world"], reg["axis_z_world"]])
        pos, rot, fps_val = bj_solver.generate_test_bounce_trajectory(
            reg["apex_world"], rest_rot, body_height=body_height, fps=60.0, hops=hops, hop_period_s=period_s,
        )
        sol = bj_solver.solve_region_trajectory(
            pos, rot, rest_rot, p,
            fps=fps_val, body_height=body_height,
            radius=float(reg.get("radius_mean", 0.06)),
            lever_length=float(reg.get("lever_length", 0.06)),
            medial_gap=float(reg.get("medial_gap", 0.03)),
            medial_sign=reg.get("medial_sign"),
            unit_scale=unit_scale,
            allow_translate=allow_trans,
            allow_scale=allow_scale,
            squash_atten=squash_atten,
        )
        n_frames = max(n_frames, len(pos))
        if mode == "MESH":
            j_name = (proxy_map.get(rkey) or {}).get("jiggle") or f"AngeloJig_{arm_obj.name}_{rkey}_J"[:60]
            emp_j = bpy.data.objects.get(j_name)
            if emp_j is not None:
                saved_empties[emp_j.name] = (emp_j.matrix_basis.copy(), str(emp_j.rotation_mode))
                solved_preview[rkey] = ("EMPTY", emp_j.name, sol["loc"], sol["quat_wxyz"], sol["scale"], True, True)
        else:
            if binfo and binfo["bone_name"] in arm_obj.pose.bones:
                bname = binfo["bone_name"]
                pb = arm_obj.pose.bones[bname]
                saved_bones[bname] = (pb.location.copy(), pb.rotation_quaternion.copy(), pb.rotation_euler.copy(), pb.scale.copy())
                locs, quats, scales = bj_bake._transform_trs_to_bone_space(
                    arm_obj, bname, reg, sol["loc"], sol["quat_wxyz"], sol["scale"], allow_scale=allow_scale,
                )
                solved_preview[rkey] = ("BONE", bname, locs, quats, scales, allow_trans, allow_scale)

    if not solved_preview or n_frames == 0:
        return False, iface_(n_("No active jiggle regions to preview."))

    preview_ctx = {
        "armature_name": arm_obj.name,
        "saved_empties": saved_empties,
        "saved_bones": saved_bones,
        "solved": solved_preview,
        "n_frames": n_frames,
        "idx": 0,
        "restore_pose_position": restore_pose_position,
        "on_done": on_done,
    }
    _BOUNCE_PREVIEW = preview_ctx

    def _tick():
        if _BOUNCE_PREVIEW is not preview_ctx:
            return None
        i = preview_ctx["idx"]
        if i >= preview_ctx["n_frames"]:
            stop_test_bounce_preview()
            return None
        arm = bpy.data.objects.get(preview_ctx["armature_name"])
        for kind, target_name, locs, quats, scales, allow_t, allow_s in preview_ctx["solved"].values():
            if i >= len(locs):
                continue
            if kind == "EMPTY":
                o = bpy.data.objects.get(target_name)
                if o is not None:
                    o.location = tuple(float(x) for x in locs[i])
                    o.rotation_mode = "QUATERNION"
                    o.rotation_quaternion = tuple(float(x) for x in quats[i])
                    o.scale = tuple(float(x) for x in scales[i])
            elif kind == "BONE" and arm is not None and target_name in arm.pose.bones:
                pb = arm.pose.bones[target_name]
                if allow_t:
                    pb.location = tuple(float(x) for x in locs[i])
                if pb.rotation_mode == "QUATERNION":
                    pb.rotation_quaternion = tuple(float(x) for x in quats[i])
                else:
                    q = Quaternion((float(quats[i, 0]), float(quats[i, 1]), float(quats[i, 2]), float(quats[i, 3])))
                    pb.rotation_euler = q.to_euler(pb.rotation_mode)
                if allow_s:
                    pb.scale = tuple(float(x) for x in scales[i])
        preview_ctx["idx"] = i + 1
        try:
            bpy.context.view_layer.update()
        except Exception:
            pass
        return 1.0 / 60.0

    bpy.app.timers.register(_tick, first_interval=0.0)
    return True, iface_(n_("Testing bounce preview ({hops} hops)..."), hops=hops)


def remove_body_jiggle(scene, params, *, operation_target=None, allow_active_fallback=True):
    """Losslessly remove Body Jiggle from armature, body & garments, resolving renamed meshes by UID."""
    stop_test_bounce_preview()
    arm_obj, body_obj, garments = _resolve_armature_and_body(
        scene, params,
        operation_target=operation_target,
        allow_active_fallback=allow_active_fallback,
        use_saved_garments=True,
    )
    if arm_obj is None:
        raise RefusalError("No armature found to remove Body Jiggle from.", code="VALIDATION", details={"reason": "NOT_FOUND"})
    state = bj_sample.read_jiggle_state(arm_obj)
    if not state:
        return {"armature": arm_obj.name, "removed": False, "restored_vertices": 0, "note": "No Body Jiggle setup present."}

    meshes = []
    seen = set()
    for candidate in (
        [bj_sample.find_mesh_by_uid_or_name(scene, state.get("body_uid"), state.get("body_object"), arm_obj=arm_obj)]
        + [
            bj_sample.find_mesh_by_uid_or_name(scene, (state.get("garment_uids") or {}).get(gnm), gnm, arm_obj=arm_obj)
            or bj_sample.find_mesh_by_uid_or_name(scene, (state.get("garment_uids") or {}).get(gnm), gnm, arm_obj=None)
            for gnm in (state.get("garments") or ())
        ]
        + ([body_obj] if body_obj is not None else [])
        + list(garments)
    ):
        if candidate is not None and candidate.name not in seen:
            seen.add(candidate.name)
            meshes.append(candidate)

    # Clean Mesh & Coupled IPC artifacts, restore Bone weights safely (refuse deleting bones if a backup is unresolved!), & clean VRM springs
    bj_coupled.remove_ipc_bake_artifacts(scene, arm_obj, meshes, state=state)
    gn_builder.remove_mesh_mode_artifacts(scene, arm_obj, meshes, state=state)
    restored_verts, unresolved_meshes, r_warns = _restore_mesh_backups_for_state(scene, state, arm_obj=arm_obj, delete_injected_groups=True)
    bj_bake.remove_bone_mode_artifacts(arm_obj, state, delete_injected_bones=(not unresolved_meshes))
    vrm_removed = bj_export.remove_vrm_jiggle_springs(arm_obj, state)

    bj_sample.clear_jiggle_state(arm_obj)
    _TRAJECTORY_CACHE.pop(int(getattr(arm_obj, "session_uid", id(arm_obj))), None)
    bpy.context.view_layer.update()
    return {
        "armature": arm_obj.name,
        "removed": True,
        "previous_mode": state.get("mode"),
        "restored_vertices": restored_verts,
        "unresolved_backup_meshes": unresolved_meshes,
        "vrm_springs_removed": vrm_removed,
        "meshes_cleaned": [m.name for m in meshes],
        "warnings": r_warns,
    }


def _next_ops_for_result(op, res):
    if op == "INSPECT":
        if not res.get("configured"):
            return ["body_jiggle_ops(operation='SETUP')"]
        if res.get("animation_changed"):
            return ["body_jiggle_ops(operation='UPDATE')"]
        if res.get("mode") == "BONE":
            return ["body_jiggle_ops(operation='EXPORT_PHYSICS', export_target='VRM')"]
        return ["body_jiggle_ops(operation='TEST_BOUNCE')"]
    if op in ("SETUP", "UPDATE", "ADJUST_REGIONS"):
        if not res.get("enabled_regions"):
            return ["body_jiggle_ops(operation='SETUP', force_enable=True)", "angelo.body_jiggle_regions_modal"]
        if res.get("mode") == "BONE":
            return ["body_jiggle_ops(operation='EXPORT_PHYSICS', export_target='VRM', export_mode='RUNTIME')"]
        return ["body_jiggle_ops(operation='TEST_BOUNCE')", "body_jiggle_ops(operation='UPDATE', mode='BONE')"]
    if op == "EXPORT_PHYSICS":
        if res.get("export_target") in ("VRM", "ALL") and res.get("export_mode") == "RUNTIME":
            return ["angelo.export_vrm"]
        return []
    return []


def apply_body_jiggle_ops(context, operation):
    """Unified entry point for ``body_jiggle_ops`` native v4.0.0 action."""
    t0 = time.perf_counter()
    p = operation.get("parameters") or {}
    op = str(p.get("operation") or "INSPECT").upper()
    op_target = operation.get("target")
    scene = context.scene

    # Honor dry_run=True strictly as read-only planning (zero scene mutations, zero disk writes)!
    if bool(p.get("dry_run", False)) and op not in ("INSPECT", "TEST_BOUNCE"):
        plan = preflight_body_jiggle_staged(scene, p, operation_target=op_target)
        plan["dry_run"] = True
        plan["planned_operation"] = op
        return make_measured_receipt(
            "body_jiggle_ops", op,
            measured=plan,
            warnings=plan.get("warnings") or (),
            next_ops=[f"body_jiggle_ops(operation='{op}', dry_run=False)"],
            scene_changed=False,
            undo_steps=0,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "INSPECT":
        res = inspect_body_jiggle(scene, p, operation_target=op_target, allow_active_fallback=True)
        return make_measured_receipt(
            "body_jiggle_ops", op,
            measured=res,
            warnings=res.get("warnings") or (),
            next_ops=_next_ops_for_result(op, res),
            scene_changed=False,
            undo_steps=0,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "TEST_BOUNCE":
        res = run_test_bounce_readonly(scene, p, operation_target=op_target, allow_active_fallback=True)
        return make_measured_receipt(
            "body_jiggle_ops", op,
            measured=res,
            scene_changed=False,
            undo_steps=0,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op in ("SETUP", "UPDATE", "ADJUST_REGIONS"):
        res = setup_or_update_body_jiggle(
            scene, p,
            is_update=(op in ("UPDATE", "ADJUST_REGIONS")),
            is_region_adjust=(op == "ADJUST_REGIONS"),
            operation_target=op_target,
            allow_active_fallback=(op_target is None and not p.get("armature") and not p.get("target_object")),
        )
        changed = [x for x in (res.get("armature"), res.get("body_object"), *(res.get("garments") or ())) if x]
        return make_measured_receipt(
            "body_jiggle_ops", op,
            measured=res,
            changed=changed,
            warnings=res.get("warnings") or (),
            next_ops=_next_ops_for_result(op, res),
            scene_changed=True,
            undo_steps=1,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "EXPORT_PHYSICS":
        arm_obj, _body, _garms = _resolve_armature_and_body(
            scene, p, operation_target=op_target,
            allow_active_fallback=(op_target is None and not p.get("armature") and not p.get("target_object")),
            use_saved_garments=True,
        )
        if arm_obj is None:
            raise RefusalError("EXPORT_PHYSICS requires a rigged character armature.", code="VALIDATION", details={"reason": "NOT_FOUND"})
        res = bj_export.export_body_jiggle_physics(
            scene, arm_obj,
            export_target=p.get("export_target", "VRM"),
            export_mode=p.get("export_mode", "RUNTIME"),
            output_dir=p.get("output_dir"),
            overwrite=bool(p.get("overwrite", False)),
            disk_journal=getattr(context, "disk_journal", None),
        )
        has_files = bool(res.get("files_written"))
        scene_ch = bool(res.get("scene_changed", False))
        return make_measured_receipt(
            "body_jiggle_ops", op,
            measured=res,
            changed=[arm_obj.name] if scene_ch else (),
            artifacts=res.get("files_written") or (),
            warnings=res.get("warnings") or (),
            external_effects=list(res["files_written"]) if has_files else (),
            next_ops=_next_ops_for_result(op, res),
            scene_changed=scene_ch,
            undo_steps=1 if scene_ch else 0,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "REMOVE":
        res = remove_body_jiggle(
            scene, p, operation_target=op_target,
            allow_active_fallback=(op_target is None and not p.get("armature") and not p.get("target_object")),
        )
        removed = bool(res.get("removed"))
        return make_measured_receipt(
            "body_jiggle_ops", op,
            measured=res,
            changed=[res["armature"]] if removed else (),
            warnings=res.get("warnings") or (),
            scene_changed=removed,
            undo_steps=1 if removed else 0,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    raise RefusalError(f"Unsupported body_jiggle_ops operation: {op!r}", code="UNSUPPORTED")
