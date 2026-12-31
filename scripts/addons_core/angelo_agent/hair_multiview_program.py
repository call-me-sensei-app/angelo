# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Staged scene-program kernels, interactive curve triangulation, and Blender operators for Multi-View Hair Trace."""

import json

import bpy

from . import (
    hair_multiview_math as mvmath,
    hair_multiview_trace as mvtrace,
    hair_sculpt_core as core,
    hair_sculpt_ops as hops,
    hair_turnaround_view as tview,
)
from .action_budget import _update_stage
from .action_context import _mesh, _readback
from .action_hair_ops import _register_created
from .hair_sculpt_spec import PANEL_TAG, WALL_TAG
from .refusal_codes import RefusalError
from .program_names import current_name
from .ui_text import n_, rpt_
from .v300_path_guard import require_read_path, require_write_path

_LAST_TRACE_RECEIPT = {}
_TAG_CYCLE_VIEWS = ("FRONT", "LEFT", "BACK", "RIGHT", "FRONT_LEFT", "FRONT_RIGHT", "TOP")
_OPPOSITE_VIEW = {
    "FRONT": "BACK", "BACK": "FRONT", "LEFT": "RIGHT", "RIGHT": "LEFT",
    "FRONT_LEFT": "BACK_RIGHT", "BACK_RIGHT": "FRONT_LEFT",
    "FRONT_RIGHT": "BACK_LEFT", "BACK_LEFT": "FRONT_RIGHT",
}
ERR_NEED_TWO_CURVES = n_("Select at least 2 guide curves traced in different turnaround views")
ERR_NEED_CURVE_TAG = n_("Select at least one guide curve to tag its turnaround view")


def last_trace_receipt():
    return dict(_LAST_TRACE_RECEIPT)


def _set_trace_receipt(data):
    _LAST_TRACE_RECEIPT.clear()
    _LAST_TRACE_RECEIPT.update(data)


def _scene_has_ref_empty_planes(scene):
    if scene is None:
        return False
    return any(
        o.type == "EMPTY" and o.empty_display_type == "IMAGE" and o.name.lower().startswith("angelo_ref_")
        for o in scene.objects
    )


def _scene_has_ref_props(scene):
    return scene is not None and ("angelo_turnaround_refs" in scene or "angelo_ref_board_paths" in scene)


def _live_scene(context):
    """Return the live source scene distinct from ``context.scene`` when executing inside a staged context."""
    sc = getattr(context, "scene", None)
    live_hint = getattr(context, "live_scene", None)
    if live_hint is not None and live_hint != sc:
        return live_hint
    for orig in (getattr(context, "originals", None) or {}).values():
        for live_sc in getattr(orig, "users_scene", ()):
            if live_sc is not None and live_sc != sc:
                return live_sc
    cur_sc = getattr(bpy.context, "scene", None)
    if cur_sc is not None and cur_sc != sc:
        return cur_sc
    return None


def _ref_scene(context):
    """Return the scene holding read-only ``Angelo_Ref_*`` planes (preferring actual planes over path-only copies)."""
    sc = getattr(context, "scene", None)
    live_hint = getattr(context, "live_scene", None)
    candidates = []
    for cand in (sc, live_hint):
        if cand is not None and cand not in candidates:
            candidates.append(cand)
    for orig in (getattr(context, "originals", None) or {}).values():
        for live_sc in getattr(orig, "users_scene", ()):
            if live_sc is not None and live_sc not in candidates:
                candidates.append(live_sc)
    cur_sc = getattr(bpy.context, "scene", None)
    if cur_sc is not None and cur_sc not in candidates:
        candidates.append(cur_sc)
    for cand in candidates:
        if _scene_has_ref_empty_planes(cand):
            return cand
    for cand in candidates:
        if _scene_has_ref_props(cand):
            return cand
    return live_hint or (candidates[1] if len(candidates) > 1 else sc)


