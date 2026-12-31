# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Undoable Blender operators & procedural dispatchers for Angelo v4.1.0 Parametric Character tracks."""

import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, FloatVectorProperty, IntProperty, StringProperty

from ... import card_scene
from ...cloth_refit_ops import check_readable_meshes, check_writable_targets
from ...display_text import error_message
from ...ui_text import plural_, rpt_
from .spec import (
    COSTUME_TRIM_KINDS,
    FACE_CURVE_PRESETS,
    PUPIL_SHAPES,
    SECONDARY_CHAIN_LAYOUTS,
    SECONDARY_SPRING_PRESET_NAMES,
    TIER_PRESETS,
    TRIM_ANCHOR_ZONES,
)

_ENUM_TIERS = [(k, k.replace("_", " ").title(), "") for k in TIER_PRESETS if k != "NONE"]  # i18n: dynamic preset enum
_ENUM_TRIMS = [(k, k.replace("_", " ").title(), "") for k in COSTUME_TRIM_KINDS]  # i18n: dynamic trim enum
_ENUM_ZONES = [(k, k.replace("_", " ").title(), "") for k in TRIM_ANCHOR_ZONES]  # i18n: dynamic zone enum
_ENUM_LAYOUTS = [(k, k.replace("_", " ").title(), "") for k in SECONDARY_CHAIN_LAYOUTS]  # i18n: dynamic layout enum
_ENUM_SPRINGS = [(k, k.replace("_", " ").title(), "") for k in SECONDARY_SPRING_PRESET_NAMES]  # i18n: dynamic spring enum
_ENUM_FACE_CURVES = [(k, k.replace("_", " ").title(), "") for k in FACE_CURVE_PRESETS]  # i18n: dynamic preset enum
_ENUM_PUPILS = [(k, k.replace("_", " ").title(), "") for k in PUPIL_SHAPES]  # i18n: dynamic pupil enum


class ANGELO_OT_char_coupled_recipe(bpy.types.Operator):
    """Apply live coupled body_fat / skirt / hair proportion cascade across bound garments, trims & rig."""

    bl_idname = "angelo.char_coupled_recipe"
    bl_label = "Apply Coupled Character Recipe"
    bl_options = {"REGISTER", "UNDO"}

    body_name: StringProperty(name="Body Object", default="")
    hair_name: StringProperty(name="Hair Object", default="")
    body_fat: FloatProperty(name="Body Fat", default=0.0, min=-1.0, max=1.0)
    skirt_length_scale: FloatProperty(name="Skirt Length", default=1.0, min=0.5, max=1.6)
    hair_length_scale: FloatProperty(name="Hair Length", default=1.0, min=0.35, max=2.0)
    hair_hue_shift: FloatProperty(name="Hair Hue Shift", default=0.0, min=-0.5, max=0.5)
    cascade_armature: BoolProperty(name="Cascade Armature", default=False)

    def execute(self, context):
        from ... import char_studio_ops as cs_ops

        scope = card_scene.resolve(context)
        scene = scope.scene
        body = scene.objects.get(self.body_name) if self.body_name else scope.active()
        if body is None or body.type != "MESH":
            self.report({"ERROR"}, rpt_("Select a character body mesh first"))
            return {"CANCELLED"}
        hair = scene.objects.get(self.hair_name) if self.hair_name else None
        try:
            res = cs_ops.run_char_proportion_sculpt(
                body,
                {
                    "body_fat": float(self.body_fat),
                    "skirt_length_scale": float(self.skirt_length_scale),
                    "hair_length_scale": float(self.hair_length_scale),
                    "hair_hue_shift": float(self.hair_hue_shift),
                    "cascade_armature": bool(self.cascade_armature),
                    "save_recipe": True,
                },
                scene=scene,
                hair_obj=hair,
            )
            casc = res.get("coupled_cascade") or {}
            g_n = len(casc.get("garments_cascaded") or ())
            t_n = len(casc.get("trims_cascaded") or ())
            self.report(
                {"INFO"},
                rpt_("Updated {name}: cascaded {g} garments, {t} anchored trims", name=body.name, g=g_n, t=t_n),
            )
            return {"FINISHED"}
        except Exception as err:
            self.report({"ERROR"}, error_message(err))
            return {"CANCELLED"}


