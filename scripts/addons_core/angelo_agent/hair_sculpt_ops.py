# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Interactive Undoable Blender operators for Angelo's Stylized Hair Toolkit.

Every operator validates linked/overridden data before mutation, writes only into
the bound scene's exclusive home collection (``scene_homes.home``), supports
``EXEC_DEFAULT`` headless invocation, and preserves Blender Undo cleanly.
"""

import bpy

from . import hair_pose_lock as pose_lock, hair_sculpt_core as core, hair_sculpt_extrude as extrude, hair_sculpt_live as hlive, live_target
from .anime_char_common import LANDMARK_PROP
from .anime_char_shaders import build_stylized_hair_highlight_material
from .hair_sculpt_spec import (
    HIGHLIGHT_PRESET_NAMES, MAX_CURVES_PER_WALL, PANEL_TAG, SCALP_REF_PROP, WALL_TAG, highlight_preset_params,
)
from .refusal_codes import RefusalError
from .ui_text import iface_, n_, plural_, rpt_

PROFILE_LABELS = {"DIAMOND": n_("Diamond"), "CRESCENT": n_("Crescent"),
                  "FLAT_RIBBON": n_("Ribbon"), "OVAL": n_("Oval")}
PROFILE_ITEMS = tuple((k, lbl, "") for k, lbl in PROFILE_LABELS.items())
PANEL_PRESET_ITEMS = (("FRONT_BANGS", n_("Front Bangs"), ""), ("SIDE_LOCKS", n_("Side Locks"), ""),
                      ("BACK_SHELL", n_("Back Shell"), ""), ("CROWN_CAP", n_("Crown Cap"), ""),
                      ("LAYER_SHELL", n_("Layer Shell"), ""), ("FREE_RIBBON", n_("Free Ribbon"), ""))
PROJECTION_ITEMS = (("UV", n_("Per-Lock UV"), ""), ("HEAD_DOME", n_("Head Dome"), ""))
PANEL_SIDE_ITEMS = (("BOTH", n_("Both Sides"), ""), ("LEFT", n_("Left"), ""), ("RIGHT", n_("Right"), ""))
HIGHLIGHT_ITEMS = tuple((key, {"SOFT_RING": n_("Soft Ring"), "CRISP_COMB": n_("Crisp Comb"),
                               "DOUBLE_HALO": n_("Double Halo"), "SILKY_GLOW": n_("Silky Glow"),
                               "TOUMEIKAN_POM": n_("Translucent POM")}[key], "")
                        for key in HIGHLIGHT_PRESET_NAMES)
POSE_ACTION_ITEMS = (("LOCK", n_("Lock Pose"), ""), ("BAKE_REST", n_("Bake Hair to Rest"), ""),
                     ("UNLOCK", n_("Clear Lock"), ""))

NEED_CURVES_ERR = n_("Select at least two local hair guide curves first")
NEED_WALL_ERR = n_("Select a local hair wall mesh in Object Mode first")
CHAR_PROTECT_ERR = n_("Select a hair wall mesh to thicken (character head meshes are protected)")
CHAR_HIGHLIGHT_ERR = n_("Select a hair mesh for Hair Highlight (character body meshes are protected)")
ALREADY_BAKED_ERR = n_("Selected hair is already bound to a rig or baked to rest pose")
TOO_MANY_CURVES_ERR = n_("Select at most {max_curves} guide curves per hair wall")
NEED_MESH_ERR = n_("Select a local hair mesh in Object Mode first")
NEED_RIG_ERR = n_("Select a local character mesh and its armature to lock pose")
NO_LOCK_ERR = n_("No active Pose Lock found in this scene")
EDIT_MODE_ERR = n_("Leave Edit Mode on {name} first")
LINKED_ERR = n_("{name} is linked or overridden; make it local first")

_LAST_RESULT = {}


def last_result():
    return dict(_LAST_RESULT)


def _set_result(payload):
    _LAST_RESULT.clear(); _LAST_RESULT.update(payload)


class _LiveContext:
    """Minimal live-scene adapter accepted by ``anime_char_shaders``."""

    scene = live_target.SceneAttribute()

    def __init__(self, scene):
        self.scene, self.collection, self.owned_ids = scene, scene.collection, set()

    def track_id(self, datablock):
        self.owned_ids.add(datablock)
        return datablock


_unique_name = extrude.unique_name
_home_collection = extrude.home_collection
_ordered_selected = extrude.ordered_selected
is_character_mesh = extrude.is_character_mesh
_select_exclusive = extrude.select_exclusive
_find_scalp_mesh = extrude.find_scalp_mesh
_assign_material_preserving_outline = extrude.assign_material_preserving_outline


def _require_writable(objs):
    for obj in objs:
        if getattr(obj, "mode", "OBJECT") != "OBJECT" or getattr(obj.data, "is_editmode", False):
            return rpt_(EDIT_MODE_ERR, name=obj.name)
        for blk in (obj, obj.data):
            if blk is not None and (blk.library is not None or getattr(blk, "override_library", None) is not None):
                return rpt_(LINKED_ERR, name=obj.name)
    return ""


class ANGELO_OT_stylized_hair_panel(bpy.types.Operator):
    bl_idname = "angelo.stylized_hair_panel"
    bl_label = "Add Hair Drawing Panel"
    bl_description = "Generate a 3D floating guide shell anchored to the active head mesh for depth-locked hair drawing"
    bl_options = {"REGISTER", "UNDO"}

    preset: bpy.props.EnumProperty(name="Preset", items=PANEL_PRESET_ITEMS, default="FRONT_BANGS")
    side: bpy.props.EnumProperty(name="Side", items=PANEL_SIDE_ITEMS, default="BOTH")
    clearance_mm: bpy.props.FloatProperty(name="Clearance (mm)", default=6.0, min=0.5, max=80.0)
    width: bpy.props.FloatProperty(name="Width", default=0.22, min=0.02, max=2.0, unit="LENGTH")
    length: bpy.props.FloatProperty(name="Length", default=0.26, min=0.02, max=2.5, unit="LENGTH")
    arch: bpy.props.FloatProperty(name="Arch", default=0.22, min=-1.0, max=1.5)

    @classmethod
    def poll(cls, context):
        return context.scene is not None and context.mode == "OBJECT"

    def execute(self, context):
        head = _find_scalp_mesh(context)
        if head is not None:
            err = _require_writable([head])
            if err:
                self.report({"ERROR"}, err)
                return {"CANCELLED"}
        col = _home_collection(context, head)
        name = _unique_name(bpy.data.objects, f"HairPanel_{self.preset.title().replace('_', '')}")
        depsgraph = context.evaluated_depsgraph_get() if head is not None else None
        try:
            panel_obj = core.build_panel_object(
                name, self.preset, head_obj=head, side=self.side, clearance_mm=self.clearance_mm,
                width=self.width, length=self.length, arch=self.arch, depsgraph=depsgraph)
            if head is None or self.preset == "FREE_RIBBON":
                cursor = getattr(context.scene, "cursor", None)
                if cursor is not None:
                    panel_obj.location = tuple(cursor.location)
            col.objects.link(panel_obj)
        except (RefusalError, ValueError, RuntimeError) as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        _set_result({"action": "panel", "object": panel_obj.name, "preset": self.preset, "standalone": head is None})
        msg = (rpt_("Added standalone drawing panel {name} at 3D Cursor", name=panel_obj.name)
               if head is None else rpt_("Added hair drawing panel {name}", name=panel_obj.name))
        self.report({"INFO"}, msg)
        return {"FINISHED"}


class ANGELO_OT_stylized_hair_bridge(bpy.types.Operator):
    bl_idname = "angelo.stylized_hair_bridge"
    bl_label = "Bridge Hair Curves to Wall"
    bl_description = "Bridge two or more hair guide curves into a quad-strip hair wall with V-aligned UVs"
    bl_options = {"REGISTER", "UNDO"}

    samples_v: bpy.props.IntProperty(name="Length Samples", default=14, min=4, max=64)
    cyclic_u: bpy.props.BoolProperty(name="Cyclic Loop", default=False)
    auto_order: bpy.props.BoolProperty(name="Auto Order", default=True)
    weld_radius: bpy.props.FloatProperty(name="Weld Radius", default=0.015, min=0.0, max=0.25, unit="LENGTH")
    clearance_mm: bpy.props.FloatProperty(name="Scalp Clearance (mm)", default=2.5, min=0.0, max=25.0)
    extrude_thickness: bpy.props.FloatProperty(name="Thickness", default=0.0, min=0.0, max=0.5, unit="LENGTH")
    profile: bpy.props.EnumProperty(name="Profile", items=PROFILE_ITEMS, default="DIAMOND")
    tip_collapse: bpy.props.BoolProperty(name="Razor Tip Collapse", default=False)
    compact_profile: bpy.props.BoolProperty(name="Compact Low-Poly Profile", default=False)
    preserve_drawn_width: bpy.props.BoolProperty(name="Preserve Drawn Width", default=False)
    live_sync: bpy.props.BoolProperty(name="Live Curve Sync", default=True)
    mirror_x: bpy.props.BoolProperty(name="Live Mirror X", default=False)

    @classmethod
    def poll(cls, context):
        return context.scene is not None and context.mode == "OBJECT"

    def execute(self, context):
        curves = _ordered_selected(context, "CURVE")
        if len(curves) < 2:
            self.report({"ERROR"}, rpt_(NEED_CURVES_ERR))
            return {"CANCELLED"}
        if len(curves) > MAX_CURVES_PER_WALL:
            self.report({"ERROR"}, rpt_(TOO_MANY_CURVES_ERR, max_curves=MAX_CURVES_PER_WALL))
            return {"CANCELLED"}
        err = _require_writable(curves)
        if err:
            self.report({"ERROR"}, err)
            return {"CANCELLED"}
        scalp = _find_scalp_mesh(context, exclude=curves)
        col = _home_collection(context, scalp or curves[0])
        name = _unique_name(bpy.data.objects, "StylizedHairWall")
        depsgraph = context.evaluated_depsgraph_get() if scalp is not None else None
        try:
            curves_w = [core.sample_curve_world(c, samples_v=self.samples_v) for c in curves]
            bvh = core.build_world_bvh(scalp, depsgraph=depsgraph) if scalp is not None else None
            ref_c = core.head_world_center(scalp, depsgraph=depsgraph) if scalp is not None else None
            wall_obj, info = core.build_wall_object(
                name, curves_w, samples_v=self.samples_v, cyclic_u=self.cyclic_u, auto_order=self.auto_order,
                weld_radius=self.weld_radius, scalp_bvh=bvh, clearance_m=float(self.clearance_mm) * 0.001,
                extrude_thickness=self.extrude_thickness, profile=self.profile, ref_center=ref_c,
                tip_collapse=self.tip_collapse, compact_profile=self.compact_profile,
                preserve_drawn_width=self.preserve_drawn_width)
            if scalp is not None:
                wall_obj[SCALP_REF_PROP] = scalp.name
            col.objects.link(wall_obj)
            if self.live_sync:
                hlive.attach_live_recipe(
                    wall_obj, [c.name for c in curves], scalp_name=(scalp.name if scalp else ""),
                    mirror_x=bool(self.mirror_x), live=True,
                    params=dict(
                        samples_v=int(self.samples_v), cyclic_u=bool(self.cyclic_u), auto_order=bool(self.auto_order),
                        weld_radius=float(self.weld_radius), clearance_m=float(self.clearance_mm) * 0.001,
                        extrude_thickness=float(self.extrude_thickness), profile=self.profile,
                        tip_collapse=bool(self.tip_collapse), compact_profile=bool(self.compact_profile),
                        preserve_drawn_width=bool(self.preserve_drawn_width),
                    ),
                )
                if self.mirror_x:
                    hlive.rebuild_live_wall(wall_obj, scene=context.scene, force=True)
            _select_exclusive(context, wall_obj)
        except (RefusalError, ValueError, RuntimeError) as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        _set_result({"action": "bridge", "object": wall_obj.name, **info})
        self.report({"INFO"}, rpt_("Bridged {curves} into hair wall {name}",
                                   curves=plural_(len(curves), "{count} curve", "{count} curves"), name=wall_obj.name))
        return {"FINISHED"}


class ANGELO_OT_stylized_hair_thicken(bpy.types.Operator):
    bl_idname = "angelo.stylized_hair_thicken"
    bl_label = "Extrude Hair Wall Thickness"
    bl_description = "Add tapered outline-safe stylized volume thickness to selected hair wall meshes"
    bl_options = {"REGISTER", "UNDO"}

    thickness: bpy.props.FloatProperty(name="Thickness", default=0.018, min=0.001, max=0.5, unit="LENGTH")
    profile: bpy.props.EnumProperty(name="Profile", items=PROFILE_ITEMS, default="DIAMOND")
    root_taper: bpy.props.FloatProperty(name="Root Taper", default=0.72, min=0.1, max=1.0)
    tip_taper: bpy.props.FloatProperty(name="Tip Taper", default=0.09, min=0.05, max=1.0)
    clearance_mm: bpy.props.FloatProperty(name="Scalp Clearance (mm)", default=2.5, min=0.0, max=25.0)
    tip_collapse: bpy.props.BoolProperty(name="Razor Tip Collapse", default=False)
    compact_profile: bpy.props.BoolProperty(name="Compact Low-Poly Profile", default=False)
    preserve_drawn_width: bpy.props.BoolProperty(name="Preserve Drawn Width", default=False)
    live_sync: bpy.props.BoolProperty(name="Live Curve Sync", default=True)
    mirror_x: bpy.props.BoolProperty(name="Live Mirror X", default=False)

    @classmethod
    def poll(cls, context):
        return context.scene is not None and context.mode == "OBJECT"

    def execute(self, context):
        all_meshes = [m for m in _ordered_selected(context, "MESH") if not m.get(PANEL_TAG)]
        walls = [m for m in all_meshes if m.get(WALL_TAG)]
        plain = [m for m in all_meshes if not is_character_mesh(m)]
        meshes = walls if walls else plain
        if not meshes:
            msg = rpt_(CHAR_PROTECT_ERR) if all_meshes else rpt_(NEED_WALL_ERR)
            self.report({"ERROR"}, msg)
            return {"CANCELLED"}
        err = _require_writable(meshes)
        if err:
            self.report({"ERROR"}, err)
            return {"CANCELLED"}
        scalp = next((m for m in all_meshes if m not in meshes), None)
        if scalp is None:
            ref_name = next((m.get(SCALP_REF_PROP, "") for m in meshes if m.get(SCALP_REF_PROP)), "")
            scalp = context.scene.objects.get(ref_name) if ref_name else None
        depsgraph = context.evaluated_depsgraph_get() if (scalp is not None and scalp not in meshes) else None
        plans, results = [], []
        try:
            bvh = core.build_world_bvh(scalp, depsgraph=depsgraph) if depsgraph is not None else None
            ref_c = core.head_world_center(scalp, depsgraph=depsgraph) if depsgraph is not None else None
            for obj in meshes:
                plans.append(core.plan_extrude_wall_object(
                    obj, thickness=self.thickness, profile=self.profile, root_taper=self.root_taper,
                    tip_taper=self.tip_taper, scalp_bvh=bvh, clearance_m=float(self.clearance_mm) * 0.001,
                    ref_center=ref_c, tip_collapse=self.tip_collapse, compact_profile=self.compact_profile,
                    preserve_drawn_width=self.preserve_drawn_width))
            for plan in plans:
                results.append(core.commit_extrude_wall_plan(plan))
            for obj in meshes:
                rec = hlive.read_live_recipe(obj)
                if rec is not None:
                    rec["params"] = dict(
                        rec.get("params") or {}, extrude_thickness=float(self.thickness), profile=self.profile,
                        root_taper=float(self.root_taper), tip_taper=float(self.tip_taper),
                        clearance_m=float(self.clearance_mm) * 0.001, tip_collapse=bool(self.tip_collapse),
                        compact_profile=bool(self.compact_profile), preserve_drawn_width=bool(self.preserve_drawn_width),
                    )
                    hlive.write_live_recipe(obj, rec)
                    if rec.get("live") and rec.get("mirror_x"):
                        hlive.rebuild_live_wall(obj, scene=context.scene, force=True)
        except (RefusalError, ValueError, RuntimeError) as error:
            core.discard_extrude_wall_plans(plans)
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        _set_result({"action": "thicken", "count": len(results), "profile": self.profile,
                     "object": results[0]["object"]})
        self.report({"INFO"}, rpt_("Thickened {objects} ({profile})",
                                   objects=plural_(len(results), "{count} hair wall", "{count} hair walls"),
                                   profile=iface_(PROFILE_LABELS[self.profile])))
        return {"FINISHED"}


class ANGELO_OT_stylized_hair_braid(bpy.types.Operator):
    bl_idname = "angelo.stylized_hair_braid"
    bl_label = "Generate Link-Based Hair Braid"
    bl_description = "Sweep modular procedural quad braid links along the selected guide curve"
    bl_options = {"REGISTER", "UNDO"}

    link_count: bpy.props.IntProperty(name="Links", default=14, min=3, max=64)
    strands: bpy.props.IntProperty(name="Strands", default=3, min=2, max=4)
    width: bpy.props.FloatProperty(name="Width", default=0.055, min=0.004, max=0.5, unit="LENGTH")
    thickness: bpy.props.FloatProperty(name="Thickness", default=0.030, min=0.002, max=0.5, unit="LENGTH")
    twist_deg: bpy.props.FloatProperty(name="Twist (deg)", default=0.0, min=-720.0, max=720.0)
    weave_tightness: bpy.props.FloatProperty(name="Weave Tightness", default=0.85, min=0.25, max=1.5)
    profile: bpy.props.EnumProperty(name="Profile", items=PROFILE_ITEMS, default="OVAL")
    clearance_mm: bpy.props.FloatProperty(name="Scalp Clearance (mm)", default=2.0, min=0.0, max=25.0)

    @classmethod
    def poll(cls, context):
        return context.scene is not None and context.mode == "OBJECT"

    def execute(self, context):
        curves = _ordered_selected(context, "CURVE")
        if curves:
            err = _require_writable([curves[0]])
            if err:
                self.report({"ERROR"}, err)
                return {"CANCELLED"}
        scalp = _find_scalp_mesh(context, exclude=curves)
        col = _home_collection(context, curves[0] if curves else scalp)
        name = _unique_name(bpy.data.objects, "StylizedHairBraid")
        try:
            if curves:
                spine = core.sample_curve_world(curves[0], samples_v=max(16, int(self.link_count) * 2))
            else:
                cursor = getattr(context.scene, "cursor", None)
                origin = tuple(cursor.location) if cursor is not None else (0.0, 0.0, 0.45)
                spine = [(origin[0], origin[1], origin[2] - 0.45 * (i / 12.0)) for i in range(13)]
            depsgraph = context.evaluated_depsgraph_get() if scalp is not None else None
            bvh = core.build_world_bvh(scalp, depsgraph=depsgraph) if scalp is not None else None
            ref_c = core.head_world_center(scalp, depsgraph=depsgraph) if scalp is not None else None
            braid_obj, info = core.build_braid_object(
                name, spine, link_count=self.link_count, strands=self.strands, width=self.width,
                thickness=self.thickness, twist_deg=self.twist_deg, weave_tightness=self.weave_tightness,
                profile=self.profile, scalp_bvh=bvh, clearance_m=float(self.clearance_mm) * 0.001, ref_center=ref_c)
            if scalp is not None:
                braid_obj[SCALP_REF_PROP] = scalp.name
            col.objects.link(braid_obj)
            _select_exclusive(context, braid_obj)
        except (RefusalError, ValueError, RuntimeError) as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        _set_result({"action": "braid", "object": braid_obj.name, **info})
        self.report({"INFO"}, rpt_("Generated stylized hair braid {name}", name=braid_obj.name))
        return {"FINISHED"}


class ANGELO_OT_stylized_hair_pose_lock(bpy.types.Operator):
    bl_idname = "angelo.stylized_hair_pose_lock"
    bl_label = "Hair Pose Lock"
    bl_description = "Lock the active character pose for hair authoring or bake posed hair back into rest-bind space"
    bl_options = {"REGISTER", "UNDO"}

    action: bpy.props.EnumProperty(name="Action", items=POSE_ACTION_ITEMS, default="LOCK")

    @classmethod
    def poll(cls, context):
        return context.scene is not None and context.mode in {"OBJECT", "POSE"}

    def execute(self, context):
        scene = context.scene
        if self.action == "UNLOCK":
            pose_lock.clear_pose_lock(scene)
            _set_result({"action": "pose_unlock"})
            self.report({"INFO"}, rpt_("Cleared Hair Pose Lock"))
            return {"FINISHED"}

        if self.action == "LOCK":
            arms = _ordered_selected(context, "ARMATURE")
            meshes = [m for m in _ordered_selected(context, "MESH") if not m.get(PANEL_TAG) and not m.get(WALL_TAG)]
            arm = arms[0] if arms else None
            target = meshes[0] if meshes else None
            if target is not None and arm is None:
                mod = next((m for m in target.modifiers if m.type == "ARMATURE" and m.object is not None), None)
                arm = mod.object if mod is not None else None
            if arm is not None and target is None:
                bound = [o for o in scene.objects if o.type == "MESH" and not o.get(PANEL_TAG) and not o.get(WALL_TAG)
                         and any(m.type == "ARMATURE" and m.show_viewport and m.object == arm for m in o.modifiers)]
                lm_bound = [o for o in bound if o.get(LANDMARK_PROP)]
                if len(lm_bound) == 1:
                    target = lm_bound[0]
                elif len(bound) == 1:
                    target = bound[0]
            if arm is None or target is None:
                self.report({"ERROR"}, rpt_(NEED_RIG_ERR))
                return {"CANCELLED"}
            try:
                receipt = pose_lock.lock_pose(scene, target, arm)
            except (RefusalError, ValueError, RuntimeError) as error:
                self.report({"ERROR"}, str(error))
                return {"CANCELLED"}
            _set_result({"action": "pose_lock", **receipt})
            self.report({"INFO"}, rpt_("Locked pose on {name}", name=arm.name))
            return {"FINISHED"}

        # BAKE_REST: validate & plan ALL candidates atomically before mutating any mesh/curve.
        lock_data = pose_lock.read_pose_lock(scene)
        if lock_data is None:
            self.report({"ERROR"}, rpt_(NO_LOCK_ERR))
            return {"CANCELLED"}
        arm, target = pose_lock.resolve_pose_lock_objects(scene, lock_data)
        if arm is None or target is None:
            self.report({"ERROR"}, rpt_(NEED_RIG_ERR))
            return {"CANCELLED"}
        raw_candidates = [o for o in _ordered_selected(context)
                          if o.type in {"MESH", "CURVE"} and o != target and o != arm and not o.get(PANEL_TAG)]
        if not raw_candidates:
            self.report({"ERROR"}, rpt_(NEED_MESH_ERR))
            return {"CANCELLED"}
        lock_id = lock_data.get("lock_id")
        candidates = [o for o in raw_candidates if not pose_lock.is_already_bound(o, arm, lock_id=lock_id)]
        if not candidates:
            self.report({"ERROR"}, rpt_(ALREADY_BAKED_ERR))
            return {"CANCELLED"}
        err = _require_writable(candidates)
        if err:
            self.report({"ERROR"}, err)
            return {"CANCELLED"}
        def _eval_dg():
            context.view_layer.update()
            return context.evaluated_depsgraph_get()
        receipts = []
        try:
            cache = pose_lock.prepare_target_projection(
                target, arm, bone_matrices_override=lock_data["bone_matrices"])
            plans = [pose_lock.plan_unpose_object(
                obj, target, arm, bone_matrices_override=lock_data["bone_matrices"],
                lock_id=lock_id, target_cache=cache) for obj in candidates]
            for plan in plans:
                receipts.append(pose_lock.commit_unpose_plan(plan, eval_depsgraph=_eval_dg))
        except (RefusalError, ValueError, RuntimeError) as error:
            self.report({"ERROR"}, str(error)); return {"CANCELLED"}
        worst_mm = max(r["max_roundtrip_error_mm"] for r in receipts)
        _set_result({"action": "pose_bake_rest", "count": len(receipts), "max_roundtrip_error_mm": worst_mm})
        self.report({"INFO"}, rpt_("Mapped {objects} to rest pose", objects=plural_(len(receipts), "{count} hair object", "{count} hair objects")))
        return {"FINISHED"}


class ANGELO_OT_stylized_hair_highlight(bpy.types.Operator):
    bl_idname = "angelo.stylized_hair_highlight"
    bl_label = "Apply Anime Hair Highlight"
    bl_description = "Build and assign a customizable EEVEE Next and Cycles anime hair angel-ring highlight shader"
    bl_options = {"REGISTER", "UNDO"}

    preset: bpy.props.EnumProperty(name="Preset", items=HIGHLIGHT_ITEMS, default="CRISP_COMB")
    hair_color: bpy.props.FloatVectorProperty(name="Hair Color", subtype="COLOR", size=4, default=(0.18, 0.24, 0.52, 1.0), min=0.0, max=1.0)
    highlight_strength: bpy.props.FloatProperty(name="Highlight Strength", default=0.90, min=0.0, max=2.0)
    band_height: bpy.props.FloatProperty(name="Band Height", default=0.27, min=0.05, max=0.95)
    band_width: bpy.props.FloatProperty(name="Band Width", default=0.12, min=0.02, max=0.45)
    comb_breakup: bpy.props.FloatProperty(name="Comb Breakup", default=0.40, min=0.0, max=1.0)
    view_tilt: bpy.props.FloatProperty(name="View Tilt", default=0.22, min=-1.0, max=1.0)
    projection_mode: bpy.props.EnumProperty(name="Projection", items=PROJECTION_ITEMS, default="UV")
    strand_crevice_strength: bpy.props.FloatProperty(name="Strand Crevices", default=0.0, min=0.0, max=1.0)
    parallax_depth: bpy.props.FloatProperty(name="Parallax Luster Depth", default=0.0, min=0.0, max=0.25)
    skin_bleed_strength: bpy.props.FloatProperty(name="Bang-Tip Skin Bleed", default=0.0, min=0.0, max=1.0)
    backlit_strength: bpy.props.FloatProperty(name="Backlit Translucency", default=0.0, min=0.0, max=2.0)
    ridge_safe_rim: bpy.props.BoolProperty(name="Ridge-Safe Rim", default=True)
    use_preset_defaults: bpy.props.BoolProperty(name="Use Preset Defaults", default=True)
    preserve_existing_color: bpy.props.BoolProperty(name="Keep Existing Hair Color", default=False)

    @classmethod
    def poll(cls, context): return context.scene is not None and context.mode == "OBJECT"

    def execute(self, context):
        from .anime_char_card_helpers import sample_object_linear_color
        from .studios.puppet_25d.through_bangs_math import is_bangs_hair_name
        all_meshes = [m for m in _ordered_selected(context, "MESH") if not m.get(PANEL_TAG)]
        walls = [m for m in all_meshes if m.get(WALL_TAG) and not m.get(LANDMARK_PROP)]
        hair_named = [m for m in all_meshes if not m.get(LANDMARK_PROP) and is_bangs_hair_name(m.name)]
        plain = [m for m in all_meshes if not is_character_mesh(m)]
        meshes = walls or hair_named or plain
        if not meshes:
            self.report({"ERROR"}, rpt_(CHAR_HIGHLIGHT_ERR) if all_meshes else rpt_(NEED_MESH_ERR))
            return {"CANCELLED"}
        if (err := _require_writable(meshes)):
            self.report({"ERROR"}, err); return {"CANCELLED"}
        live, params = _LiveContext(context.scene), highlight_preset_params(self.preset)
        if not self.use_preset_defaults:
            params.update({
                "highlight_strength": float(self.highlight_strength), "band_height": float(self.band_height),
                "band_width": float(self.band_width), "comb_breakup": float(self.comb_breakup),
                "view_tilt": float(self.view_tilt), "ridge_safe_rim": bool(self.ridge_safe_rim),
            })
            for k, val in (("parallax_depth", self.parallax_depth), ("skin_bleed_strength", self.skin_bleed_strength), ("backlit_strength", self.backlit_strength)):
                if val > 1e-5: params[k] = float(val)
        chosen_color = list(self.hair_color)
        if self.preserve_existing_color and (sampled := sample_object_linear_color(meshes[0])) is not None:
            _srgb = lambda c: 12.92 * c if c <= 0.0031308 else 1.055 * (c ** (1.0 / 2.4)) - 0.055
            chosen_color = [_srgb(max(0.0, min(1.0, float(sampled[i])))) for i in range(3)] + [1.0]
        params.update(hair_color=chosen_color, projection_mode=self.projection_mode, strand_crevice_strength=float(self.strand_crevice_strength))
        try:
            mat_name = _unique_name(bpy.data.materials, f"AnimeHairHighlight_{self.preset.title().replace('_', '')}")
            mat = build_stylized_hair_highlight_material(live, mat_name, params)
            for obj in meshes: _assign_material_preserving_outline(obj, mat)
        except (RefusalError, ValueError, RuntimeError) as error:
            self.report({"ERROR"}, str(error)); return {"CANCELLED"}
        _set_result({"action": "highlight", "count": len(meshes), "preset": self.preset, "material": mat.name})
        self.report({"INFO"}, rpt_("Applied anime hair highlight to {objects}", objects=plural_(len(meshes), "{count} mesh", "{count} meshes")))
        return {"FINISHED"}


CLASSES = (
    ANGELO_OT_stylized_hair_panel, ANGELO_OT_stylized_hair_bridge, ANGELO_OT_stylized_hair_thicken,
    ANGELO_OT_stylized_hair_braid, ANGELO_OT_stylized_hair_pose_lock, ANGELO_OT_stylized_hair_highlight,
)