def _infer_curve_view(pts_3d):
    """Infer the turnaround view a planar 3D guide curve was traced from (smallest variance axis)."""
    if len(pts_3d) < 2:
        return "FRONT"
    xs, ys, zs = [p[0] for p in pts_3d], [p[1] for p in pts_3d], [p[2] for p in pts_3d]
    sx, sy, sz = max(xs) - min(xs), max(ys) - min(ys), max(zs) - min(zs)
    if sz <= min(sx, sy) * 0.35:
        return "TOP"
    if sy <= sx * 0.55:
        return "FRONT"
    if sx <= sy * 0.55:
        return "LEFT"
    u_fl = [0.7071 * (p[0] - p[1]) for p in pts_3d]
    u_fr = [0.7071 * (p[0] + p[1]) for p in pts_3d]
    return "FRONT_LEFT" if (max(u_fl) - min(u_fl)) >= (max(u_fr) - min(u_fr)) else "FRONT_RIGHT"


def trace_curves_multiview(scene, curve_objs, *, head_object=None, samples_v=18, **trace_kw):
    """Interactive helper: project 2+ traced Blender Curve objects into turnaround views and triangulate."""
    curves = [c for c in (curve_objs or ()) if c is not None and c.type == "CURVE"]
    if len(curves) < 2:
        raise RefusalError(ERR_NEED_TWO_CURVES, code="VALIDATION")
    center, def_scale, _rad = mvtrace.default_trace_frame(
        head_object, trace_kw.get("scalp_object"),
        depsgraph=trace_kw.get("depsgraph"), ortho_scale=trace_kw.get("ortho_scale"),
    )
    used_views, traces = {}, []
    for c_obj in curves:
        pts_w = core.sample_curve_world(c_obj, samples_v=max(12, int(samples_v)))
        raw_v = str(c_obj.get("angelo_trace_view", "") or "").strip()
        inferred = not bool(raw_v)
        if inferred:
            raw_v = _infer_curve_view(pts_w)
        cid, _y, _l, _t = mvmath.normalize_angle_id(raw_v)
        if cid in used_views:
            src_kind = "inferred" if inferred else "tagged"
            raise RefusalError(
                f"Curve {c_obj.name!r} {src_kind} duplicate turnaround view '{cid}' "
                f"(already used by {used_views[cid]!r}); use 'Tag View' to assign distinct views",
                code="VALIDATION",
            )
        used_views[cid] = c_obj.name
        pts_px = [mvmath.project_ortho_px(p, 512, 512, cid, center, def_scale) for p in pts_w]
        traces.append({"view": cid, "center_px": pts_px, "img_w": 512, "img_h": 512})
    # Curves are already projected in (center, def_scale); skip scene Angelo_Ref_* plane re-interpretation (P0-A).
    trace_kw["use_ref_planes"] = False
    return mvtrace.trace_lock_multiview(scene, traces, head_object=head_object, samples_v=samples_v, **trace_kw)


def apply_hair_multiview_trace(context, operation):
    """Staged kernel for ``hair_multiview_trace`` inside ``StagedActionContext``."""
    p = operation["parameters"]
    _update_stage(context)
    depsgraph = context.view_layer.depsgraph
    ref_sc = _ref_scene(context)

    head_obj = None
    if p.get("head_object"):
        head_obj = context.resolve(p["head_object"])
        _mesh(context, head_obj, readonly=True)
    scalp_obj, scalp_live = None, None
    if p.get("scalp_object"):
        scalp_obj = context.resolve(p["scalp_object"])
        _mesh(context, scalp_obj, readonly=True)
        scalp_live = current_name(context.extras, p["scalp_object"], scalp_obj)
    colliders = []
    for ref in p.get("collision_objects") or ():
        c_obj = context.resolve(ref)
        _mesh(context, c_obj, readonly=True)
        colliders.append(c_obj)

    resolved_traces = []
    for idx, tr in enumerate(p.get("traces") or ()):
        entry = dict(tr)
        if entry.get("camera"):
            cam_obj = context.resolve(entry["camera"])
            if cam_obj.type != "CAMERA":
                raise RefusalError(f"hair_multiview_trace traces[{idx}].camera {cam_obj.name!r} is not a CAMERA", code="VALIDATION")
            entry["camera_obj"] = cam_obj
            entry["camera"] = cam_obj.name
        if entry.get("mask_png"):
            require_read_path(entry["mask_png"])
        resolved_traces.append(entry)

    wall_obj, mirror_obj, rec = mvtrace.trace_lock_multiview(
        context.scene, resolved_traces,
        name=p["name"], head_object=head_obj, scalp_object=scalp_obj, scalp_name=scalp_live,
        collision_objects=colliders, correspondence=p["correspondence"], samples_v=p["samples_v"],
        cross_sections=p["cross_sections"], profile=p["profile"], extrude_thickness=p["extrude_thickness"],
        widths_mm=(p["widths_mm"] or None), default_width_mm=p["default_width_mm"],
        twists_deg=(p["twists_deg"] or None), arch_ratio=p["arch_ratio"], tip_collapse=p["tip_collapse"],
        tip_bias=p["tip_bias"], curvature_adapt=p["curvature_adapt"], smooth_passes=p["smooth_passes"],
        max_turn_deg=p["max_turn_deg"], clearance_mm=p["clearance_mm"], ortho_scale=p.get("ortho_scale"),
        mirror_x=p["mirror_x"], layer_name=p.get("layer_name") or "",
        depsgraph=depsgraph, track_id=context.track_id, ref_scene=ref_sc,
    )
    committed, alias = _register_created(context, wall_obj, p["name"], p.get("alias"), "hair_multiview_trace")
    mirror_committed = None
    if mirror_obj is not None:
        mirror_committed, _ma = _register_created(context, mirror_obj, p["name"][:54] + "_Mirror", None, "hair_multiview_trace")
    _update_stage(context)
    rec["object"] = committed
    rec["mirror_object"] = mirror_committed
    return _readback(wall_obj, operation, created=True, alias=alias, name=committed, uv_map="UVMap", **rec)