class ANGELO_OT_anime_face_curves(bpy.types.Operator):
    """Build art-traced 2D parametric anime face curves & stylized idol pupils anchored to the active head."""

    bl_idname = "angelo.anime_face_curves"
    bl_label = "Apply Parametric Face Curves & Pupils"
    bl_options = {"REGISTER", "UNDO"}

    head_name: StringProperty(name="Head Object", default="")
    name_prefix: StringProperty(name="Eye Kit Name", default="Anime_FaceKit")
    face_curve_preset: EnumProperty(name="Face Curve Preset", items=_ENUM_FACE_CURVES, default="IDOL_STAR")
    pupil_shape: EnumProperty(name="Pupil Shape", items=_ENUM_PUPILS, default="STAR")
    eye_scale: FloatProperty(name="Eye Scale", default=1.0, min=0.6, max=1.5)

    def execute(self, context):
        from ... import anime_char_eyes as eye_mod
        from ...anime_char_spec import ANIME_EYE_KIT_SCHEMA

        scope = card_scene.resolve(context)
        scene = scope.scene
        head = scene.objects.get(self.head_name) if self.head_name else scope.active()
        if head is None or head.type != "MESH":
            self.report({"ERROR"}, rpt_("Select an anime character head mesh first"))
            return {"CANCELLED"}
        try:
            check_readable_meshes([head])
            props = ANIME_EYE_KIT_SCHEMA.get("properties") or {}
            params = {k: v.get("default") for k, v in props.items() if isinstance(v, dict) and "default" in v}
            params.update({
                "name_prefix": self.name_prefix or "Anime_FaceKit",
                "face_curve_preset": self.face_curve_preset,
                "pupil_shape": self.pupil_shape,
                "eye_scale": float(self.eye_scale),
            })

            class _DirectCtx:
                def track_id(self, datablock):
                    return datablock

            kit_obj, _mats = eye_mod.create_anime_eye_kit(_DirectCtx(), head, params)
            if kit_obj.name not in scene.collection.objects:
                scene.collection.objects.link(kit_obj)
            if scope.view_layer() is not None:
                scope.view_layer().update()
            self.report(
                {"INFO"},
                rpt_(
                    "Built {name} ({c} curves, {p} pupils)",
                    name=kit_obj.name,
                    c=int(kit_obj.get("angelo_face_curves_count", 0)),
                    p=str(kit_obj.get("angelo_pupil_shape", self.pupil_shape)),
                ),
            )
            return {"FINISHED"}
        except Exception as err:
            self.report({"ERROR"}, error_message(err))
            return {"CANCELLED"}


class ANGELO_OT_garment_multitier_skirt(bpy.types.Operator):
    """Build a crossing-free coaxial multi-tier pleated bell skirt fitted to the selected body mesh."""

    bl_idname = "angelo.garment_multitier_skirt"
    bl_label = "Build Multi-Tier Pleated Skirt"
    bl_options = {"REGISTER", "UNDO"}

    body_name: StringProperty(name="Body Object", default="")
    tier_preset: EnumProperty(name="Tier Preset", items=_ENUM_TIERS, default="IDOL_4_TIER")
    pleat_count: IntProperty(name="Pleats", default=12, min=4, max=32)
    tier_radial_gap_mm: FloatProperty(name="Tier Gap (mm)", default=8.0, min=3.0, max=25.0)
    base_length_mm: FloatProperty(name="Base Length (mm)", default=340.0, min=100.0, max=900.0)

    def execute(self, context):
        from . import multitier_skirt

        scope = card_scene.resolve(context)
        scene = scope.scene
        body = scene.objects.get(self.body_name) if self.body_name else scope.active()
        if body is None or body.type != "MESH":
            self.report({"ERROR"}, rpt_("Select an avatar body mesh first"))
            return {"CANCELLED"}
        try:
            obj, info = multitier_skirt.build_multitier_skirt_object(
                body, scene,
                tier_preset=self.tier_preset,
                pleat_count=int(self.pleat_count),
                tier_radial_gap_mm=float(self.tier_radial_gap_mm),
                base_length_mm=float(self.base_length_mm),
            )
            vl = scope.view_layer()
            if vl is not None:
                vl.objects.active = obj
                vl.update()
            self.report(
                {"INFO"},
                rpt_(
                    "Built {name} ({tiers} tiers, {gap:.1f} mm min gap)",
                    name=obj.name, tiers=info["tier_count"], gap=info["min_inter_tier_gap_mm"],
                ),
            )
            return {"FINISHED"}
        except Exception as err:
            self.report({"ERROR"}, error_message(err))
            return {"CANCELLED"}


