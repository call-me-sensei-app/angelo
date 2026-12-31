# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Character Studio Blender operators, corner-card bridge & + menu registration."""

import os

import bpy
from bpy.props import BoolProperty, CollectionProperty, EnumProperty, FloatProperty, IntProperty, StringProperty

from . import (
    card_host, card_keep_clear as keep, card_scene, char_studio_card as card_mod,
    char_studio_ops as cops, chat_destinations, garment_textile_ops as gtex,
)
from .char_studio_spec import WEAVE_PRESET_SPECS
from .char_studio_ui_helpers import (
    active_char_studio_card as _active_char_studio_card,
    active_mesh_and_body as _active_mesh_and_body,
    frame_viewport_to_camera as _frame_viewport_to_camera,
    is_local_mesh as _is_local_mesh,
    undo_push as _undo_push,
)
from .refusal_codes import RefusalError
from .ui_text import iface_, n_, rpt_

TITLE = n_("Character Studio")
WHY = n_("Tapes, pinned proportions, foot/nail detail, 4-bone weights, textile PBR, realistic head, avatar opt & cornea eyes")
GLYPH = "char_studio"

_MSG_NO_MESH = n_("Select a local editable mesh object first")
_MSG_NO_RIG_MESH = n_("Select a local rigged mesh object first")
_MSG_NO_GARMENT = n_("Select a local garment mesh first")
_MSG_NO_SCENE = n_("The target scene is no longer available")
_MSG_NO_VIEW3D = n_("No 3D Viewport found in this window to frame")
_MSG_UNKNOWN_CAM = n_("Unknown camera preset '{preset}'")
_MSG_UNKNOWN_ACT = n_("Unknown action: {action}")
_MSG_MEASURED = n_("Measured {name}")
_MSG_MEASURE_SUM = n_("H {h} cm | Sh {sh} | Bust {b} | Waist {w} | Hip {hip} cm")
_MSG_FRAMED = n_("Framed {label}")
_MSG_LENS = n_("Lens {lens} mm")
_MSG_SCULPTED = n_("Sculpted {name}")
_MSG_DETAILED = n_("Detailed {regions}")
_MSG_MAX_DELTA = n_("Max delta {mm} mm")
_MSG_REDUCED = n_("Reduced {count} verts (<= {max_inf} bones)")
_MSG_REDUCED_SUM = n_("RMS {rms} mm vs naive {naive} mm ({pct}%)")
_MSG_BAKED = n_("Baked {weave}")
_MSG_MAT = n_("Material: {mat}")
_MSG_FIT_MAP = n_("Fit Map ({mode})")
_MSG_FIT_SUM = n_("Attribute: {attr} | Clips: {clips}")
_MSG_RPT_MEASURE = n_("{name}: H={h}cm Bust={b}cm Waist={w}cm Hip={hip}cm")
_MSG_RPT_PROP = n_("Proportions updated on {name} (max {mm} mm)")
_MSG_RPT_EXT = n_("Detailed {name} ({verts} verts, max {mm} mm)")
_MSG_RPT_SKIN = n_("Reduced {count} verts: RMS {rms} mm vs naive {naive} mm")
_MSG_RPT_BAKE = n_("Baked {weave} PBR onto {name} ({mat})")
_MSG_RPT_FIT = n_("Fit Map ({mode}) written to {attr} ({clips} clips)")

_CAM_ENUM = tuple((k, lbl, "") for k, lbl in card_mod.CAMERA_CHOICES)
_WEAVE_ENUM = tuple((k, lbl, "") for k, lbl in card_mod.WEAVE_CHOICES)
_FIT_ENUM = tuple((k, lbl, "") for k, lbl in card_mod.FIT_MODE_CHOICES)

_LAST_MEASURE = {}


