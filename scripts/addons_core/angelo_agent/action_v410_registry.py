# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Aggregated Angelo v4.1.0 native-action specs, read-only guards & dispatch (NO_NUMPY_OK).

Adds 6 multiplexed top-level verbs staying well under prompt byte ceilings:
``proc_motion_ops``, ``hair_salon_ops``, ``snow_env_ops``, ``level_blockout_ops``,
``flex_folds_ops``, and ``cine_camera_ops``. Entries #4 (Matsynth PBR) and #6
(Hair Semantic Diff & Lock Patch) extend existing verbs with zero new top-level verb overhead.
"""

from .studios.cine_camera import spec as _cc
from .studios.flex_folds import spec as _ff
from .studios.hair_salon import spec as _hs
from .studios.level_blockout import spec as _lb
from .studios.procedural_motion import spec as _pm
from .studios.snow_env import spec as _sn
from .studios.vrm_studio import spec as _vrm

V410_SCHEMAS = {
    **_pm.PROC_MOTION_SCHEMAS,
    **_hs.HAIR_SALON_SCHEMAS,
    **_sn.SNOW_ENV_SCHEMAS,
    **_lb.LEVEL_BLOCKOUT_SCHEMAS,
    **_ff.FLEX_FOLDS_SCHEMAS,
    **_cc.CINE_CAMERA_SCHEMAS,
    **_vrm.VRM_STUDIO_SCHEMAS,
}

V410_SCENE_KINDS = (
    set(_pm.PROC_MOTION_SCENE_KINDS)
    | set(_hs.HAIR_SALON_SCENE_KINDS)
    | set(_sn.SNOW_ENV_SCENE_KINDS)
    | set(_lb.LEVEL_BLOCKOUT_SCENE_KINDS)
    | set(_ff.FLEX_FOLDS_SCENE_KINDS)
    | set(_cc.CINE_CAMERA_SCENE_KINDS)
    | set(_vrm.VRM_STUDIO_SCENE_KINDS)
)

V410_MUTATIONS = {
    **_pm.PROC_MOTION_MUTATIONS,
    **_hs.HAIR_SALON_MUTATIONS,
    **_sn.SNOW_ENV_MUTATIONS,
    **_lb.LEVEL_BLOCKOUT_MUTATIONS,
    **_ff.FLEX_FOLDS_MUTATIONS,
    **_cc.CINE_CAMERA_MUTATIONS,
    **_vrm.VRM_STUDIO_MUTATIONS,
}

V410_NOTES = {
    **_pm.PROC_MOTION_NOTES,
    **_hs.HAIR_SALON_NOTES,
    **_sn.SNOW_ENV_NOTES,
    **_lb.LEVEL_BLOCKOUT_NOTES,
    **_ff.FLEX_FOLDS_NOTES,
    **_cc.CINE_CAMERA_NOTES,
    **_vrm.VRM_STUDIO_NOTES,
}

V410_GEOMETRY_KEEPS = (
    set(_pm.PROC_MOTION_GEOMETRY_KEEPS)
    | set(_hs.HAIR_SALON_GEOMETRY_KEEPS)
    | set(_sn.SNOW_ENV_GEOMETRY_KEEPS)
    | set(_lb.LEVEL_BLOCKOUT_GEOMETRY_KEEPS)
    | set(_ff.FLEX_FOLDS_GEOMETRY_KEEPS)
    | set(_cc.CINE_CAMERA_GEOMETRY_KEEPS)
    | set(_vrm.VRM_STUDIO_GEOMETRY_KEEPS)
)

V410_READ_ONLY_OPS = frozenset({
    ("deformable_physics_sim", "INSPECT_IPC"),
    ("deformable_physics_sim", "INSPECT_SWEEP"),
    ("deformable_physics_sim", "CHECK_FIT_SLIDE"),
    ("multiphysics_coupled_sim", "INSPECT_JOLT"),
    ("garment_procedural_shell", "YARN_WEAVE_INSPECT"),
    ("garment_procedural_shell", "COSTUME_TRIM_INSPECT"),
    ("garment_procedural_shell", "FINISHED_VIEW_INSPECT"),
    ("garment_pattern_graph", "SUGGEST_SEAMS"),
    ("multiphysics_coupled_sim", "DOMAIN_PREVIEW"),
    ("multiphysics_coupled_sim", "INSPECT_FLOW"),
    ("multiphysics_coupled_sim", "INSPECT_RECIPE"),
    ("fluid_liquid_sim", "INSPECT_APIC"),
    ("proc_motion_ops", "INSPECT"),
    ("proc_motion_ops", "LIST_BANK"),
    ("hair_salon_ops", "INSPECT"),
    ("hair_salon_ops", "LIST_PRESETS"),
    ("hair_salon_ops", "GUIDE_CAGE_INSPECT"),
    ("snow_env_ops", "INSPECT"),
    ("level_blockout_ops", "INSPECT"),
    ("level_blockout_ops", "CHECK_TRAVERSAL"),
}) | _ff.FLEX_FOLDS_READ_ONLY_OPS | _cc.CINE_CAMERA_READ_ONLY_OPS | _vrm.VRM_STUDIO_READ_ONLY_OPS

V410_REF_SPECS = {
    "proc_motion_ops": (("target", "facial_mesh"), ("ground_objects", "exclude_objects"), ()),
    "hair_salon_ops": (("target", "head_object"), (), ()),
    "snow_env_ops": (("terrain_object",), ("target_objects", "obstacle_objects"), ()),
    "level_blockout_ops": (("target", "target_b"), ("targets",), ()),
    **_ff.FLEX_FOLDS_REF_SPECS,
    **_cc.CINE_CAMERA_REF_SPECS,
    **_vrm.VRM_STUDIO_REF_SPECS,
}


def _iter_proc_motion_nested_refs(params):
    """Yield every string scene-object reference nested inside ``proc_motion_ops`` geometry/segment fields."""
    if not isinstance(params, dict):
        return
    for wp in params.get("waypoints") or ():
        if isinstance(wp, str) and wp.strip():
            yield wp
    for st in params.get("stairs") or ():
        if isinstance(st, dict):
            for k in ("start", "end"):
                v = st.get(k)
                if isinstance(v, str) and v.strip():
                    yield v
    for pl in params.get("platforms") or ():
        if isinstance(pl, dict):
            v = pl.get("center")
            if isinstance(v, str) and v.strip():
                yield v
    for rm in params.get("ramps") or ():
        if isinstance(rm, dict):
            for k in ("start", "end"):
                v = rm.get(k)
                if isinstance(v, str) and v.strip():
                    yield v
    for seg in params.get("segments") or ():
        if not isinstance(seg, dict):
            continue
        for wp in seg.get("waypoints") or ():
            if isinstance(wp, str) and wp.strip():
                yield wp
        for k in ("target", "landing", "start", "position", "look_at"):
            v = seg.get(k)
            if isinstance(v, str) and v.strip():
                yield v
        st_raw = seg.get("stairs")
        st_list = st_raw if isinstance(st_raw, list) else ([st_raw] if isinstance(st_raw, dict) else [])
        for st in st_list:
            if isinstance(st, dict):
                for k in ("start", "end"):
                    v = st.get(k)
                    if isinstance(v, str) and v.strip():
                        yield v
        pl = seg.get("platform")
        if isinstance(pl, dict):
            v = pl.get("center")
            if isinstance(v, str) and v.strip():
                yield v
        rm = seg.get("ramp")
        if isinstance(rm, dict):
            for k in ("start", "end"):
                v = rm.get(k)
                if isinstance(v, str) and v.strip():
                    yield v


def extract_v410_extra_refs(kind, operation):
    """Return nested/envelope object references for v4.1.0 verbs beyond flat ``V410_REF_SPECS``."""
    params = operation.get("parameters") or {}
    refs = []
    if kind == "proc_motion_ops":
        op_tgt = operation.get("target")
        if isinstance(op_tgt, str) and op_tgt.strip() and not op_tgt.startswith("scn:") and op_tgt != "scene":
            refs.append(op_tgt)
        for r in _iter_proc_motion_nested_refs(params):
            if r not in refs:
                refs.append(r)
    elif kind == "cine_camera_ops":
        arm = params.get("arm")
        if isinstance(arm, dict):
            at = arm.get("target_object")
            if isinstance(at, str) and at.strip():
                refs.append(at)
        op_tgt = operation.get("target")
        if (
            not params.get("camera_object")
            and isinstance(op_tgt, str)
            and op_tgt.strip()
            and not op_tgt.startswith("scn:")
            and op_tgt != "scene"
            and op_tgt not in refs
        ):
            refs.append(op_tgt)
    elif kind == "hair_dynamics_sim":
        air = params.get("airflow")
        if isinstance(air, dict):
            for noz in (air.get("nozzles") or ()):
                if isinstance(noz, dict) and isinstance(noz.get("object"), str) and noz["object"].strip():
                    if noz["object"].strip() not in refs:
                        refs.append(noz["object"].strip())
    return refs


def remap_v410_extra_refs(kind, params, remap_fn):
    """Mutate ``params`` in-place to remap nested v4.1.0 object references via ``remap_fn``."""
    if not isinstance(params, dict):
        return
    if kind == "proc_motion_ops":
        if isinstance(params.get("waypoints"), list):
            params["waypoints"] = [remap_fn(wp) if isinstance(wp, str) else wp for wp in params["waypoints"]]
        for st in params.get("stairs") or ():
            if isinstance(st, dict):
                for k in ("start", "end"):
                    if isinstance(st.get(k), str):
                        st[k] = remap_fn(st[k])
        for pl in params.get("platforms") or ():
            if isinstance(pl, dict) and isinstance(pl.get("center"), str):
                pl["center"] = remap_fn(pl["center"])
        for rm in params.get("ramps") or ():
            if isinstance(rm, dict):
                for k in ("start", "end"):
                    if isinstance(rm.get(k), str):
                        rm[k] = remap_fn(rm[k])
        for seg in params.get("segments") or ():
            if not isinstance(seg, dict):
                continue
            if isinstance(seg.get("waypoints"), list):
                seg["waypoints"] = [remap_fn(wp) if isinstance(wp, str) else wp for wp in seg["waypoints"]]
            for k in ("target", "landing", "start", "position", "look_at"):
                if isinstance(seg.get(k), str):
                    seg[k] = remap_fn(seg[k])
            st_raw = seg.get("stairs")
            st_list = st_raw if isinstance(st_raw, list) else ([st_raw] if isinstance(st_raw, dict) else [])
            for st in st_list:
                if isinstance(st, dict):
                    for k in ("start", "end"):
                        if isinstance(st.get(k), str):
                            st[k] = remap_fn(st[k])
            pl = seg.get("platform")
            if isinstance(pl, dict) and isinstance(pl.get("center"), str):
                pl["center"] = remap_fn(pl["center"])
            rm = seg.get("ramp")
            if isinstance(rm, dict):
                for k in ("start", "end"):
                    if isinstance(rm.get(k), str):
                        rm[k] = remap_fn(rm[k])
    elif kind == "cine_camera_ops":
        arm = params.get("arm")
        if isinstance(arm, dict) and isinstance(arm.get("target_object"), str):
            arm["target_object"] = remap_fn(arm["target_object"])
    elif kind == "hair_dynamics_sim":
        air = params.get("airflow")
        if isinstance(air, dict):
            for noz in (air.get("nozzles") or ()):
                if isinstance(noz, dict) and isinstance(noz.get("object"), str) and noz["object"].strip():
                    noz["object"] = remap_fn(noz["object"])


def is_v410_read_only(kind, params):
    """Return True if a v4.1.0 verb call performs zero scene mutations."""
    op = str(params.get("operation") or params.get("action") or "").upper()
    if (kind, op) in V410_READ_ONLY_OPS:
        return True
    if kind == "proc_motion_ops":
        if op in {"COMPOSE_TRAVERSAL", "GENERATE_GAIT", "COMPOSE_GESTURE", "APPLY_BANK_CLIP", "SOLVE_SPARSE_POSES"} and bool(params.get("dry_run", False)):
            return True
    if kind == "flex_folds_ops" and op == "EXPORT_RUNTIME" and bool(params.get("dry_run", False)):
        return True
    if kind == "cine_camera_ops":
        if op in {"COMPILE_SHOT", "AUTO_FIX", "APPLY_LENS_KIT", "BAKE_SHOT", "REMOVE_SHOT", "SPAWN_GEAR_PROXY", "REMOVE_GEAR_PROXY"} and bool(params.get("dry_run", False)):
            return True
        if op == "EXPORT_FOOTSTEPS" and (bool(params.get("dry_run", False)) or not bool(params.get("create_markers", True))):
            return True
    if kind == "vrm_studio_ops":
        if op in {"BAKE_SPRINGS", "EXPORT_VRM", "EXPORT_VRMA"} and bool(params.get("dry_run", False)):
            return True
    return False


def dispatch_v410_live(context, operation):
    """Dispatch any of the v4.1.0 multiplexed verbs to its live studio kernel."""
    kind = operation["kind"]
    if kind == "proc_motion_ops":
        from .studios.procedural_motion.ops import apply_proc_motion_ops
        return apply_proc_motion_ops(context, operation)
    if kind == "hair_salon_ops":
        from .studios.hair_salon.ops import apply_hair_salon_ops
        return apply_hair_salon_ops(context, operation)
    if kind == "snow_env_ops":
        from .studios.snow_env.ops import apply_snow_env_ops
        return apply_snow_env_ops(context, operation)
    if kind == "level_blockout_ops":
        from .studios.level_blockout.ops import apply_level_blockout_ops
        return apply_level_blockout_ops(context, operation)
    if kind == "flex_folds_ops":
        from .studios.flex_folds.ops import apply_flex_folds_ops
        return apply_flex_folds_ops(context, operation)
    if kind == "cine_camera_ops":
        from .studios.cine_camera.ops import apply_cine_camera_ops
        return apply_cine_camera_ops(context, operation)
    if kind == "vrm_studio_ops":
        from .studios.vrm_studio.ops import apply_vrm_studio_ops
        return apply_vrm_studio_ops(context, operation)
    return None
