# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Direct Blender operators & Stylized Hair card bridge for Coupled 6-Group Hair Guide Cage & Salon."""

import contextlib, json
from pathlib import Path
from types import SimpleNamespace

import bpy

from ...anime_char_common import LANDMARK_PROP
from ...hair_sculpt_spec import PANEL_TAG, WALL_TAG
from ...refusal_codes import RefusalError
from ...ui_text import iface_, n_, plural_, rpt_
from . import guide_cage_ops as gcops
from . import guide_cage_spec as gcs
from . import ops as salon_ops
from . import spec as salon_spec

CARD_ACTIONS = frozenset({
    "guide_cage_build", "guide_cage_apply", "guide_cage_diag_toggle", "guide_cage_reset",
    "guide_cage_part", "guide_cage_mode", "guide_cage_4view",
    "guide_cage_vis_toggle", "guide_cage_vis_all",
    "salon_compile", "salon_patch", "salon_apply_dye",
})

_PART_CYCLE_MM = (-20.0, 0.0, 20.0)
_MODE_ITEMS = (("BOTH", n_("Guides + Mesh"), ""), ("GUIDES_ONLY", n_("Guides Only"), ""), ("MESH", n_("Mesh Only"), ""))
_ADJUST_MODE_ITEMS = (("KEEP", n_("Keep Current"), ""),) + _MODE_ITEMS
_GROUP_ITEMS = (
    ("ALL", n_("All Groups"), ""), ("BANGS", n_("Bangs (Front)"), ""), ("SIDEBURNS", n_("Sideburns / Face Frame"), ""),
    ("SIDE_L1", n_("Side Inner (Layer 1)"), ""), ("SIDE_L2", n_("Side Outer (Layer 2)"), ""),
    ("BACK_L1", n_("Back Inner (Layer 1)"), ""), ("BACK_L2", n_("Back Outer (Layer 2)"), ""),
)
_VIS_MODE_ITEMS = (("TOGGLE", n_("Toggle"), ""), ("SHOW", n_("Show"), ""), ("HIDE", n_("Hide"), ""))
_PRESET_ITEMS = (
    ("ANIME_BOB", n_("Anime Bob (Baseline)"), ""), ("SIDE_SWEPT_BOB", n_("Side-Swept Bob"), ""),
    ("HIME_CUT", n_("Hime Cut"), ""), ("LONG_STRAIGHT", n_("Long Straight"), ""),
    ("SHORT_LAYERED", n_("Short Layered"), ""), ("WOLF_SHAG", n_("Wolf / Layered Shag"), ""),
)


def _cage_head_name(o):
    try:
        return str(json.loads(o[gcs.HAIR_GUIDE_CAGE_PROP]).get("head_object") or "")
    except Exception:
        return ""


def _salon_head_name(o):
    if gcs.HAIR_GUIDE_CAGE_PROP in o:
        return _cage_head_name(o)
    if "angelo_hair_spec_json" in o:
        try:
            return str(json.loads(o["angelo_hair_spec_json"]).get("head_object") or "")
        except Exception:
            pass
    return ""


def _matches_head(bound_head, obj_name, target_head, suffix):
    return (bound_head == target_head) if bound_head else (obj_name == f"{target_head}{suffix}")


def _bound_cage(scene, head, *, strict=True):
    primary = scene.objects.get(f"{head}_HairGuideCage")
    if primary is not None and gcs.HAIR_GUIDE_CAGE_PROP in primary and _cage_head_name(primary) in ("", head):
        return primary
    matches = [o for o in scene.objects if gcs.HAIR_GUIDE_CAGE_PROP in o
               and _matches_head(_cage_head_name(o), o.name, head, "_HairGuideCage")]
    if len(matches) > 1:
        if not strict:
            return None
        raise RefusalError(rpt_(n_("Several cages use this head. Select the cage to edit.")), code="VALIDATION")
    return matches[0] if matches else None