class _CardLive:
    """Scene state & operator dispatch backing ``CharStudioCard``."""

    def __init__(self, scope=None):
        self.scope = scope
        self.card = None
        self._last_height_by_uid = {}
        self._gnm_cache = {}

    def snapshot(self):
        _win, _scene, layer = card_scene.scene_and_layer(self.card, self.scope)
        obj, body, arm = _active_mesh_and_body(layer)
        tris = max(0, len(obj.data.loops) - 2 * len(obj.data.polygons)) if (obj is not None and obj.data) else 0
        tracked = [o for o in (obj, body) if o is not None]
        uid = getattr(obj, "session_uid", id(obj)) if obj is not None else None
        from .studios.gnm_head import card_bridge as gnm_bridge
        from .studios.parametric_character import card_section as param_sec
        head_ok, body_ok, su_run, su_fail, su_txt = gnm_bridge.poll_gnm_pack_snapshot(self._gnm_cache)
        is_head, active_ver, sl_cnt, sl_pairs, pbr_res, fh_sum = gnm_bridge.read_gnm_head_snapshot(obj)
        return card_mod.Snapshot(
            object_name=obj.name if obj else "", armature_name=arm.name if arm else "",
            body_name=body.name if body else "", tri_count=tris,
            measured_height_cm=self._last_height_by_uid.get(uid, 0.0) if uid is not None else 0.0,
            keep_clear=keep.view_screen(tracked) if tracked else keep.NOTHING,
            gnm_head_installed=head_ok, gnm_body_installed=body_ok,
            gnm_setup_running=su_run, gnm_setup_failed=su_fail, gnm_setup_status=su_txt,
            gnm_is_head=is_head, gnm_active_version=active_ver, gnm_slider_count=sl_cnt,
            gnm_sliders_mm=sl_pairs, gnm_pbr_res=pbr_res, gnm_facial_hair_summary=fh_sum,
            coupled_recipe=param_sec.read_char_coupled_snapshot(obj),
        )

    def apply(self, action, host, params=None):
        p = dict(params or {})
        if self.scope is not None:
            problem = self.scope.check()
            if problem:
                return False, card_mod.ERROR_KIND, problem, ""
        win, scene, layer = card_scene.scene_and_layer(self.card, self.scope, host)
        if scene is None or layer is None:
            return False, card_mod.ERROR_KIND, iface_(_MSG_NO_SCENE), ""
        obj, body, arm = _active_mesh_and_body(layer)
        from .studios.gnm_head import card_bridge as gnm_bridge
        if action in gnm_bridge.HEAD_ACTIONS: return gnm_bridge.apply_head_card_action(action, scene, layer, obj, body, p, _undo_push)
        from .studios.cornea_eye import card_bridge as eye_bridge
        if action in eye_bridge.EYE_ACTIONS: return eye_bridge.apply_eye_card_action(action, scene, layer, obj, body, p, _undo_push)
        from .studios.foot_contact import card_bridge as fc_bridge
        if action in fc_bridge.FOOT_CONTACT_ACTIONS: return fc_bridge.apply_foot_contact_card_action(action, scene, layer, obj, body, arm, p, _undo_push)
        if action in {"avatar_analyze", "avatar_mask", "avatar_restore", "avatar_atlas", "avatar_export_copy"}:
            from .studios.avatar_opt.ops import run_avatar_card_action
            ok, title, detail, changed = run_avatar_card_action(action, scene, layer, obj, body, p)
            if changed and ok:
                _undo_push(iface_("Avatar Optimizer"))
            return (True, card_mod.INFO_KIND, title, detail) if ok else (False, card_mod.ERROR_KIND, title, "")
        if obj is None:
            return False, card_mod.ERROR_KIND, iface_(_MSG_NO_MESH), ""
        uid = getattr(obj, "session_uid", id(obj))
        try:
            if action == "measure":
                rep = cops.run_char_measure(obj, armature=arm)
                _LAST_MEASURE.clear()
                _LAST_MEASURE.update(rep)
                m = rep["measurements"]
                self._last_height_by_uid[uid] = float(m.get("height_cm", 0.0))
                summary = iface_(_MSG_MEASURE_SUM, h=m["height_cm"], sh=m["shoulder_cm"],
                                 b=m["bust_cm"], w=m["waist_cm"], hip=m["hip_cm"])
                return True, card_mod.INFO_KIND, iface_(_MSG_MEASURED, name=obj.name), summary

            if action == "frame_camera":
                rep = cops.run_char_measure(obj, armature=arm, include_cameras=True)
                preset_key = str(p.get("camera_preset", "FULL_THREE_QUARTER")).upper()
                cam = (rep.get("camera_presets") or {}).get(preset_key)
                if cam is None:
                    return False, card_mod.ERROR_KIND, iface_(_MSG_UNKNOWN_CAM, preset=preset_key), ""
                if not _frame_viewport_to_camera(cam, host=host, window=win):
                    return False, card_mod.ERROR_KIND, iface_(_MSG_NO_VIEW3D), ""
                cam_lbl = iface_(dict(card_mod.CAMERA_CHOICES).get(preset_key, preset_key.replace("_", " ").title()))
                return True, card_mod.INFO_KIND, iface_(_MSG_FRAMED, label=cam_lbl), iface_(_MSG_LENS, lens=cam["lens"])

            if action in ("apply_coupled_recipe", "reset_coupled_recipe"):
                from .studios.parametric_character import card_section as param_sec
                return param_sec.apply_char_coupled_card_action(action, obj, arm, scene, p, cops, _undo_push, card_mod, self._last_height_by_uid, uid)

            if action == "apply_proportions":
                res = cops.run_char_proportion_sculpt(obj, p, armature=arm, scene=scene)
                _undo_push(iface_("Character Proportions"))
                self._last_height_by_uid[uid] = float(res["measurements"]["height_cm"])
                return True, card_mod.INFO_KIND, iface_(_MSG_SCULPTED, name=obj.name), iface_(_MSG_MAX_DELTA, mm=res["max_displacement_mm"])

            if action == "apply_extremity":
                res = cops.run_char_extremity_detail(obj, p, armature=arm)
                _undo_push(iface_("Extremity Detail"))
                regions = ", ".join(res["regions"]) or obj.name
                return True, card_mod.INFO_KIND, iface_(_MSG_DETAILED, regions=regions), iface_(_MSG_MAX_DELTA, mm=res["max_displacement_mm"])

            if action == "skin_reduce":
                res = cops.run_char_skin_reduce(obj, p, armature=arm, scene=scene, view_layer=layer)
                _undo_push(iface_("Motion-Fit Skin Reduce"))
                return (True, card_mod.INFO_KIND,
                        iface_(_MSG_REDUCED, count=res["vertices_reduced"], max_inf=res["max_influences_after"]),
                        iface_(_MSG_REDUCED_SUM, rms=res["rms_pose_error_mm"], naive=res["naive_rms_pose_error_mm"], pct=res["improvement_pct"]))

            if action == "bake_textile":
                res = gtex.run_garment_textile_bake(obj, p)
                _undo_push(iface_("Bake Textile PBR"))
                w_lbl = iface_(dict(card_mod.WEAVE_CHOICES).get(res["weave_type"], WEAVE_PRESET_SPECS.get(res["weave_type"], {}).get("label", res["weave_type"])))
                return True, card_mod.INFO_KIND, iface_(_MSG_BAKED, weave=w_lbl), iface_(_MSG_MAT, mat=res["material"])

            if action == "paint_fit_map":
                res = gtex.run_garment_fit_map(obj, p, body_obj=body)
                _undo_push(iface_("Paint Garment Fit Map"))
                clips = res["penetrating_vertices"] if res["penetrating_vertices"] is not None else "n/a"
                return (True, card_mod.INFO_KIND,
                        iface_(_MSG_FIT_MAP, mode=res["mode"]),
                        iface_(_MSG_FIT_SUM, attr=res["attribute"], clips=clips))
        except Exception as exc:  # noqa: BLE001 — card_host boundary must never crash the draw/event loop
            return False, card_mod.ERROR_KIND, str(exc), ""
        return False, card_mod.ERROR_KIND, iface_(_MSG_UNKNOWN_ACT, action=action), ""