def apply_hair_turnaround_compare(context, operation):
    """Staged read-only kernel for ``hair_turnaround_compare`` (zero disk writes during PREVIEW)."""
    p = operation["parameters"]
    _update_stage(context)
    depsgraph = context.view_layer.depsgraph
    ref_sc = _ref_scene(context)

    from .studios.hair_salon import guide_cage_scene as gcsn
    live_sc = _live_scene(context)
    targets, used_live_targets = [], False
    for ref in p.get("target_objects") or ():
        o = context.resolve(ref)
        if o.type == "EMPTY" and (o.get("angelo_hair_guide_cage_v1") or o.get("angelo_hair_salon_v1")):
            is_cage = bool(o.get("angelo_hair_guide_cage_v1"))
            _kids = gcsn.owned_children_in_scene(o, context.scene) if is_cage else [c for c in o.children if gcsn.is_in_scene(c, context.scene)]
            owned_meshes = [c for c in _kids if c.type == "MESH" and c.get(WALL_TAG) and not c.hide_viewport]
            if not owned_meshes and live_sc is not None:
                orig_o = (getattr(context, "originals", None) or {}).get(ref) or live_sc.objects.get(gcsn.logical_root_name(o.name))
                if orig_o is not None:
                    _lkids = gcsn.owned_children_in_scene(orig_o, live_sc) if is_cage else [c for c in orig_o.children if gcsn.is_in_scene(c, live_sc)]
                    owned_meshes = [c for c in _lkids if c.type == "MESH" and c.get(WALL_TAG) and not c.hide_viewport]
                    used_live_targets = used_live_targets or bool(owned_meshes)
            if not owned_meshes:
                raise RefusalError(f"Hair root '{o.name}' has no visible lock meshes to compare (emit_mode may be GUIDES_ONLY)", code="VALIDATION")
            targets.extend(owned_meshes)
        else:
            _mesh(context, o, readonly=True)
            targets.append(o)
    ctx_objs = []
    for ref in p.get("context_objects") or ():
        o = context.resolve(ref)
        _mesh(context, o, readonly=True)
        ctx_objs.append(o)

    if p.get("sheet_image"):
        require_read_path(p["sheet_image"])
    for item in p.get("reference_images") or ():
        require_read_path(item["image_path"])
    out_dir = str(p.get("output_dir") or "").strip() or None
    if out_dir is not None:
        require_write_path(out_dir, forbid_symlinks=True)

    eval_targets = targets
    fallback_dg = live_sc.view_layers[0].depsgraph if (used_live_targets and live_sc is not None) else None
    if not eval_targets and live_sc is not None:
        fallback_dg = live_sc.view_layers[0].depsgraph
        staged_orig_uids = {
            int(orig.session_uid) for orig in (getattr(context, "originals", None) or {}).values() if orig is not None
        }
        staged_meshes = [o for o in context.scene.objects if o.type == "MESH" and not o.get(PANEL_TAG) and not o.hide_viewport]
        live_meshes = [
            o for o in live_sc.objects
            if o.type == "MESH" and not o.get(PANEL_TAG) and not o.hide_viewport and int(o.session_uid) not in staged_orig_uids
        ]
        combined = staged_meshes + live_meshes
        walls = [o for o in combined if o.get(WALL_TAG)]
        eval_targets = walls if walls else combined

    rec = tview.compare_turnaround_angles(
        context.scene, eval_targets or None, context_objects=ctx_objs or None,
        angles=(p.get("angles") or None), reference_images=(p.get("reference_images") or None),
        sheet_image=(p.get("sheet_image") or None), sheet_angles=(p.get("sheet_angles") or None),
        sheet_crops=(p.get("sheet_crops") or None), render_mode=p["render_mode"], layout=p["layout"],
        resolution=p["resolution"], cycles_samples=p["cycles_samples"], padding_ratio=p["padding_ratio"],
        output_dir=out_dir, prefix=p["prefix"], write_files=False, depsgraph=depsgraph,
        ref_scene=ref_sc, fallback_depsgraph=fallback_dg,
    )
    if out_dir is not None:
        pending = context.extras.setdefault("v400_hair_turnaround_renders", [])
        pending.append({
            "target_refs": list(p.get("target_objects") or ()),
            "context_refs": list(p.get("context_objects") or ()),
            "params": dict(p),
        })
        rec["deferred_export_dir"] = out_dir
        rec["deferred_export_timing"] = "POST_COMMIT_FINAL_STATE"
    return {"kind": "hair_turnaround_compare", "ok": True, **rec}