def _resolve_active_cage_root(context, target_root="", *, strict=False):
    """Resolve explicit target or active Guide Cage root (never hijacking another character's cage)."""
    scene = getattr(context, "scene", None)
    if scene is None:
        return None
    if target_root:
        cand = scene.objects.get(target_root)
        return cand if (cand is not None and gcs.HAIR_GUIDE_CAGE_PROP in cand) else None
    act = getattr(context, "active_object", None)
    if act is not None:
        if gcs.HAIR_GUIDE_CAGE_PROP in act:
            return act
        if act.parent is not None and gcs.HAIR_GUIDE_CAGE_PROP in act.parent:
            return act.parent
        if salon_spec.HAIR_SALON_PROP in act or (act.parent is not None and salon_spec.HAIR_SALON_PROP in act.parent):
            return None
        if _is_head_candidate(act):
            return _bound_cage(scene, act.name, strict=strict)
    for o in (getattr(context, "selected_objects", None) or ()):
        if gcs.HAIR_GUIDE_CAGE_PROP in o:
            return o
        if o.parent is not None and gcs.HAIR_GUIDE_CAGE_PROP in o.parent:
            return o.parent
    return next((o for o in scene.objects if gcs.HAIR_GUIDE_CAGE_PROP in o), None)


def _is_head_candidate(o):
    return (
        o is not None and o.type == "MESH" and o.data is not None and len(o.data.vertices) >= 8
        and not o.get(PANEL_TAG) and not o.get(WALL_TAG) and not o.get(gcs.HAIR_GUIDE_ROLE_PROP)
    )


def _detect_head_mesh(scene, active_obj=None):
    """Rank head mesh candidates: bound head of active hair root/lock -> explicit active head -> landmarks -> score."""
    if active_obj is not None and scene is not None:
        h_root = active_obj if (gcs.HAIR_GUIDE_CAGE_PROP in active_obj or salon_spec.HAIR_SALON_PROP in active_obj) else (
            active_obj.parent if (active_obj.parent is not None and (gcs.HAIR_GUIDE_CAGE_PROP in active_obj.parent or salon_spec.HAIR_SALON_PROP in active_obj.parent)) else None
        )
        if h_root is not None:
            bh = _salon_head_name(h_root)
            bh_obj = scene.objects.get(bh) if bh else None
            return bh_obj if _is_head_candidate(bh_obj) else None
    if _is_head_candidate(active_obj) and (
        LANDMARK_PROP in active_obj
        or not any(t in active_obj.name.lower() for t in ("floor", "plane", "ground", "wall", "cube"))
    ):
        return active_obj
    if scene is None:
        return active_obj if _is_head_candidate(active_obj) else None
    cands = [o for o in scene.objects if _is_head_candidate(o)]
    if not cands:
        return active_obj if _is_head_candidate(active_obj) else None

    def _score(o):
        nm = o.name.lower()
        return (
            (120 if LANDMARK_PROP in o else 0) + (50 if any(t in nm for t in ("head", "body", "char", "anime", "avatar", "face")) else 0)
            + (0 if any(t in nm for t in ("floor", "plane", "ground", "wall", "cube")) else 25) + (10 if o == active_obj else 0),
            len(o.data.vertices),
        )

    cands.sort(key=_score, reverse=True)
    return cands[0]


def _unique_root_name(scene, base_nm, head_name, head_fn):
    if head_name and head_fn is _cage_head_name:
        bound = _bound_cage(scene, head_name)
        if bound is not None:
            return bound.name
    elif head_name:
        for o in scene.objects:
            if (o.name == base_nm or o.name.startswith(f"{base_nm}_")) and head_fn(o) == head_name:
                return o.name
    candidate, idx = base_nm, 2
    while (cur := scene.objects.get(candidate)) is not None:
        if head_fn is _cage_head_name and gcs.HAIR_GUIDE_CAGE_PROP in cur and not _cage_head_name(cur):
            break
        candidate, idx = f"{base_nm}_{idx}", idx + 1
    return candidate