class ANGELO_OT_garment_costume_trim(bpy.types.Operator):
    """Add or remove barycentric-Darboux-anchored procedural costume haberdashery trims."""

    bl_idname = "angelo.garment_costume_trim"
    bl_label = "Add Costume Haberdashery Trim"
    bl_options = {"REGISTER", "UNDO"}

    target_name: StringProperty(name="Host Mesh", default="")
    trim_kind: EnumProperty(name="Trim Kind", items=_ENUM_TRIMS, default="RIBBON_BOW")
    trim_zone: EnumProperty(name="Anchor Zone", items=_ENUM_ZONES, default="CHEST_CENTER")
    trim_scale: FloatProperty(name="Scale", default=1.0, min=0.25, max=3.0)
    trim_count: IntProperty(name="Count", default=3, min=1, max=12)
    mirror_x: BoolProperty(name="Mirror L/R", default=True)
    custom_point: FloatVectorProperty(name="Custom Point (m)", size=3, default=(0.0, -0.12, 1.25))
    trim_color: FloatVectorProperty(name="Primary Color", size=4, subtype="COLOR", default=(0.90, 0.24, 0.52, 1.0), min=0.0, max=1.0)
    trim_secondary_color: FloatVectorProperty(name="Accent Color", size=4, subtype="COLOR", default=(0.96, 0.80, 0.28, 1.0), min=0.0, max=1.0)
    remove: BoolProperty(name="Remove Trims", default=False)

    def execute(self, context):
        from . import costume_trims

        scope = card_scene.resolve(context)
        scene = scope.scene
        host = scene.objects.get(self.target_name) if self.target_name else scope.active()
        if host is None or host.type != "MESH":
            self.report({"ERROR"}, rpt_("Select a character or garment mesh first"))
            return {"CANCELLED"}
        try:
            if self.remove:
                res = costume_trims.remove_costume_trims(host, scene=scene)
                self.report({"INFO"}, rpt_("Removed {n} trims from {name}", n=res["removed_count"], name=host.name))
            else:
                cp = tuple(float(x) for x in self.custom_point) if self.trim_zone == "CUSTOM_POINT" else None
                _objs, res = costume_trims.add_costume_trim_to_host(
                    host, scene,
                    trim_kind=self.trim_kind, trim_zone=self.trim_zone,
                    trim_scale=float(self.trim_scale), trim_count=int(self.trim_count),
                    trim_color=tuple(self.trim_color), trim_secondary_color=tuple(self.trim_secondary_color),
                    mirror_x=bool(self.mirror_x), custom_point=cp,
                )
                self.report({"INFO"}, plural_(int(res["trim_count"]), "Anchored {n} {kind} trim on {name}", "Anchored {n} {kind} trims on {name}", n=res["trim_count"], kind=res["trim_kind"], name=host.name))
            return {"FINISHED"}
        except Exception as err:
            self.report({"ERROR"}, error_message(err))
            return {"CANCELLED"}