def _resolve_required_live_objs(stage, live_scene, resolve_live, refs, label):
    from .studios.hair_salon import guide_cage_scene as gcsn
    out = []
    for r in refs:
        obj = resolve_live(stage, live_scene, r)
        if obj is None:
            raise RefusalError(f"Turnaround compare {label} {r!r} could not be resolved in live scene at commit", code="STALE_DEPENDENCY")
        if label == "target" and obj.type == "EMPTY" and (obj.get("angelo_hair_guide_cage_v1") or obj.get("angelo_hair_salon_v1")):
            is_cage = bool(obj.get("angelo_hair_guide_cage_v1"))
            _kids = gcsn.owned_children_in_scene(obj, live_scene) if is_cage else [c for c in obj.children if gcsn.is_in_scene(c, live_scene)]
            owned = [c for c in _kids if c.type == "MESH" and c.get(WALL_TAG) and not c.hide_viewport]
            if not owned:
                raise RefusalError(f"Hair root '{obj.name}' has no visible lock meshes to compare at commit", code="VALIDATION")
            out.extend(owned)
        else:
            out.append(obj)
    return out


def publish_turnaround_compares(stage, live_scene, view_layer, resolve_live, disk_journal):
    """Post-verify disk publisher for staged ``hair_turnaround_compare`` PNG outputs (with pre-write rollback)."""
    ex = getattr(stage, "extras", None) or {}
    items = ex.get("v400_hair_turnaround_renders") or ()
    dg = view_layer.depsgraph if view_layer is not None else live_scene.view_layers[0].depsgraph
    for item in items:
        p = item["params"]
        targets = _resolve_required_live_objs(stage, live_scene, resolve_live, item.get("target_refs") or (), "target")
        ctx_objs = _resolve_required_live_objs(stage, live_scene, resolve_live, item.get("context_refs") or (), "context")
        rec = tview.compare_turnaround_angles(
            live_scene, targets or None, context_objects=ctx_objs or None,
            angles=(p.get("angles") or None), reference_images=(p.get("reference_images") or None),
            sheet_image=(p.get("sheet_image") or None), sheet_angles=(p.get("sheet_angles") or None),
            sheet_crops=(p.get("sheet_crops") or None), render_mode=p["render_mode"], layout=p["layout"],
            resolution=p["resolution"], cycles_samples=p["cycles_samples"], padding_ratio=p["padding_ratio"],
            output_dir=p.get("output_dir"), prefix=p["prefix"], write_files=True,
            depsgraph=dg, ref_scene=live_scene, disk_journal=disk_journal,
        )
        live_receipts = ex.setdefault("v300_live_receipts", {})
        if isinstance(live_receipts, dict):
            live_receipts.setdefault("v400_hair_turnaround_renders", []).append(rec)