def _invoke_salon_card_action(action):
    scene, act = bpy.context.scene, getattr(bpy.context, "active_object", None)
    head = _detect_head_mesh(scene, act)
    cage_root = _resolve_active_cage_root(bpy.context, strict=True)
    if cage_root is not None:
        salon_root = cage_root
    elif act is not None and salon_spec.HAIR_SALON_PROP in act:
        salon_root = act
    elif act is not None and act.parent is not None and salon_spec.HAIR_SALON_PROP in act.parent:
        salon_root = act.parent
    elif _is_head_candidate(act):
        salon_root = next((o for o in scene.objects if salon_spec.HAIR_SALON_PROP in o and _matches_head(_salon_head_name(o), o.name, act.name, "_HairSalon")), None)
    else:
        salon_root = next((o for o in scene.objects if salon_spec.HAIR_SALON_PROP in o), None)
    eff_head = (_cage_head_name(cage_root) if cage_root is not None else "") or (_salon_head_name(salon_root) if salon_root is not None else "") or (head.name if head is not None else "")
    base_rn = f"{act.name}_HairSalon" if _is_head_candidate(act) else "Angelo_HairSalon"
    new_root_nm = salon_root.name if salon_root is not None else _unique_root_name(scene, base_rn, eff_head, _salon_head_name)
    live_ctx = SimpleNamespace(scene=scene, view_layer=bpy.context.view_layer)
    if action != "salon_compile" and salon_root is None:
        created = salon_ops.apply_hair_salon_ops(live_ctx, {"operation": "COMPILE", "preset": "HALF_UP_BUN",
                                                         "head_object": eff_head, "root_name": new_root_nm})
        salon_root = scene.objects[created["root_object"]]
    if action == "salon_compile":
        if cage_root is not None:
            params = {"operation": "GUIDE_CAGE_PATCH", "target": cage_root.name, "head_object": eff_head, "steps": [{"step_id": "tie_half", "kind": "tie", "zone": "top", "anchor": "crown_top"}, {"step_id": "bun_half", "kind": "bun", "zone": "top", "anchor": "crown_top", "turns": 2.4}]}
        else:
            params = {"operation": "COMPILE", "preset": "HALF_UP_BUN", "head_object": eff_head,
                      "root_name": new_root_nm, "target": salon_root.name if salon_root is not None else ""}
    elif action == "salon_patch":
        recipe = json.loads(salon_root.get(salon_spec.HAIR_SALON_PROP, "{}"))
        step_id = salon_spec.available_step_id(recipe, "braid_accent")
        params = {"operation": "PATCH_STEP", "target": salon_root.name, "head_object": eff_head, "patch_action": "ADD", "step": {"step_id": step_id, "kind": "braid", "zone": "back", "anchor": "half_up", "style": "HANGING", "weave": "OVERHAND", "looseness": 0.35, "fineness": 0.55, "braid_length": 0.72}}
    else:
        params = {"operation": "ZONE_DYE", "target": salon_root.name, "dye_zone": "INNER", "dye_rgb": [0.92, 0.34, 0.58], "bleach_stage": 2}
    salon_ops.apply_hair_salon_ops(live_ctx, {"parameters": params})
    if cage_root is None:
        gcops.record_receipt({})
    bpy.ops.ed.undo_push(message=f"Hair Salon {params['operation']}")   # i18n: undo history entry, named in English
    return {"FINISHED"}