class ANGELO_OT_char_studio_card(bpy.types.Operator):
    """Open the Character Anatomy, Proportion, Skinning & Textile Studio corner card"""

    bl_idname = "angelo.char_studio_card"
    bl_label = "Character Studio"
    bl_description = "Open Character Studio for tapes, proportions, foot/nail detail, skin weights, realistic head, avatar opt & cornea eyes"
    bl_options = {"REGISTER"}
    target_tab: StringProperty(default="", options={"SKIP_SAVE"})

    def execute(self, context):
        if card_host.is_active(card_mod.KIND):
            active = card_host.active_card()
            if active is not None and self.target_tab:
                active.select_target_tab(self.target_tab)
            card_host.refresh(card_mod.KIND)
            return {"FINISHED"}
        try:
            scope = card_scene.resolve(context)
        except card_scene.Refused as why:
            self.report({"ERROR"}, str(why))
            return {"CANCELLED"}
        src = _CardLive(scope)
        card = card_mod.CharStudioCard(src)
        from . import workspace_focus
        wanted_tab = self.target_tab or workspace_focus.preferred_tab_for("char_studio")
        if wanted_tab:
            card.select_target_tab(wanted_tab)
        src.card = card
        card_host.request(card, scope=scope)
        card_host.pump(lambda: True)
        return {"FINISHED"}