class ANGELO_OT_rig_secondary_chains(bpy.types.Operator):
    """Build or remove radial skirt, coat-tail, ribbon & ponytail secondary spring-bone chains + colliders."""

    bl_idname = "angelo.rig_secondary_chains"
    bl_label = "Build Secondary Spring Chains"
    bl_options = {"REGISTER", "UNDO"}

    target_name: StringProperty(name="Garment / Hair Mesh", default="")
    armature_name: StringProperty(name="Armature", default="")
    body_name: StringProperty(name="Body Mesh", default="")
    parent_bone: StringProperty(name="Parent Bone", default="")
    chain_layout: EnumProperty(name="Chain Layout", items=_ENUM_LAYOUTS, default="AUTO")
    chain_count: IntProperty(name="Chains", default=8, min=1, max=16)
    segments_per_chain: IntProperty(name="Segments", default=4, min=2, max=8)
    spring_preset: EnumProperty(name="Spring Feel", items=_ENUM_SPRINGS, default="BOUNCY_IDOL")
    add_colliders: BoolProperty(name="Add Body Colliders", default=True)
    remove: BoolProperty(name="Remove Chains", default=False)
    remove_all: BoolProperty(name="Remove All Secondary", default=False)

    def execute(self, context):
        from ...cloth_refit_weights import find_body_armature
        from . import secondary_chains

        scope = card_scene.resolve(context)
        scene = scope.scene
        if self.target_name:
            tgt = scene.objects.get(self.target_name)
            if tgt is None:
                self.report({"ERROR"}, rpt_("Target mesh '{name}' not found", name=self.target_name))
                return {"CANCELLED"}
        else:
            tgt = scope.active()
        arm = scene.objects.get(self.armature_name) if self.armature_name else None
        body = scene.objects.get(self.body_name) if self.body_name else None
        if arm is None and tgt is not None:
            arm = tgt if tgt.type == "ARMATURE" else find_body_armature(tgt)
        if arm is None and body is not None:
            arm = find_body_armature(body)
        try:
            if self.remove:
                mesh_arg = tgt if (tgt is not None and tgt.type == "MESH") else None
                res = secondary_chains.remove_secondary_bone_chains(
                    arm, target_mesh=mesh_arg, scene=scene, view_layer=scope.view_layer(),
                    remove_all=bool(self.remove_all),
                )
                self.report({"INFO"}, rpt_("Removed {n} secondary bones", n=res["removed_bones"]))
            else:
                if tgt is None or tgt.type != "MESH":
                    self.report({"ERROR"}, rpt_("Select a skirt, ribbon, or hair mesh first"))
                    return {"CANCELLED"}
                res = secondary_chains.build_secondary_bone_chains(
                    tgt, arm, scene, body_obj=body,
                    chain_layout=self.chain_layout,
                    chain_count=int(self.chain_count),
                    segments_per_chain=int(self.segments_per_chain),
                    spring_preset=self.spring_preset,
                    add_colliders=bool(self.add_colliders),
                    parent_bone=self.parent_bone,
                    view_layer=scope.view_layer(),
                )
                self.report(
                    {"INFO"},
                    rpt_(
                        "Built {c} chains ({b} bones, {col} colliders) on {name}",
                        c=res["chain_count"], b=res["bone_count"], col=res["collider_count"], name=res["armature"],
                    ),
                )
            return {"FINISHED"}
        except Exception as err:
            self.report({"ERROR"}, error_message(err))
            return {"CANCELLED"}