def invoke_card_action(action, options):
    """Dispatch Stylized Hair card actions for Hair Guide Cage & Virtual Salon."""
    if action in ("salon_compile", "salon_patch", "salon_apply_dye"):
        return _invoke_salon_card_action(action)
    preset = str(options.get("guide_cage_preset") or "ANIME_BOB")
    gl = options.get("globals") or {}
    if action == "guide_cage_build":
        bkw = {"preset": preset, "emit_mode": str(options.get("emit_mode") or "BOTH"), "auto_overlap_order": bool(options.get("auto_overlap_order", True)), "show_roots": bool(options.get("show_roots", False)), "overlay_baseline": bool(options.get("overlay_baseline", False)), "use_group_colors": bool(options.get("use_group_colors", False))}
        p_gl = gcs.default_guide_cage_config(preset)["globals"]
        bkw.update({k: float(gl[k]) for k in ("part_x_mm", "front_edge_mm", "root_lift_pct", "side_back_length_mm", "bangs_length_mm", "layer_spacing_mm", "curl_inward_pct", "volume_pct") if k in gl and abs(float(gl[k]) - float(p_gl.get(k, 0.0))) > 1e-4})
        return bpy.ops.angelo.hair_guide_cage_build("EXEC_DEFAULT", True, **bkw)
    root = _resolve_active_cage_root(bpy.context, strict=True)
    if action == "guide_cage_4view":
        if root is None:
            raise RefusalError(rpt_(n_("Build a Hair Guide Cage before rendering a 4-view sheet")), code="VALIDATION")
        return bpy.ops.angelo.hair_guide_cage_4view("INVOKE_DEFAULT", True)
    if root is None:
        res = bpy.ops.angelo.hair_guide_cage_build("EXEC_DEFAULT", True, preset=preset)
        if not (res & {"FINISHED"}):
            return res
        built_nm = str(gcops.last_receipt().get("root_object") or "")
        root = (bpy.context.scene.objects.get(built_nm) if built_nm else None) or _resolve_active_cage_root(bpy.context)
    tr = root.name if root is not None else ""
    ov = bpy.context.temp_override(active_object=root, object=root) if (root is not None and hasattr(bpy.context, "temp_override")) else contextlib.nullcontext()
    with ov:
        if action == "guide_cage_vis_toggle":
            return bpy.ops.angelo.hair_guide_cage_toggle_group("EXEC_DEFAULT", True, group_id=str(options.get("value") or "ALL"), mode="TOGGLE", target_root=tr)
        if action == "guide_cage_vis_all":
            return bpy.ops.angelo.hair_guide_cage_toggle_group("EXEC_DEFAULT", True, group_id="ALL", mode="SHOW", target_root=tr)
        if action == "guide_cage_reset":
            return bpy.ops.angelo.hair_guide_cage_adjust("EXEC_DEFAULT", True, reset_to_baseline=True, target_root=tr)
        if action == "guide_cage_part":
            saved = json.loads(root[gcs.HAIR_GUIDE_CAGE_PROP]) if (root and gcs.HAIR_GUIDE_CAGE_PROP in root) else {}
            cur_x = float(((saved.get("config") or {}).get("globals") or {}).get("part_x_mm", -14.0))
            nxt = next((v for v in _PART_CYCLE_MM if v > cur_x + 2.0), _PART_CYCLE_MM[0])
            return bpy.ops.angelo.hair_guide_cage_adjust("EXEC_DEFAULT", True, apply_globals=True, part_x_mm=nxt, target_root=tr)
        if action == "guide_cage_mode":
            mode_val = str(options.get("value") or options.get("emit_mode") or "BOTH").upper()
            return bpy.ops.angelo.hair_guide_cage_adjust("EXEC_DEFAULT", True, apply_globals=False, emit_mode=mode_val, target_root=tr)
        if action == "guide_cage_diag_toggle":
            key = options.get("value")
            if key not in ("auto_overlap_order", "show_roots", "overlay_baseline", "use_group_colors"):
                raise RefusalError(rpt_(n_("Choose a Guide Cage diagnostic to toggle")), code="VALIDATION")
            saved = json.loads(root[gcs.HAIR_GUIDE_CAGE_PROP])
            settings = saved if key == "use_group_colors" else saved.get("config", {})
            change = {key: not settings.get(key, key == "auto_overlap_order")}
            return bpy.ops.angelo.hair_guide_cage_adjust("EXEC_DEFAULT", True, apply_globals=False, target_root=tr, **change)
        kw = {"apply_globals": True, "emit_mode": str(options["emit_mode"]).upper() if options.get("emit_mode") else "KEEP", "target_root": tr}
        kw.update({bk: bool(options[bk]) for bk in ("auto_overlap_order", "show_roots", "overlay_baseline", "use_group_colors") if bk in options})
        kw.update({k: float(gl[k]) for k in ("part_x_mm", "front_edge_mm", "root_lift_pct", "side_back_length_mm", "bangs_length_mm", "layer_spacing_mm", "curl_inward_pct", "volume_pct") if k in gl})
        return bpy.ops.angelo.hair_guide_cage_adjust("EXEC_DEFAULT", True, **kw)


def feedback_card_action(action, result_flags=None):
    if action in ("salon_compile", "salon_patch"):
        count = (gcops.last_receipt().get("telemetry") or {}).get("overlap_violations_after")
        if count:
            return iface_(n_("Styled hair with {count} overlap violations. Check the 4-view sheet."), count=count)
        return iface_(n_("Compiled Hair Salon updo recipe") if action == "salon_compile" else n_("Added loosened braid step to Hair Salon stack"))
    if action == "salon_apply_dye":
        return iface_(n_("Applied semantic Zone Dye & Bleach lift"))
    if action == "guide_cage_4view" and result_flags and "RUNNING_MODAL" in result_flags:
        return iface_(n_("Choose a PNG path for the 4-view sheet…"))
    r = gcops.last_receipt(); t = r.get("telemetry") or {}; vis, viol = int(t.get("visible_guides", 0)), int(t.get("overlap_violations_after", 0))
    if action == "guide_cage_build":
        return plural_(viol, "Built {count} coupled hair guides ({viol} overlap violation)", "Built {count} coupled hair guides ({viol} overlap violations)", count=vis, viol=viol)
    if action in ("guide_cage_apply", "guide_cage_diag_toggle", "guide_cage_reset"):
        return plural_(viol, "Updated {count} guides ({viol} overlap violation)", "Updated {count} guides ({viol} overlap violations)", count=vis, viol=viol)
    if action == "guide_cage_part":
        return iface_(n_("Shifted crown parting across all 6 hair groups"))
    if action == "guide_cage_mode":
        return iface_(n_("Guide Cage display: {mode}"), mode=str(r.get("emit_mode", "BOTH")).replace("_", " ").title())
    if action in ("guide_cage_vis_toggle", "guide_cage_vis_all"):
        return iface_(n_("Visible guide count: {count}"), count=vis)
    out_p = str(r.get("output_path") or "")
    return iface_(n_("Saved 4-view sheet: {name}"), name=Path(out_p).name if out_p else "sheet.png")