class ANGELO_OT_char_measure(bpy.types.Operator):
    """Measure anthropometric character tapes, extremity metrics & canonical close-up cameras"""

    bl_idname = "angelo.char_measure"
    bl_label = "Character: Measure Anthropometric Tapes"
    bl_description = "Measure anthropometric character tapes, extremity metrics and canonical close-up cameras"
    bl_options = {"REGISTER"}

    def execute(self, context):
        obj, _body, arm = _active_mesh_and_body(card_scene.launch_layer(context))
        if obj is None:
            self.report({"WARNING"}, rpt_(_MSG_NO_MESH))
            return {"CANCELLED"}
        try:
            rep = cops.run_char_measure(obj, armature=arm)
            _LAST_MEASURE.clear()
            _LAST_MEASURE.update(rep)
        except (RefusalError, ValueError, RuntimeError, OSError) as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        m = rep["measurements"]
        self.report({"INFO"}, rpt_(_MSG_RPT_MEASURE, name=obj.name, h=m["height_cm"], b=m["bust_cm"], w=m["waist_cm"], hip=m["hip_cm"]))
        return {"FINISHED"}


class ANGELO_OT_char_frame_preset(bpy.types.Operator):
    """Frame the 3D Viewport on a canonical anatomical inspection preset"""

    bl_idname = "angelo.char_frame_preset"
    bl_label = "Character: Frame Canonical View"
    bl_description = "Frame the 3D Viewport on a canonical anatomical inspection preset"
    bl_options = {"REGISTER"}

    preset: EnumProperty(name="Preset", items=_CAM_ENUM, default="FULL_THREE_QUARTER")

    def execute(self, context):
        obj, _body, arm = _active_mesh_and_body(card_scene.launch_layer(context))
        if obj is None:
            self.report({"WARNING"}, rpt_(_MSG_NO_MESH))
            return {"CANCELLED"}
        try:
            rep = cops.run_char_measure(obj, armature=arm, include_cameras=True)
            cam = rep["camera_presets"][self.preset]
            if not _frame_viewport_to_camera(cam, window=getattr(context, "window", None)):
                self.report({"WARNING"}, rpt_(_MSG_NO_VIEW3D))
                return {"CANCELLED"}
        except (RefusalError, ValueError, RuntimeError, OSError, KeyError) as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        return {"FINISHED"}


