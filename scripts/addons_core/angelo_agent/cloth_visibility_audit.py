# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Full-ROM multi-camera clothing visibility & poke-through audit (Blender entrypoint + operator).

Sweeps deterministic full-ROM avatar poses across canonical 360-degree (and optional elevation)
cameras using the pure-NumPy software rasterizer in ``cloth_visibility_math`` so macOS, Windows,
and Linux produce identical headless results without a GPU or display.
"""

import json

import bpy

from . import card_scene
from .cloth_body_eval import eval_body_rest_world, find_body_armature, score_body_candidate
from .cloth_pose_eval import _query_surface_batch
from .cloth_refit_align import infer_body_frame
from .cloth_refit_pose_spec import BILATERAL_POSE_ROLES, POSE_DEFINITIONS, POSE_PROFILES
from .cloth_refit_poses import (
    apply_pose_definition_full,
    armature_bones_world,
    close_world_surface,
    eval_garment_world,
    eval_world_surface,
    muted_body_masks,
    muted_pose_constraints,
    restore_pose,
    snapshot_pose,
    verify_pose_applied,
)
from .cloth_refit_spec import MAX_BODY_VERTS, MAX_GARMENT_VERTS
from .cloth_refit_state import check_armature_rest_matrices, check_invertible_matrix, check_mesh_finite_coords
from .cloth_visibility_math import (  # noqa: F401
    ALL_10_CAMERAS,
    BODY_REGIONS,
    CAMERA_DIRECTIONS,
    CANONICAL_8_CAMERAS,
    DEFAULT_EXEMPT_REGIONS,
    audit_pose_visibility,
    build_audit_cameras,
    classify_body_vertex_regions,
    infer_covered_vertex_mask,
    resolve_camera_names,
    summarize_findings,
)
from .display_text import Text, error_message
from .refusal_codes import RefusalError
from .ui_text import n_, rpt_
from .v300_path_guard import require_write_path

_LAST_ROM_CHECK_RECEIPT = {}

_ROM_POSE_ITEMS = (
    ("FULL", n_("Full ROM Battery"), n_("Complete full-ROM upper, torso, and lower body poses")),
    ("EXTENDED", n_("Extended ROM Battery"), n_("Complete full-ROM battery including arms down/back and hip splits")),
    ("STANDARD", n_("Standard Poses"), n_("Arms, torso twist, crouch, and shrug")),
    ("UPPER_BODY", n_("Upper Body"), n_("Arms, torso twist, cross-reach, and shrug")),
    ("LOWER_BODY", n_("Lower Body"), n_("Crouch, stride, seated, and deep squat poses")),
    ("PRE_SIM_SCREEN", n_("Pre-Sim Screen"), n_("Fast 3-pose arm, cross-reach, and seated screen")),
)


def last_rom_check_receipt():
    """Return a shallow copy of the most recent ``angelo.clothing_rom_check`` receipt."""
    return dict(_LAST_ROM_CHECK_RECEIPT)


def _resolve_output_dir(output_dir):
    raw = str(output_dir or "").strip()
    if not raw:
        return None
    if "\0" in raw:
        require_write_path(raw, forbid_symlinks=True)
    if raw.startswith("//"):
        if hasattr(bpy, "data") and not getattr(bpy.data, "filepath", ""):
            raise RefusalError("Save the .blend file before using a '//' relative output_dir", code="VALIDATION")
        if hasattr(bpy, "path"):
            raw = bpy.path.abspath(raw)
    return str(require_write_path(raw, forbid_symlinks=True))


def _required_pose_roles(pose_id):
    spec = POSE_DEFINITIONS.get(pose_id)
    if spec is None:
        return ()
    _cat, primary_role, _rots = spec
    bilateral = BILATERAL_POSE_ROLES.get(pose_id)
    return tuple(bilateral) if bilateral else (primary_role,)


def _normalize_garment_objs(garment_objs, body_obj):
    if garment_objs is None:
        return []
    if hasattr(garment_objs, "type"):
        raw = [garment_objs]
    else:
        raw = list(garment_objs)
    seen, out = set(), []
    for obj in raw:
        if obj is None or obj == body_obj or id(obj) in seen:
            continue
        if getattr(obj, "type", None) != "MESH":
            raise ValueError("Garment '%s' must be a mesh object" % getattr(obj, "name", obj))
        seen.add(id(obj))
        out.append(obj)
    return out


def _body_tri_penetration_depths(surf, garment_meshes):
    """Compute per-body-triangle 3D penetration depths (meters) across all evaluated garments."""
    import numpy as np

    n_bt = len(surf["tris_np"])
    pen = np.zeros(n_bt, dtype=np.float64)
    if n_bt == 0 or (surf["nbvh"] is None and surf["bvh"] is None):
        return pen
    hidden = surf["hidden_tris"]
    for gv, gt in garment_meshes:
        if len(gv) == 0:
            continue
        pts_list = [gv]
        if len(gt) > 0:
            pts_list.append((gv[gt[:, 0]] + gv[gt[:, 1]] + gv[gt[:, 2]]) / 3.0)
        pts = np.vstack(pts_list)
        _loc, _nrm, sd, ti = _query_surface_batch(pts, surf["bvh"], surf["nbvh"], None)
        hit = (ti >= 0) & (ti < n_bt) & (sd < -0.0003)
        if not np.any(hit):
            continue
        for t_idx, depth in zip(ti[hit].tolist(), (-sd[hit]).tolist()):
            if hidden and t_idx in hidden:
                continue
            if depth > pen[t_idx]:
                pen[t_idx] = depth
    return pen


def run_clothing_rom_check(
    garment_objs,
    body_obj,
    armature_obj=None,
    *,
    pose_profile="FULL",
    cameras=8,
    output_dir=None,
    exempt_regions=DEFAULT_EXEMPT_REGIONS,
    resolution=256,
    min_area_cm2=0.15,
    min_pixels=4,
    covered_region_mask=None,
    scene=None,
    view_layer=None,
):
    """Sweep full-ROM poses and audit all garments together from every camera angle."""
    import numpy as np

    if body_obj is None or getattr(body_obj, "type", None) != "MESH":
        raise ValueError("body_obj must be a valid mesh object")
    garments = _normalize_garment_objs(garment_objs, body_obj)
    if not garments:
        raise ValueError("Provide at least one garment mesh distinct from body_obj")
    if len(body_obj.data.vertices) > MAX_BODY_VERTS:
        raise OverflowError("Target body vertex count exceeds the %d vertex limit" % MAX_BODY_VERTS)
    if len(body_obj.data.vertices) < 4 or len(body_obj.data.polygons) == 0:
        raise ValueError("Target body mesh must contain valid geometry with faces")
    check_mesh_finite_coords(body_obj.data, body_obj.name)
    check_invertible_matrix(body_obj.matrix_world, body_obj.name)
    for g in garments:
        if len(g.data.vertices) > MAX_GARMENT_VERTS:
            raise OverflowError("Garment '%s' exceeds the %d vertex limit" % (g.name, MAX_GARMENT_VERTS))
        if len(g.data.vertices) < 3:
            raise ValueError("Garment '%s' must contain valid geometry" % g.name)
        check_mesh_finite_coords(g.data, g.name)
        check_invertible_matrix(g.matrix_world, g.name)

    eff_out_dir = _resolve_output_dir(output_dir)
    arm = armature_obj or find_body_armature(body_obj)
    check_armature_rest_matrices(arm, garments[0])
    eff_scene = scene if scene is not None else bpy.context.scene
    eff_layer = view_layer if view_layer is not None else bpy.context.view_layer

    b_world, _be, _bt, _bs = eval_body_rest_world(body_obj)
    arm_bones = armature_bones_world(arm)
    body_frame = infer_body_frame(b_world, arm_bones)
    rest_v_regs = classify_body_vertex_regions(b_world, body_frame, bones=arm_bones)
    pose_list = list(POSE_PROFILES.get(pose_profile, POSE_PROFILES["FULL"]))
    cam_names = resolve_camera_names(cameras)
    orient = getattr(body_frame, "orient", None)
    saved = snapshot_pose(arm, eff_scene)
    target_bones = set(body_frame.bone_roles.values())

    all_findings = []
    per_pose = []
    poses_requested = list(pose_list)
    poses_applied = []
    poses_skipped = []
    poses_evaluated = []
    unverified_poses = []
    eff_covered_mask = None if covered_region_mask is None else np.asarray(covered_region_mask, dtype=bool)
    eval_v_regs = rest_v_regs

    try:
        with muted_pose_constraints(arm, target_bones):
            restore_pose(arm, None, (saved[0], None))
            eff_layer.update()
            rest_pose_mats = (
                {pb.name: pb.matrix.to_3x3().copy() for pb in arm.pose.bones if pb.name in target_bones}
                if (arm is not None and arm.pose is not None) else {}
            )
            with muted_body_masks(body_obj, eff_layer.depsgraph) as mask_specs:
                def _audit_one(label, *, need_update=True):
                    nonlocal eff_covered_mask, eval_v_regs
                    if need_update:
                        eff_layer.update()
                    depsgraph = eff_layer.depsgraph
                    surf = eval_world_surface(body_obj, depsgraph, mask_specs=mask_specs)
                    try:
                        bv, bt = surf["verts_np"], surf["tris_np"]
                        g_meshes = [eval_garment_world(g, depsgraph) for g in garments]
                        if len(bv) != len(eval_v_regs):
                            if label == "rest":
                                eval_v_regs = classify_body_vertex_regions(bv, body_frame, bones=arm_bones)
                            pose_v_regs = eval_v_regs if len(bv) == len(eval_v_regs) else classify_body_vertex_regions(bv, body_frame)
                        else:
                            pose_v_regs = eval_v_regs

                        if eff_covered_mask is None:
                            eff_covered_mask = infer_covered_vertex_mask(
                                bv, bt, g_meshes, pose_v_regs,
                                orient=orient, cameras=cam_names, exempt_regions=exempt_regions,
                            )
                        cov_for_pose = eff_covered_mask if len(eff_covered_mask) == len(bv) else None
                        tri_pen = _body_tri_penetration_depths(surf, g_meshes)
                        p_findings = audit_pose_visibility(
                            bv, bt, g_meshes,
                            pose=label, cameras=cam_names, orient=orient, body_frame=body_frame,
                            body_vert_regions=pose_v_regs, covered_region_mask=cov_for_pose,
                            exempt_regions=exempt_regions, body_tri_pen_m=tri_pen,
                            hidden_body_tris=surf["hidden_tris"], resolution=resolution,
                            min_pixels=min_pixels, min_area_cm2=min_area_cm2, output_dir=eff_out_dir,
                        )
                        poses_evaluated.append(label)
                        all_findings.extend(p_findings)
                        per_pose.append({
                            "pose_id": label,
                            "applied": True,
                            "findings_count": len(p_findings),
                            "poke_through_count": sum(1 for f in p_findings if f["kind"] == "poke_through"),
                            "open_gap_count": sum(1 for f in p_findings if f["kind"] == "open_gap"),
                            "max_depth_mm": max((f["max_depth_mm"] for f in p_findings), default=0.0),
                            "exposed_area_cm2": round(sum(f["area_cm2"] for f in p_findings), 2),
                            "regions": sorted({f["region"] for f in p_findings}),
                        })
                    finally:
                        close_world_surface(surf)

                restore_pose(arm, None, (saved[0], None))
                _audit_one("rest")
                if arm is None or getattr(arm, "pose", None) is None:
                    for pid in pose_list:
                        poses_skipped.append({"pose": pid, "reason": "no_armature"})
                elif pose_list:
                    for pid in pose_list:
                        bname, qloc, role_quats = apply_pose_definition_full(
                            arm, body_frame.bone_roles, pid, saved[0], orient=orient,
                        )
                        req_roles = _required_pose_roles(pid)
                        if bname is None or not req_roles or any(r not in role_quats for r in req_roles):
                            poses_skipped.append({"pose": pid, "reason": "missing_bones"})
                            continue
                        eff_layer.update()
                        seen_bones, check_pairs = set(), []
                        for rb, rq in [role_quats[r] for r in req_roles] + [(bname, qloc)]:
                            if rb not in seen_bones:
                                seen_bones.add(rb)
                                check_pairs.append((rb, rq))
                        applied = bool(rest_pose_mats) and all(
                            (rb in rest_pose_mats) and bool(verify_pose_applied(arm, rb, rest_pose_mats, rq))
                            for rb, rq in check_pairs
                        )
                        if not applied:
                            unverified_poses.append(pid)
                            poses_skipped.append({"pose": pid, "reason": "pose_not_applied"})
                            continue
                        _audit_one(pid, need_update=False)
                        poses_applied.append(pid)
                    restore_pose(arm, None, (saved[0], None))
    finally:
        restore_pose(arm, eff_scene, saved, restore_frame=False)
        eff_layer.update()

    all_findings.sort(key=lambda f: (
        0 if f["kind"] == "poke_through" else 1,
        -f["max_depth_mm"], -f["area_cm2"], f["pose"], f["camera"], f["region"],
    ))
    verified = len(poses_skipped) == 0
    return {
        "clean": len(all_findings) == 0 and verified,
        "verified": verified,
        "garments": [g.name for g in garments],
        "body": body_obj.name,
        "armature": arm.name if arm is not None else None,
        "pose_profile": str(pose_profile),
        "cameras": list(cam_names),
        "poses_requested": poses_requested,
        "poses_applied": poses_applied,
        "poses_skipped": poses_skipped,
        "poses_evaluated": poses_evaluated,
        "unverified_poses": list(dict.fromkeys(unverified_poses)),
        "total_findings": len(all_findings),
        "poke_through_count": sum(1 for f in all_findings if f["kind"] == "poke_through"),
        "open_gap_count": sum(1 for f in all_findings if f["kind"] == "open_gap"),
        "max_depth_mm": max((f["max_depth_mm"] for f in all_findings), default=0.0),
        "total_exposed_area_cm2": round(sum(f["area_cm2"] for f in all_findings), 2),
        "regions_affected": sorted({f["region"] for f in all_findings}),
        "per_pose": per_pose,
        "findings": all_findings,
        "summary": summarize_findings(all_findings),
    }


def _parse_garment_names(raw):
    text = str(raw or "").strip()
    if not text:
        return []
    if text.startswith("["):
        try:
            parsed = json.loads(text)
            if isinstance(parsed, list):
                return [str(x).strip() for x in parsed if str(x).strip()]
        except ValueError:
            pass
    return [tok.strip() for tok in text.split(",") if tok.strip()]


def _resolve_rom_targets(context, garment_names, body_name, armature_name):
    scope = card_scene.resolve(context)
    scene, layer = scope.scene, scope.view_layer()
    names = _parse_garment_names(garment_names)
    garments = []
    for gname in names:
        obj = scene.objects.get(gname)
        if obj is None:
            raise ValueError(Text(n_("Garment '{name}' was not found in the active scene"), name=gname))
        garments.append(obj)
    body = None
    if body_name:
        body = scene.objects.get(body_name)
        if body is None:
            raise ValueError(Text(n_("Target body '{name}' was not found in the active scene"), name=body_name))
    arm = None
    if armature_name:
        arm = scene.objects.get(armature_name)
        if arm is None or arm.type != "ARMATURE":
            raise ValueError(Text(n_("'{name}' must be an armature object"), name=armature_name))
    if body is None or not garments:
        selected = [o for o in scope.selected() if o.type == "MESH"]
        active = scope.active()
        if active is not None and active.type == "MESH" and active not in selected:
            selected.insert(0, active)
        if body is None and len(selected) >= 2:
            cands = [o for o in selected if o not in garments]
            body = max(cands, key=score_body_candidate) if cands else None
        if not garments and body is not None:
            garments = [o for o in selected if o != body]
    if body is None or not garments:
        raise ValueError(Text(n_("Select a target avatar body mesh and at least one garment mesh in the active scene")))
    scope.take([body] + garments + ([arm] if arm is not None else []))
    return scene, layer, garments, body, arm


class ANGELO_OT_clothing_rom_check(bpy.types.Operator):
    bl_idname = "angelo.clothing_rom_check"
    bl_label = "Check Clothing Full-ROM Visibility"
    bl_description = "Sweep full-ROM poses across camera angles to detect skin poke-through and open garment gaps"
    bl_options = {"REGISTER", "UNDO"}

    garment_names: bpy.props.StringProperty(name="Garments", default="")
    body_name: bpy.props.StringProperty(name="Target Body", default="")
    armature_name: bpy.props.StringProperty(name="Armature", default="")
    pose_profile: bpy.props.EnumProperty(name="Pose Battery", items=_ROM_POSE_ITEMS, default="FULL")
    cameras: bpy.props.IntProperty(name="Cameras", default=8, min=4, max=10)
    resolution: bpy.props.IntProperty(name="Resolution", default=256, min=64, max=512)
    output_dir: bpy.props.StringProperty(name="Diagnostic Folder", default="", subtype="DIR_PATH")

    def execute(self, context):
        try:
            scene, layer, garments, body, arm = _resolve_rom_targets(
                context, self.garment_names, self.body_name, self.armature_name,
            )
            for obj in [body] + garments:
                if obj.type != "MESH" or getattr(obj, "mode", "OBJECT") != "OBJECT" or getattr(obj.data, "is_editmode", False):
                    raise ValueError(Text(n_("Leave Edit Mode on '{name}' first"), name=obj.name))
            eff_arm = arm or find_body_armature(body)
            if eff_arm is not None and (getattr(eff_arm, "mode", "OBJECT") == "EDIT" or getattr(eff_arm.data, "is_editmode", False)):
                raise ValueError(Text(n_("Leave Edit Mode on '{name}' first"), name=eff_arm.name))
            res = run_clothing_rom_check(
                garments, body, eff_arm,
                pose_profile=self.pose_profile,
                cameras=self.cameras,
                output_dir=self.output_dir.strip() or None,
                resolution=self.resolution,
                scene=scene,
                view_layer=layer,
            )
        except (ValueError, OverflowError, OSError, card_scene.Refused) as err:
            self.report({"ERROR"}, error_message(err))
            return {"CANCELLED"}
        _LAST_ROM_CHECK_RECEIPT.clear()
        _LAST_ROM_CHECK_RECEIPT.update(res)
        self.report({"INFO"}, rpt_(
            "ROM visibility check ({poses} poses, {cams} views): {total} findings ({poke} poke-through, {gaps} open gaps)",
            poses=len(res["poses_evaluated"]), cams=len(res["cameras"]),
            total=res["total_findings"], poke=res["poke_through_count"], gaps=res["open_gap_count"],
        ))
        return {"FINISHED"}


CLASSES = (ANGELO_OT_clothing_rom_check,)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