def _sync_build_preset_globals(self, _ctx):
    gl = gcs.default_guide_cage_config(self.preset)["globals"]
    for k in ("part_x_mm", "front_edge_mm", "root_lift_pct", "side_back_length_mm", "bangs_length_mm", "sideburn_length_mm", "layer_spacing_mm", "curl_inward_pct", "volume_pct"):
        setattr(self, k, float(gl[k]))


class ANGELO_OT_hair_guide_cage_build(bpy.types.Operator):
    bl_idname = "angelo.hair_guide_cage_build"
    bl_label = "Build Coupled 6-Group Hair Guide Cage"
    bl_description = "Generate a coupled 6-group anatomical hair guide cage with auto overlap-order correction"
    bl_options = {"REGISTER", "UNDO"}

    preset: bpy.props.EnumProperty(name="Preset", items=_PRESET_ITEMS, default="ANIME_BOB", options={"SKIP_SAVE"})
    last_preset: bpy.props.StringProperty(default="", options={"HIDDEN", "SKIP_SAVE"})
    use_custom_globals: bpy.props.BoolProperty(name="Override Preset Sliders", default=False, options={"SKIP_SAVE"})
    part_x_mm: bpy.props.FloatProperty(name="Crown Part (mm)", default=0.0, min=-45.0, max=45.0, options={"SKIP_SAVE"})
    front_edge_mm: bpy.props.FloatProperty(name="Front Edge (mm)", default=0.0, min=-22.0, max=22.0, options={"SKIP_SAVE"})
    root_lift_pct: bpy.props.FloatProperty(name="Root Lift (%)", default=100.0, min=45.0, max=180.0, options={"SKIP_SAVE"})
    side_back_length_mm: bpy.props.FloatProperty(name="Side/Back Length (mm)", default=0.0, min=-110.0, max=260.0, options={"SKIP_SAVE"})
    bangs_length_mm: bpy.props.FloatProperty(name="Bangs Length (mm)", default=0.0, min=-45.0, max=55.0, options={"SKIP_SAVE"})
    sideburn_length_mm: bpy.props.FloatProperty(name="Sideburn Length (mm)", default=0.0, min=-45.0, max=110.0, options={"SKIP_SAVE"})
    layer_spacing_mm: bpy.props.FloatProperty(name="Layer Spacing (mm)", default=0.0, min=-4.0, max=24.0, options={"SKIP_SAVE"})
    curl_inward_pct: bpy.props.FloatProperty(name="Inward Curl (%)", default=35.0, min=-100.0, max=150.0, options={"SKIP_SAVE"})
    volume_pct: bpy.props.FloatProperty(name="Volume (%)", default=100.0, min=65.0, max=160.0, options={"SKIP_SAVE"})
    auto_overlap_order: bpy.props.BoolProperty(name="Auto-Correct Overlap Order", default=True, options={"SKIP_SAVE"})
    emit_mode: bpy.props.EnumProperty(name="Emit Mode", items=_MODE_ITEMS, default="BOTH", options={"SKIP_SAVE"})
    show_roots: bpy.props.BoolProperty(name="Show Root Origins", default=False, options={"SKIP_SAVE"})
    overlay_baseline: bpy.props.BoolProperty(name="Overlay Baseline Bob", default=False, options={"SKIP_SAVE"})
    use_group_colors: bpy.props.BoolProperty(name="Color Locks by Group", default=False, options={"SKIP_SAVE"})

    def invoke(self, context, _event):
        _sync_build_preset_globals(self, context)
        self.last_preset = self.preset
        return self.execute(context)

    def execute(self, context):
        if self.last_preset and self.last_preset != self.preset:
            _sync_build_preset_globals(self, context)
        self.last_preset = self.preset
        act = getattr(context, "active_object", None)
        head = _detect_head_mesh(context.scene, act)
        _gks = ("part_x_mm", "front_edge_mm", "root_lift_pct", "side_back_length_mm", "bangs_length_mm", "sideburn_length_mm", "layer_spacing_mm", "curl_inward_pct", "volume_pct")
        cage_ov = {k: float(getattr(self, k)) for k in _gks if self.use_custom_globals or self.properties.is_property_set(k)}
        try:
            h_nm = head.name if head is not None else ""
            act_cage = act if (act is not None and gcs.HAIR_GUIDE_CAGE_PROP in act) else (act.parent if (act is not None and act.parent is not None and gcs.HAIR_GUIDE_CAGE_PROP in act.parent) else None)
            act_sal_root = (act if salon_spec.HAIR_SALON_PROP in act else (act.parent if act.parent is not None and salon_spec.HAIR_SALON_PROP in act.parent else None)) if (act is not None and act_cage is None) else None
            sal_head = _salon_head_name(act_sal_root) if act_sal_root is not None else ""
            if act_sal_root is not None and (head is None or not sal_head or h_nm != sal_head):
                h_nm, rn = "", _unique_root_name(context.scene, f"{act_sal_root.name}_HairGuideCage", act_sal_root.name, _cage_head_name)
            elif act_cage is not None:
                rn = act_cage.name
            else:
                rn = _unique_root_name(context.scene, f"{h_nm}_HairGuideCage", h_nm, _cage_head_name) if h_nm else _unique_root_name(context.scene, "Angelo_HairGuideCage", "", _cage_head_name)
            res = gcops.apply_guide_cage_op(context, {"operation": "GUIDE_CAGE_BUILD", "head_object": h_nm, **({"root_name": rn} if rn else {}), "guide_cage_preset": self.preset, "emit_mode": self.emit_mode, "auto_overlap_order": self.auto_overlap_order, "show_roots": self.show_roots, "overlay_baseline": self.overlay_baseline, "use_group_colors": self.use_group_colors, "guide_cage": cage_ov})
        except RefusalError as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        built_root = context.scene.objects.get(str(res.get("root_object") or "")) if getattr(context, "scene", None) is not None else None
        if built_root is not None and getattr(context, "view_layer", None) is not None:
            context.view_layer.objects.active = built_root
        t = res.get("telemetry") or {}
        self.report({"INFO"}, rpt_(n_("Built {count} hair guides ({viol} overlap violations)"), count=int(t.get("visible_guides", 0)), viol=int(t.get("overlap_violations_after", 0))))
        return {"FINISHED"}