class ANGELO_OT_char_proportion_sculpt(bpy.types.Operator):
    """Apply smooth parametric body proportions (optionally non-destructive Shape Key)"""

    bl_idname = "angelo.char_proportion_sculpt"
    bl_label = "Character: Proportion Sculpt"
    bl_description = "Apply smooth parametric body proportions, optionally as a non-destructive Shape Key"
    bl_options = {"REGISTER", "UNDO"}

    height_cm: FloatProperty(name="Height (cm)", default=0.0, min=0.0, max=260.0)
    shoulder_scale: FloatProperty(name="Shoulders", default=1.0, min=0.6, max=1.5)
    chest_scale: FloatProperty(name="Chest/Bust", default=1.0, min=0.6, max=1.5)
    waist_scale: FloatProperty(name="Waist", default=1.0, min=0.6, max=1.5)
    hip_scale: FloatProperty(name="Hips", default=1.0, min=0.6, max=1.5)
    thigh_scale: FloatProperty(name="Thighs", default=1.0, min=0.6, max=1.5)
    write_as_shape_key: BoolProperty(name="Write as Shape Key", default=False)

    def execute(self, context):
        obj, _body, arm = _active_mesh_and_body(card_scene.launch_layer(context))
        if obj is None:
            self.report({"WARNING"}, rpt_(_MSG_NO_MESH))
            return {"CANCELLED"}
        params = {
            "height_cm": (self.height_cm if self.height_cm >= 50.0 else None),
            "shoulder_scale": self.shoulder_scale, "chest_scale": self.chest_scale,
            "waist_scale": self.waist_scale, "hip_scale": self.hip_scale,
            "thigh_scale": self.thigh_scale, "write_as_shape_key": self.write_as_shape_key,
        }
        try:
            res = cops.run_char_proportion_sculpt(obj, params, armature=arm)
        except (RefusalError, ValueError, RuntimeError, OSError) as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        self.report({"INFO"}, rpt_(_MSG_RPT_PROP, name=obj.name, mm=res["max_displacement_mm"]))
        return {"FINISHED"}


class ANGELO_OT_char_extremity_detail(bpy.types.Operator):
    """Sculpt anatomical foot/hand padding, plantar squash, toe grooves and nail beds"""

    bl_idname = "angelo.char_extremity_detail"
    bl_label = "Character: Extremity & Plantar Detail"
    bl_description = "Sculpt anatomical foot and hand padding, plantar squash, toe grooves and nail beds"
    bl_options = {"REGISTER", "UNDO"}

    plantar_load: FloatProperty(name="Plantar Load", default=0.45, min=0.0, max=1.0)
    arch_lift: FloatProperty(name="Arch Lift", default=0.20, min=-1.0, max=1.0)
    nail_bed_depth: FloatProperty(name="Nail Bed Depth", default=0.45, min=0.0, max=1.0)
    cuticle_ridge: FloatProperty(name="Cuticle Ridge", default=0.35, min=0.0, max=1.0)
    toe_groove_strength: FloatProperty(name="Toe Grooves", default=0.35, min=0.0, max=1.0)
    write_as_shape_key: BoolProperty(name="Write as Shape Key", default=False)

    def execute(self, context):
        obj, _body, arm = _active_mesh_and_body(card_scene.launch_layer(context))
        if obj is None:
            self.report({"WARNING"}, rpt_(_MSG_NO_MESH))
            return {"CANCELLED"}
        params = {
            "region": "FEET", "plantar_load": self.plantar_load, "arch_lift": self.arch_lift,
            "nail_bed_depth": self.nail_bed_depth, "cuticle_ridge": self.cuticle_ridge,
            "toe_groove_strength": self.toe_groove_strength, "write_as_shape_key": self.write_as_shape_key,
        }
        try:
            res = cops.run_char_extremity_detail(obj, params, armature=arm)
        except (RefusalError, ValueError, RuntimeError, OSError) as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        self.report({"INFO"}, rpt_(_MSG_RPT_EXT, name=obj.name, verts=res["modified_vertices"], mm=res["max_displacement_mm"]))
        return {"FINISHED"}