def _is_head_mesh(obj):
    return obj is not None and obj.type == "MESH" and (
        hops.is_character_mesh(obj) or any(tok in obj.name.lower() for tok in ("head", "skull", "scalp"))
    )


class ANGELO_OT_hair_tag_trace_view(bpy.types.Operator):
    bl_idname = "angelo.hair_tag_trace_view"
    bl_label = "Tag Hair Trace Curve View"
    bl_description = "Assign or cycle the turnaround view tag (angelo_trace_view) on selected guide curves"
    bl_options = {"REGISTER", "UNDO"}

    view: bpy.props.EnumProperty(
        name="Turnaround View",
        items=(
            ("CYCLE", "Cycle Next", ""), ("FRONT", "Front", ""), ("FRONT_LEFT", "Front Left", ""),
            ("LEFT", "Left", ""), ("BACK_LEFT", "Back Left", ""), ("BACK", "Back", ""),
            ("BACK_RIGHT", "Back Right", ""), ("RIGHT", "Right", ""), ("FRONT_RIGHT", "Front Right", ""),
            ("TOP", "Top", ""), ("AUTO", "Clear (Auto)", ""),
        ),
        default="CYCLE",
    )

    @classmethod
    def poll(cls, context):
        return context.scene is not None and context.mode == "OBJECT"

    def execute(self, context):
        curves = hops._ordered_selected(context, "CURVE")
        if not curves:
            self.report({"ERROR"}, rpt_(ERR_NEED_CURVE_TAG))
            return {"CANCELLED"}
        if self.view == "AUTO":
            for c in curves:
                if "angelo_trace_view" in c:
                    del c["angelo_trace_view"]
            rec = {"action": "hair_tag_trace_view", "view": "AUTO", "curves": [c.name for c in curves]}
            _set_trace_receipt(rec)
            self.report({"INFO"}, rpt_("Cleared turnaround view tag on {n} curves", n=len(curves)))
            return {"FINISHED"}
        if self.view == "CYCLE":
            if len(curves) > 1:
                pool = tview.TURNAROUND_CYCLE_ORDER
                if len(curves) > len(pool):
                    self.report({"ERROR"}, rpt_("Select at most {n} curves to auto-tag distinct turnaround views", n=len(pool)))
                    return {"CANCELLED"}
                used, pending, tags = set(), [], {}
                for c in curves:
                    raw = str(c.get("angelo_trace_view", "") or "").strip()
                    if raw:
                        try:
                            cid, _y, _l, _t = mvmath.normalize_angle_id(raw)
                        except ValueError:
                            cid = None
                        if cid is not None and cid not in used:
                            used.add(cid)
                            tags[c.name] = cid
                            c["angelo_trace_view"] = cid
                            continue
                    pending.append(c)
                for c in pending:
                    pts_w = core.sample_curve_world(c, samples_v=12)
                    inferred = _infer_curve_view(pts_w)
                    opp = _OPPOSITE_VIEW.get(inferred)
                    if inferred not in used:
                        cid = inferred
                    elif opp is not None and opp not in used:
                        cid = opp
                    else:
                        self.report(
                            {"ERROR"},
                            rpt_("Curve {name} lies in the same plane as existing {view} curves; select it alone to assign an explicit view", name=c.name, view=inferred),
                        )
                        return {"CANCELLED"}
                    used.add(cid)
                    tags[c.name] = cid
                    c["angelo_trace_view"] = cid
                assigned = [tags[c.name] for c in curves]
                rec = {"action": "hair_tag_trace_view", "view": ", ".join(assigned), "object": f"{len(curves)} curves", "curves": [c.name for c in curves]}
                _set_trace_receipt(rec)
                self.report({"INFO"}, rpt_("Tagged {n} curves with distinct views ({views})", n=len(curves), views=", ".join(assigned)))
                return {"FINISHED"}
            cur = str(curves[0].get("angelo_trace_view", "") or "").strip().upper()
            nxt = _TAG_CYCLE_VIEWS[(_TAG_CYCLE_VIEWS.index(cur) + 1) % len(_TAG_CYCLE_VIEWS)] if cur in _TAG_CYCLE_VIEWS else _TAG_CYCLE_VIEWS[0]
        else:
            nxt = self.view
        for c in curves:
            c["angelo_trace_view"] = nxt
        rec = {"action": "hair_tag_trace_view", "view": nxt, "object": curves[0].name, "curves": [c.name for c in curves]}
        _set_trace_receipt(rec)
        self.report({"INFO"}, rpt_("Tagged {name} as {view}", name=curves[0].name, view=nxt))
        return {"FINISHED"}