class ANGELO_OT_hair_guide_cage_adjust(bpy.types.Operator):
    bl_idname = "angelo.hair_guide_cage_adjust"
    bl_label = "Adjust Hair Guide Cage"
    bl_description = "Non-destructively adjust coupled guide-cage parameters, overlap correction, or display overlays"
    bl_options = {"REGISTER", "UNDO"}

    apply_globals: bpy.props.BoolProperty(name="Apply Slider Changes", default=True, options={"SKIP_SAVE"})
    part_x_mm: bpy.props.FloatProperty(name="Crown Part (mm)", default=0.0, min=-45.0, max=45.0, options={"SKIP_SAVE"})
    front_edge_mm: bpy.props.FloatProperty(name="Front Edge (mm)", default=0.0, min=-22.0, max=22.0, options={"SKIP_SAVE"})
    root_lift_pct: bpy.props.FloatProperty(name="Root Lift (%)", default=100.0, min=45.0, max=180.0, options={"SKIP_SAVE"})
    side_back_length_mm: bpy.props.FloatProperty(name="Side/Back Length (mm)", default=0.0, min=-110.0, max=260.0, options={"SKIP_SAVE"})
    bangs_length_mm: bpy.props.FloatProperty(name="Bangs Length (mm)", default=0.0, min=-45.0, max=55.0, options={"SKIP_SAVE"})
    sideburn_length_mm: bpy.props.FloatProperty(name="Sideburn Length (mm)", default=0.0, min=-45.0, max=110.0, options={"SKIP_SAVE"})
    layer_spacing_mm: bpy.props.FloatProperty(name="Layer Spacing (mm)", default=0.0, min=-4.0, max=24.0, options={"SKIP_SAVE"})
    curl_inward_pct: bpy.props.FloatProperty(name="Inward Curl (%)", default=35.0, min=-100.0, max=150.0, options={"SKIP_SAVE"})
    volume_pct: bpy.props.FloatProperty(name="Volume (%)", default=100.0, min=65.0, max=160.0, options={"SKIP_SAVE"})
    emit_mode: bpy.props.EnumProperty(name="Emit Mode", items=_ADJUST_MODE_ITEMS, default="KEEP", options={"SKIP_SAVE"})
    auto_overlap_order: bpy.props.BoolProperty(name="Auto-Correct Overlap Order", default=True, options={"SKIP_SAVE"})
    show_roots: bpy.props.BoolProperty(name="Show Root Origins", default=False, options={"SKIP_SAVE"})
    overlay_baseline: bpy.props.BoolProperty(name="Overlay Baseline Bob", default=False, options={"SKIP_SAVE"})
    use_group_colors: bpy.props.BoolProperty(name="Color Locks by Group", default=False, options={"SKIP_SAVE"})
    reset_to_baseline: bpy.props.BoolProperty(name="Reset to Baseline", default=False, options={"SKIP_SAVE"})
    target_root: bpy.props.StringProperty(default="", options={"HIDDEN", "SKIP_SAVE"})

    def invoke(self, context, _event):
        root = _resolve_active_cage_root(context, self.target_root)
        if root is not None and gcs.HAIR_GUIDE_CAGE_PROP in root:
            try:
                saved = json.loads(root[gcs.HAIR_GUIDE_CAGE_PROP])
                cfg = saved.get("config") or {}
                gl = cfg.get("globals") or {}
                for k in ("part_x_mm", "front_edge_mm", "root_lift_pct", "side_back_length_mm",
                          "bangs_length_mm", "sideburn_length_mm", "layer_spacing_mm", "curl_inward_pct", "volume_pct"):
                    if k in gl:
                        setattr(self, k, float(gl[k]))
                self.auto_overlap_order = bool(cfg.get("auto_overlap_order", True))
                self.show_roots = bool(cfg.get("show_roots", False))
                self.overlay_baseline = bool(cfg.get("overlay_baseline", False))
                self.use_group_colors = bool(saved.get("use_group_colors", False))
                em = str(saved.get("emit_mode") or "BOTH").upper()
                self.emit_mode = em if em in gcs.GUIDE_CAGE_EMIT_MODES else "KEEP"
            except Exception:
                pass
        return self.execute(context)

    def execute(self, context):
        root = _resolve_active_cage_root(context, self.target_root)
        if root is None:
            self.report({"ERROR"}, rpt_(n_("No Hair Guide Cage root found in scene")))
            return {"CANCELLED"}
        patch = {"reset_to_baseline": self.reset_to_baseline}
        if self.apply_globals and not self.reset_to_baseline:
            for k in ("part_x_mm", "front_edge_mm", "root_lift_pct", "side_back_length_mm", "bangs_length_mm", "sideburn_length_mm", "layer_spacing_mm", "curl_inward_pct", "volume_pct"):
                if self.properties.is_property_set(k):
                    patch[k] = float(getattr(self, k))
        params = {"operation": "GUIDE_CAGE_PATCH", "target": root.name, "guide_cage": patch}
        if self.emit_mode != "KEEP":
            params["emit_mode"] = self.emit_mode
        for bk in ("auto_overlap_order", "show_roots", "overlay_baseline", "use_group_colors"):
            if self.properties.is_property_set(bk):
                params[bk] = bool(getattr(self, bk))
        try:
            res = gcops.apply_guide_cage_op(context, params)
        except RefusalError as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        t = res.get("telemetry") or {}
        self.report({"INFO"}, rpt_(n_("Updated {count} guides ({viol} overlap violations)"), count=int(t.get("visible_guides", 0)), viol=int(t.get("overlap_violations_after", 0))))
        return {"FINISHED"}