class ANGELO_OT_char_skin_reduce(bpy.types.Operator):
    """Reduce skin weights to <=4 influences via exact motion-fitted simplex QP"""

    bl_idname = "angelo.char_skin_reduce"
    bl_label = "Character: Motion-Fit 4-Bone Skin Reduce"
    bl_description = "Reduce skin weights to at most 4 influences via motion-fitted simplex QP"
    bl_options = {"REGISTER", "UNDO"}

    max_influences: IntProperty(name="Max Influences", default=4, min=1, max=8)
    pose_samples: IntProperty(name="Pose Samples", default=12, min=4, max=32)

    def execute(self, context):
        layer = card_scene.launch_layer(context)
        obj, _body, arm = _active_mesh_and_body(layer)
        if obj is None:
            self.report({"WARNING"}, rpt_(_MSG_NO_RIG_MESH))
            return {"CANCELLED"}
        try:
            res = cops.run_char_skin_reduce(
                obj, {"max_influences": self.max_influences, "pose_samples": self.pose_samples},
                armature=arm, scene=context.scene, view_layer=layer,
            )
        except (RefusalError, ValueError, RuntimeError, OSError) as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        self.report({"INFO"}, rpt_(_MSG_RPT_SKIN, count=res["vertices_reduced"], rms=res["rms_pose_error_mm"], naive=res["naive_rms_pose_error_mm"]))
        return {"FINISHED"}


class ANGELO_OT_garment_textile_bake(bpy.types.Operator):
    """Bake export-ready procedural textile weave/knit/lace/sheer PBR maps onto a garment"""

    bl_idname = "angelo.garment_textile_bake"
    bl_label = "Garment: Bake Procedural Textile PBR"
    bl_description = "Bake export-ready procedural textile weave, knit, lace or sheer PBR maps onto a garment"
    bl_options = {"REGISTER", "UNDO"}

    weave_type: EnumProperty(name="Weave", items=_WEAVE_ENUM, default="PLAIN_WEAVE")
    resolution: IntProperty(name="Resolution", default=512, min=128, max=2048)
    relief: FloatProperty(name="Relief", default=0.65, min=0.0, max=2.0)
    strain_reactive_sheer: BoolProperty(name="Strain-Reactive Sheer", default=False)
    hem_stripes: IntProperty(name="Hem Stripes", default=0, min=0, max=6)
    export_dir: StringProperty(name="Export Folder", subtype="DIR_PATH", default="", options={"SKIP_SAVE"})

    def execute(self, context):
        obj, _body, _arm = _active_mesh_and_body(card_scene.launch_layer(context))
        if obj is None:
            self.report({"WARNING"}, rpt_(_MSG_NO_GARMENT))
            return {"CANCELLED"}
        params = {
            "weave_type": self.weave_type, "resolution": self.resolution, "relief": self.relief,
            "strain_reactive_sheer": self.strain_reactive_sheer, "hem_stripes": self.hem_stripes,
            "export_dir": self.export_dir.strip() or None,
        }
        try:
            res = gtex.run_garment_textile_bake(obj, params)
        except (RefusalError, ValueError, RuntimeError, OSError) as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        self.report({"INFO"}, rpt_(_MSG_RPT_BAKE, weave=res["weave_type"], name=obj.name, mat=res["material"]))
        return {"FINISHED"}


class ANGELO_OT_garment_fit_map(bpy.types.Operator):
    """Paint per-panel garment strain% and body-proximity heatmap into Angelo_FitMap"""

    bl_idname = "angelo.garment_fit_map"
    bl_label = "Garment: Paint Fit Map"
    bl_description = "Paint per-panel garment strain and body-proximity heatmap into Angelo_FitMap"
    bl_options = {"REGISTER", "UNDO"}

    mode: EnumProperty(name="Mode", items=_FIT_ENUM, default="STRAIN")
    apply_chord_clearance: BoolProperty(name="Apply Chord Clearance", default=False)

    def execute(self, context):
        obj, body, _arm = _active_mesh_and_body(card_scene.launch_layer(context))
        if obj is None:
            self.report({"WARNING"}, rpt_(_MSG_NO_GARMENT))
            return {"CANCELLED"}
        try:
            res = gtex.run_garment_fit_map(obj, {"mode": self.mode, "apply_chord_clearance": self.apply_chord_clearance}, body_obj=body)
        except (RefusalError, ValueError, RuntimeError, OSError) as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        self.report({"INFO"}, rpt_(_MSG_RPT_FIT, mode=res["mode"], attr=res["attribute"], clips=res["penetrating_vertices"]))
        return {"FINISHED"}