class ANGELO_OT_hair_trace_multiview_lock(bpy.types.Operator):
    bl_idname = "angelo.hair_trace_multiview_lock"
    bl_label = "Multi-View Trace Hair Ribbon"
    bl_description = "Triangulate one clean root-to-tip hair ribbon from 2+ reference drawings or selected traced curves"
    bl_options = {"REGISTER", "UNDO"}

    traces_json: bpy.props.StringProperty(name="Traces JSON", default="")
    head_name: bpy.props.StringProperty(name="Head Object", default="")
    ribbon_name: bpy.props.StringProperty(name="Ribbon Name", default="StylizedHairRibbon")
    profile: bpy.props.EnumProperty(
        name="Profile",
        items=(("FLAT_RIBBON", "Ribbon", ""), ("DIAMOND", "Diamond", ""), ("CRESCENT", "Crescent", ""), ("OVAL", "Oval", "")),
        default="FLAT_RIBBON",
    )
    extrude_thickness: bpy.props.FloatProperty(name="Thickness", default=0.0, min=0.0, max=0.2, unit="LENGTH")
    default_width_mm: bpy.props.FloatProperty(name="Width (mm)", default=22.0, min=2.0, max=120.0)
    samples_v: bpy.props.IntProperty(name="Length Rings", default=18, min=4, max=64)
    mirror_x: bpy.props.BoolProperty(name="Mirror X", default=False)

    @classmethod
    def poll(cls, context):
        return context.scene is not None and context.mode == "OBJECT"

    def execute(self, context):
        scene = context.scene
        head = scene.objects.get(self.head_name) if self.head_name.strip() else next(
            (o for o in hops._ordered_selected(context, "MESH") if _is_head_mesh(o)), None
        )
        col = hops._home_collection(context, head)
        nm = hops._unique_name(bpy.data.objects, self.ribbon_name.strip() or "StylizedHairRibbon")
        wall = mirror = None
        try:
            if self.traces_json.strip():
                parsed = json.loads(self.traces_json)
                if not isinstance(parsed, list) or not all(isinstance(x, dict) for x in parsed):
                    raise RefusalError("traces_json must be a JSON array of trace objects", code="VALIDATION")
                wall, mirror, rec = mvtrace.trace_lock_multiview(
                    scene, parsed, name=nm, head_object=head, scalp_object=head,
                    profile=self.profile, extrude_thickness=self.extrude_thickness,
                    default_width_mm=self.default_width_mm, samples_v=self.samples_v, mirror_x=self.mirror_x,
                )
            else:
                wall, mirror, rec = trace_curves_multiview(
                    scene, hops._ordered_selected(context, "CURVE"), name=nm, head_object=head, scalp_object=head,
                    profile=self.profile, extrude_thickness=self.extrude_thickness,
                    default_width_mm=self.default_width_mm, samples_v=self.samples_v, mirror_x=self.mirror_x,
                )
            col.objects.link(wall)
            if mirror is not None:
                col.objects.link(mirror)
            hops._select_exclusive(context, wall)
        except (RefusalError, ValueError, TypeError, RuntimeError, json.JSONDecodeError) as err:
            for orphan in (wall, mirror):
                if orphan is not None:
                    odata = orphan.data
                    bpy.data.objects.remove(orphan, do_unlink=True)
                    if odata is not None and odata.users == 0:
                        bpy.data.meshes.remove(odata)
            self.report({"ERROR"}, str(err))
            return {"CANCELLED"}
        _set_trace_receipt(rec)
        hops._set_result(rec)
        self.report({"INFO"}, rpt_("Traced {name} across {n} views (gap {gap} mm)", name=wall.name, n=rec["view_count"], gap=rec["mean_ray_gap_mm"]))
        return {"FINISHED"}


CLASSES = (ANGELO_OT_hair_tag_trace_view, ANGELO_OT_hair_trace_multiview_lock)