class ANGELO_OT_hair_guide_cage_toggle_group(bpy.types.Operator):
    bl_idname = "angelo.hair_guide_cage_toggle_group"
    bl_label = "Toggle Hair Guide Cage Group"
    bl_description = "Toggle, show, or hide visibility for any of the 6 anatomical hair guide groups"
    bl_options = {"REGISTER", "UNDO"}

    group_id: bpy.props.EnumProperty(name="Group", items=_GROUP_ITEMS, default="ALL", options={"SKIP_SAVE"})
    mode: bpy.props.EnumProperty(name="Visibility", items=_VIS_MODE_ITEMS, default="TOGGLE", options={"SKIP_SAVE"})
    target_root: bpy.props.StringProperty(default="", options={"HIDDEN", "SKIP_SAVE"})

    def execute(self, context):
        root = _resolve_active_cage_root(context, self.target_root)
        if root is None:
            self.report({"ERROR"}, rpt_(n_("No Hair Guide Cage root found in scene")))
            return {"CANCELLED"}
        try:
            saved = json.loads(root[gcs.HAIR_GUIDE_CAGE_PROP])
            cur_groups = (saved.get("config") or {}).get("groups") or {}
            if self.group_id == "ALL":
                any_off = any(not (cur_groups.get(gid) or {}).get("visible", True) for gid in gcs.GUIDE_CAGE_GROUP_ORDER)
                vis_map = dict.fromkeys(gcs.GUIDE_CAGE_GROUP_ORDER, any_off if self.mode == "TOGGLE" else self.mode == "SHOW")
            else:
                gid = gcs.canonical_group_id(self.group_id)
                cur_v = bool((cur_groups.get(gid) or {}).get("visible", True))
                vis_map = {gid: (not cur_v) if self.mode == "TOGGLE" else (self.mode == "SHOW")}
            res = gcops.apply_guide_cage_op(context, {
                "operation": "GUIDE_CAGE_PATCH", "target": root.name, "group_visibility": vis_map,
            })
        except (RefusalError, ValueError, KeyError) as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        t = res.get("telemetry") or {}
        self.report({"INFO"}, rpt_(n_("Visible guide count: {count}"), count=int(t.get("visible_guides", 0))))
        return {"FINISHED"}