class ANGELO_OT_char_studio_pick_portrait(bpy.types.Operator):
    """Pick 1-5 frontal and profile portrait photos for Realistic Human Head & PBR Skin Bake"""

    bl_idname = "angelo.char_studio_pick_portrait"
    bl_label = "Pick Portrait Photos"
    bl_description = "Choose 1-5 frontal and side/profile portrait photos for GNM Portrait Head & Skin PBR Bake"
    bl_options = {"INTERNAL"}

    directory: StringProperty(subtype="DIR_PATH", options={"SKIP_SAVE"})
    filepath: StringProperty(subtype="FILE_PATH", options={"SKIP_SAVE"})
    files: CollectionProperty(type=bpy.types.OperatorFileListElement, options={"SKIP_SAVE"})
    filter_glob: StringProperty(
        default="*.png;*.jpg;*.jpeg;*.webp;*.tif;*.tiff;*.bmp",
        options={"HIDDEN", "SKIP_SAVE"},
    )

    def invoke(self, context, _event):
        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}

    def execute(self, _context):
        picked = []
        if self.files and self.directory:
            for item in self.files:
                if item.name:
                    picked.append(os.path.join(self.directory, item.name))
        if not picked and self.filepath:
            picked.append(self.filepath)
        if not picked:
            return {"CANCELLED"}
        card = _active_char_studio_card()
        if card is not None and hasattr(card, "add_gnm_portrait_photos"):
            card.add_gnm_portrait_photos(picked[:5])
            card_host.refresh(card_mod.KIND)
        return {"FINISHED"}


CLASSES = (
    ANGELO_OT_char_studio_card, ANGELO_OT_char_studio_pick_portrait, ANGELO_OT_char_measure, ANGELO_OT_char_frame_preset,
    ANGELO_OT_char_proportion_sculpt, ANGELO_OT_char_extremity_detail, ANGELO_OT_char_skin_reduce,
    ANGELO_OT_garment_textile_bake, ANGELO_OT_garment_fit_map,
)


def register():
    from .studios.foot_contact import ui as fc_ui
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    fc_ui.register()
    chat_destinations.register(chat_destinations.Feature(
        "char_studio", TITLE, WHY, glyph=GLYPH, order=66,
        operator="angelo.char_studio_card", owner="char_studio_ui", opens="card",
        keywords=("character", "anthropometric", "tape", "proportion", "pinning", "foot", "plantar", "toe splay", "foot contact", "nail",  # i18n: English search keywords
                  "skin", "weights", "4-bone", "textile", "weave", "knit", "lace", "hosiery", "fit map",  # i18n: English search keywords
                  "human head", "realistic face", "openxr", "arkit", "blendshapes", "neck stitch",  # i18n: English search keywords
                  "portrait", "photo to head", "skin pbr", "millimeter", "sliders", "facial hair",  # i18n: English search keywords
                  "beard", "mustache", "stubble", "eyebrows", "eyelashes", "snaphead",  # i18n: English search keywords
                  "cornea", "eye", "iris", "caustics", "eyeshine", "tapetum", "slit pupil",  # i18n: English search keywords
                  "body fat", "coupled recipe", "cross section", "multi tier skirt", "costume trim", "ribbon bow", "epaulette", "skirt bones",  # i18n: English search keywords
                  "gnm body", "full body", "green man", "tongue"),  # i18n: English search keywords
    ))


def unregister():
    from .studios.foot_contact import ui as fc_ui
    _LAST_MEASURE.clear()
    chat_destinations.unregister("char_studio")
    if card_host.is_active(card_mod.KIND):
        card_host.close("done")
    card_host.withdraw(card_mod.KIND)
    fc_ui.unregister()
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