def dispatch_procedural_parametric_op(context, stage_scene, obj, body, op, params):
    """Staged kernel dispatch for MULTI_TIER_SKIRT / COSTUME_TRIM_ADD / COSTUME_TRIM_REMOVE."""
    from ...refusal_codes import RefusalError
    if op == "MULTI_TIER_SKIRT":
        if body is None or body == obj:
            raise RefusalError("MULTI_TIER_SKIRT requires a distinct body_object", code="VALIDATION")
        from .multitier_skirt import build_multitier_skirt_object
        _sk, res = build_multitier_skirt_object(
            body, stage_scene, target_obj=obj,
            tier_preset=params.get("tier_preset", "IDOL_4_TIER"),
            tier_count=params.get("tier_count"),
            pleat_count=params.get("pleat_count", 12),
            pleat_style=params.get("pleat_style", "KNIFE"),
            pleat_depth_ratio=params.get("pleat_depth_ratio"),
            tier_radial_gap_mm=params.get("tier_radial_gap_mm", 8.0),
            base_length_mm=params.get("panel_length_mm", 340.0),
            ease_mm=12.0 if params.get("offset_mm") is None else float(params["offset_mm"]),
            tier_colors=params.get("tier_colors") or None,
            context=context,
        )
        res.pop("object", None)
        return res
    if op == "COSTUME_TRIM_ADD":
        from ...program_names import name_created
        from .costume_trims import add_costume_trim_to_host
        created_trims, res = add_costume_trim_to_host(
            obj, stage_scene,
            trim_kind=params.get("trim_kind", "RIBBON_BOW"),
            trim_zone=params.get("trim_zone", "CHEST_CENTER"),
            trim_scale=params.get("trim_scale", 1.0),
            trim_count=params.get("trim_count", 3),
            trim_color=params.get("trim_color", [0.90, 0.24, 0.52, 1.0]),
            trim_secondary_color=params.get("trim_secondary_color", [0.96, 0.80, 0.28, 1.0]),
            mirror_x=bool(params.get("mirror_x", True)),
            custom_point=params.get("custom_point"),
            context=context,
        )
        raw_alias = params.get("alias")
        committed_trims, bound_aliases = [], []
        for idx, t_o in enumerate(created_trims):
            al = (raw_alias if idx == 0 else f"{raw_alias}_{idx + 1}") if raw_alias else None
            context.add_object(t_o, al)
            if al:
                bound_aliases.append("$" + al)
            committed_trims.append(name_created(context, t_o, t_o.name, ("$" + al) if al else None, bpy.data.objects.get, requested=False))
        res["created_trims"] = committed_trims
        if bound_aliases:
            res["alias"] = bound_aliases[0]
            res["aliases"] = bound_aliases
        return res

    # COSTUME_TRIM_REMOVE: safely remove staged-in-program trims directly AND record live victims for journaled unlink!
    from . import anchors as _bary
    from .costume_trims import find_owned_costume_trims
    h_name = _bary.resolve_live_name(context, obj)
    removed_names = []
    # 1) Remove any trims added earlier in this same staged program cleanly from stage_scene + new_objects.
    new_objs = getattr(context, "new_objects", None)
    if new_objs is not None:
        staged_owned = find_owned_costume_trims(obj, stage_scene, host_name=h_name)
        for cand, _m in staged_owned:
            if cand in new_objs:
                removed_names.append(cand.name)
                try:
                    new_objs.remove(cand)
                except ValueError:
                    pass
                mesh = cand.data
                bpy.data.objects.remove(cand, do_unlink=True)
                if mesh is not None and mesh.users == 0:
                    bpy.data.meshes.remove(mesh)
    # 2) Identify exact live victims on live_scene and schedule rollback-safe collection unlink on commit.
    live_scene = getattr(context, "live_scene", None)
    live_victims = []
    if live_scene is not None:
        live_host = live_scene.objects.get(h_name) or obj
        for cand, _m in find_owned_costume_trims(live_host, live_scene, host_name=h_name):
            live_victims.append(cand.name)
            removed_names.append(cand.name)
    if live_victims and isinstance(getattr(context, "extras", None), dict):
        context.extras.setdefault("v410_trim_removals", []).append({
            "host_name": h_name,
            "victim_names": live_victims,
        })
    return {
        "host_object": h_name,
        "removed": removed_names,
        "removed_count": len(removed_names),
        "deferred": bool(live_victims),
    }


def execute_direct_procedural_parametric_op(op, obj, body, scene, operator):
    """Exhaustive direct-operator dispatch for ``ANGELO_OT_garment_procedural_shell``."""
    from . import costume_trims, multitier_skirt

    if op == "COSTUME_TRIM_INSPECT":
        check_readable_meshes([obj])
        return costume_trims.inspect_costume_trims(obj, scene=scene)
    if op == "COSTUME_TRIM_REMOVE":
        check_writable_targets([obj])
        return costume_trims.remove_costume_trims(obj, scene=scene)
    if op == "COSTUME_TRIM_ADD":
        check_readable_meshes([obj])
        _objs, res = costume_trims.add_costume_trim_to_host(obj, scene)
        return res
    # MULTI_TIER_SKIRT
    if body is None or body == obj:
        raise ValueError("MULTI_TIER_SKIRT requires selecting both a body mesh and a destination garment mesh")
    check_writable_targets([obj])
    check_readable_meshes([body])
    _sk, res = multitier_skirt.build_multitier_skirt_object(
        body, scene, target_obj=obj, base_length_mm=float(getattr(operator, "panel_length_mm", 340.0)),
    )
    return res


_CLASSES = (
    ANGELO_OT_char_coupled_recipe,
    ANGELO_OT_anime_face_curves,
    ANGELO_OT_garment_multitier_skirt,
    ANGELO_OT_garment_costume_trim,
    ANGELO_OT_rig_secondary_chains,
)


def register():
    for cls in _CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(_CLASSES):
        bpy.utils.unregister_class(cls)