class ANGELO_OT_hair_guide_cage_4view(bpy.types.Operator):
    bl_idname = "angelo.hair_guide_cage_4view"
    bl_label = "Render Hair Guide Cage 4-View Sheet"
    bl_description = "Render a 2x2 orthographic Front / Right Side / Back / Top-Down guide-cage sheet"
    bl_options = {"REGISTER"}

    filepath: bpy.props.StringProperty(name="Output PNG", subtype="FILE_PATH", default="", options={"SKIP_SAVE"})
    filter_glob: bpy.props.StringProperty(default="*.png", options={"HIDDEN"})
    resolution: bpy.props.IntProperty(name="Resolution", default=1024, min=256, max=2048, options={"SKIP_SAVE"})
    show_head: bpy.props.BoolProperty(name="Show Head Mesh", default=True, options={"SKIP_SAVE"})

    def invoke(self, context, _event):
        root = _resolve_active_cage_root(context)
        if root is None:
            self.report({"ERROR"}, rpt_(n_("No Hair Guide Cage root found in scene")))
            return {"CANCELLED"}
        if not self.filepath.strip():
            base_dir = Path(bpy.path.abspath("//")) if bpy.data.filepath else Path(bpy.app.tempdir)
            self.filepath = str(base_dir / f"{root.name}_4view.png")
        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}

    def execute(self, context):
        root = _resolve_active_cage_root(context)
        if root is None:
            self.report({"ERROR"}, rpt_(n_("No Hair Guide Cage root found in scene")))
            return {"CANCELLED"}
        out_fp = self.filepath.strip()
        if not out_fp:
            base_dir = Path(bpy.path.abspath("//")) if bpy.data.filepath else Path(bpy.app.tempdir)
            out_fp = str(base_dir / f"{root.name}_4view.png")
        try:
            res = gcops.apply_guide_cage_op(context, {"operation": "GUIDE_CAGE_RENDER_4VIEW", "target": root.name, "output_path": out_fp, "resolution": self.resolution, "show_head": self.show_head})
            gcops.record_receipt(res)
            img = bpy.data.images.load(res["output_path"], check_existing=True); img.reload()
            for area in (getattr(context.screen, "areas", ()) if getattr(context, "screen", None) else ()):
                if area.type == "IMAGE_EDITOR":
                    area.spaces.active.image = img; break
        except RefusalError as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        self.report({"INFO"}, rpt_(n_("Saved 4-view sheet: {path}"), path=res["output_path"]))
        return {"FINISHED"}


CLASSES = (ANGELO_OT_hair_guide_cage_build, ANGELO_OT_hair_guide_cage_adjust, ANGELO_OT_hair_guide_cage_toggle_group, ANGELO_OT_hair_guide_cage_4view)
