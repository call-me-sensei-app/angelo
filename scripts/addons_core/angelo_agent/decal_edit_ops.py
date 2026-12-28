# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Typed synchronous edit, inspect and quick-switch operators for decals (``angelo.decal_edit``,
``angelo.decal_inspect``, ``angelo.decal_switch_conform``).

Lets coding agents and scripts modify any decal setting (projection, angle, crease, fade, roughness,
normal_strength, opacity, finish, material, offset, follow) and inspect fresh measured facts/checks in
one synchronous transactional call — zero raw ``bpy`` property writes and zero timer waits.
"""

import json

import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, StringProperty

from . import (decal, decal_images, decal_journal, decal_material, decal_ops, decal_props, decal_spec, decal_verify,
               wrapped_op_budget)
from .ui_text import iface_, n_

NEEDS_DECAL = n_("Select a decal object in Object Mode")
KEPT_AS_THEY_WERE = n_("Kept as they were (their pictures or materials can't be used now): {names}")


def _measure(host, decals):
    graph = bpy.context.evaluated_depsgraph_get()
    return {"host": decal_verify.host_facts(host), "decals": [decal_verify.decal_facts(obj, graph) for obj in decals]}


def run(host, parameters, facing=None):
    """Place what ``parameters`` (the operator's, as plain values) describe on ``host``; returns (decals, checks,
    reasons for copies that found no surface)."""
    material = parameters.get("material") or ""
    if material:
        decal_material.material_named(material)
    with decal_images.transaction():
        spec = decal_spec.validate(decal_ops.to_spec(parameters), own=decal_images.own_item)
        spec["facing"] = tuple(facing) if facing is not None and spec["at"] is not None else None
        declaration = decal_ops.WRAPPED_OPS[0]
        if declaration["input_bound"]:
            triangles = decal.triangle_count(host)
            wrapped_op_budget.admit(declaration, decal_ops.measured(decal_spec.copies(spec), triangles), parameters)
        before = {"host": decal_verify.host_facts(host), "decals": []}
        made = decal.place(host, spec)
        if not any(obj is not None for obj, _reason in made):
            raise decal_spec.Refused("no decal found a surface: %s" % made[0][1] if made else "no decal was asked for")
    decals = [obj for obj, _ in made if obj is not None]
    after = _measure(host, decals)
    checks = decal_ops.placement_checks(parameters, before, after)
    for obj, facts in zip(decals, after["decals"]):
        obj.angelo_decal.facts = json.dumps({"facts": facts, "checks": decal_ops.decal_checks(facts)},
                                            sort_keys=True)
    return decals, checks, [reason for _, reason in made if reason]


def edit_decal(obj, **changes):
    """Synchronously apply validated ``changes`` to decal ``obj``, refit & refresh facts; returns ``(facts, checks)``.

    Every change is validated before mutating ``obj``; a refusal leaves ``obj`` untouched.
    """
    if obj is None or obj.type != 'MESH' or not getattr(obj, "angelo_decal", None) or not obj.angelo_decal.is_decal:
        raise decal_spec.Refused("target is not a decal object")
    if not decal_props.editable(obj):
        raise decal_spec.Refused("%s is linked from a library and cannot be edited" % obj.name)
    if obj.mode != 'OBJECT':
        raise decal_spec.Refused("%s must be in Object Mode to edit" % obj.name)

    settings = obj.angelo_decal
    item = decal_images.item_of(obj)
    if item is None:
        raise decal_spec.Refused("%s has no valid decal item" % obj.name)

    proj = str(changes.get("projection") or settings.projection or "PLANAR").upper()
    if proj not in decal_spec.PROJECTIONS:
        raise decal_spec.Refused("projection must be one of %s" % ", ".join(decal_spec.PROJECTIONS))
    if "angle" in changes and changes["angle"] is not None:
        angle = float(changes["angle"])
    elif "projection" in changes and proj != settings.projection:
        angle = 175.0 if (proj == "CONFORM" and abs(settings.angle - 80.0) < 1e-3) else (
            80.0 if (proj == "PLANAR" and settings.angle > 89.9) else float(settings.angle))
    else:
        angle = float(settings.angle)
    max_ang = 180.0 if proj == "CONFORM" else 89.9
    if not (1.0 <= angle <= max_ang):
        raise decal_spec.Refused("angle must be between 1 and %g degrees for %s" % (max_ang, proj))

    crease = float(changes["crease"]) if changes.get("crease") is not None else float(settings.crease)
    if not (0.0 <= crease <= 180.0):
        raise decal_spec.Refused("crease must be between 0 and 180 degrees")

    fade = float(changes["fade"]) if changes.get("fade") is not None else float(settings.fade)
    if not (0.0 <= fade <= angle):
        raise decal_spec.Refused("fade must be between 0 and %g degrees (active angle limit)" % angle)

    finish = str(changes["finish"]).upper() if changes.get("finish") else settings.finish
    if finish not in decal_spec.FINISHES:
        raise decal_spec.Refused("finish must be one of %s" % ", ".join(decal_spec.FINISHES))

    opacity = float(changes["opacity"]) if changes.get("opacity") is not None else float(settings.opacity)
    if not (0.0 <= opacity <= 1.0):
        raise decal_spec.Refused("opacity must be between 0 and 1")

    offset = float(changes["offset"]) if changes.get("offset") is not None else float(settings.offset)
    if not (1e-6 <= offset <= 10.0):
        raise decal_spec.Refused("offset must be between 1e-6 and 10 metres")

    rough = changes.get("roughness")
    if rough is not None:
        rough = float(rough)
        if not (0.0 <= rough <= 1.0):
            raise decal_spec.Refused("roughness must be between 0 and 1")
        if not (item.kind == "IMAGE" and finish == "OWN"):
            raise decal_spec.Refused("roughness applies to image decals with finish='OWN' only; set finish='OWN'")

    nstr = changes.get("normal_strength")
    if nstr is not None:
        nstr = float(nstr)
        if not (0.0 <= nstr <= 10.0):
            raise decal_spec.Refused("normal_strength must be between 0 and 10")
        if item.kind != "NORMAL":
            raise decal_spec.Refused("normal_strength applies to relief/normal decals only")

    material = changes.get("material")
    if material is not None and material != "":
        if item.kind != "MATERIAL":
            raise decal_spec.Refused("material applies to material decals only")
        decal_material.material_named(material)

    geo_keys = {"projection", "angle", "crease", "fade", "finish", "material", "offset"}
    need_refit = any(k in changes and changes[k] is not None for k in geo_keys)
    need_look = any(k in changes and changes[k] is not None for k in ("roughness", "normal_strength"))

    # Snapshot RNA settings, SOURCE link, and pending dirty state so any refusal restores obj atomically.
    kept = (settings.projection, settings.angle, settings.crease, settings.fade, settings.finish,
            settings.opacity, settings.offset, settings.roughness, settings.normal_strength,
            settings.material, settings.follow)
    src_key = decal_material.SOURCE
    kept_src = obj[src_key].to_dict() if hasattr(obj.get(src_key), "to_dict") else None
    was_dirty = obj.session_uid in decal_props._dirty_decals

    try:
        with decal_images.transaction():
            settings.projection = proj
            settings.angle = angle
            settings.crease = crease
            settings.fade = fade
            settings.finish = finish
            settings.opacity = opacity
            settings.offset = offset
            if rough is not None:
                settings.roughness = rough
            if nstr is not None:
                settings.normal_strength = nstr
            if material is not None:
                settings.material = material
                decal_material.bind_source(obj, material)
            if changes.get("follow") is not None:
                settings.follow = bool(changes["follow"])
            patch = None
            if need_refit:
                decal_props._dirty_decals.discard(obj.session_uid)
                patch = decal_props.refit(obj, refresh_facts=False)
            elif need_look and settings.host is not None and len(obj.data.polygons):
                wanted = decal._wanted_materials(obj, settings.host, item)
                if [m for m in obj.data.materials] != wanted:
                    if obj.data.users > 1:
                        decal_journal.own_mesh(obj)
                    decal._assign_materials(obj, wanted)
                obj.update_tag(refresh={'OBJECT'})
            else:
                obj.update_tag(refresh={'OBJECT'})
    except Exception:
        (settings.projection, settings.angle, settings.crease, settings.fade, settings.finish,
         settings.opacity, settings.offset, settings.roughness, settings.normal_strength,
         settings.material, settings.follow) = kept
        if kept_src is not None:
            obj[src_key] = kept_src
        else:
            obj.pop(src_key, None)
        if was_dirty:
            decal_props._dirty_decals.add(obj.session_uid)
        else:
            decal_props._dirty_decals.discard(obj.session_uid)
        raise

    facts = decal_verify.decal_facts(obj, patch=patch, _flush=not need_refit)
    checks = decal_ops.decal_checks(facts)
    settings.facts = json.dumps({"facts": facts, "checks": checks}, sort_keys=True)
    return facts, checks


def inspect_decal(obj):
    """Flush pending refits for ``obj`` and return ``{"facts": ..., "checks": ...}`` synchronously."""
    if obj is None or obj.type != 'MESH' or not getattr(obj, "angelo_decal", None) or not obj.angelo_decal.is_decal:
        raise decal_spec.Refused("target is not a decal object")
    facts = decal_verify.decal_facts(obj)
    checks = decal_ops.decal_checks(facts)
    obj.angelo_decal.facts = json.dumps({"facts": facts, "checks": checks}, sort_keys=True)
    return {"facts": facts, "checks": checks}


def _target_decal(context):
    """Decal targeted by an operator (honors pinned Properties context.object with active_object fallback)."""
    return getattr(context, "object", None) or getattr(context, "active_object", None)


class ANGELO_OT_decal_edit(bpy.types.Operator):
    bl_idname = "angelo.decal_edit"
    bl_label = "Edit Decal"
    bl_description = "Edit decal projection, wrap angle, crease stop, facing fade and look controls synchronously"
    bl_options = {"REGISTER", "UNDO"}

    projection: EnumProperty(
        name="Projection",
        items=(
            ('KEEP', "Keep", "Keep current projection"),
            ('PLANAR', "Planar", "Box projection onto flat or gently curved surfaces (up to 89.9°)"),
            ('CONFORM', "Conform Wrap", "Isometric surface unfolding for pipes, bottles, corrugated sheets and limbs (up to 180°)"),
        ),
        default='KEEP',
    )
    angle: FloatProperty(name="Wrap Angle", min=0.0, max=180.0, default=0.0, precision=1, step=100,
                         description="0 keeps current angle")
    crease: FloatProperty(name="Crease Stop", min=-1.0, max=180.0, default=-1.0, precision=1, step=100,
                          description="-1 keeps current crease stop")
    fade: FloatProperty(name="Facing Fade", min=-1.0, max=180.0, default=-1.0, precision=1, step=100,
                        description="-1 keeps current facing fade")
    finish: EnumProperty(
        name="Finish",
        items=(('KEEP', "Keep", "Keep current finish"), ('HOST', "Host's Finish", ""), ('OWN', "Own Finish", "")),
        default='KEEP',
    )
    opacity: FloatProperty(name="Opacity", min=-1.0, max=1.0, default=-1.0,
                           description="-1 keeps current opacity")
    roughness: FloatProperty(name="Roughness", min=-1.0, max=1.0, default=-1.0,
                             description="-1 keeps current roughness (OWN finish image decals only)")
    normal_strength: FloatProperty(name="Normal Strength", min=-1.0, max=10.0, default=-1.0,
                                   description="-1 keeps current normal strength (NORMAL relief decals only)")
    offset: FloatProperty(name="Lift", min=0.0, max=10.0, default=0.0,
                          description="0 keeps current lift")
    material: StringProperty(name="Material", default="",
                             description="Material decals: new material name (empty keeps current)")
    set_follow: BoolProperty(name="Change Follow", default=False)
    follow: BoolProperty(name="Follow", default=True)

    @classmethod
    def poll(cls, context):
        obj = _target_decal(context)
        return context.mode == "OBJECT" and obj is not None and obj.type == "MESH" and obj.angelo_decal.is_decal

    def execute(self, context):
        obj = _target_decal(context)
        changes = {}
        if self.projection != 'KEEP':
            changes["projection"] = self.projection
        if self.angle > 0.0:
            changes["angle"] = self.angle
        if self.crease >= 0.0:
            changes["crease"] = self.crease
        if self.fade >= 0.0:
            changes["fade"] = self.fade
        if self.finish != 'KEEP':
            changes["finish"] = self.finish
        if self.opacity >= 0.0:
            changes["opacity"] = self.opacity
        if self.roughness >= 0.0:
            changes["roughness"] = self.roughness
        if self.normal_strength >= 0.0:
            changes["normal_strength"] = self.normal_strength
        if self.offset > 0.0:
            changes["offset"] = self.offset
        if self.material:
            changes["material"] = self.material
        if self.set_follow:
            changes["follow"] = self.follow
        try:
            edit_decal(obj, **changes)
        except decal_spec.Refused as error:
            self.report({"ERROR"}, decal_spec.shown_text(error))
            return {"CANCELLED"}
        return {"FINISHED"}


class ANGELO_OT_decal_inspect(bpy.types.Operator):
    bl_idname = "angelo.decal_inspect"
    bl_label = "Inspect Decal"
    bl_description = "Flush pending refits and refresh measured facts, stretch and checks on the active decal"
    bl_options = {"REGISTER"}

    @classmethod
    def poll(cls, context):
        obj = _target_decal(context)
        return context.mode == "OBJECT" and obj is not None and obj.type == "MESH" and obj.angelo_decal.is_decal

    def execute(self, context):
        try:
            inspect_decal(_target_decal(context))
        except decal_spec.Refused as error:
            self.report({"ERROR"}, decal_spec.shown_text(error))
            return {"CANCELLED"}
        return {"FINISHED"}


class ANGELO_OT_decal_switch_conform(bpy.types.Operator):
    bl_idname = "angelo.decal_switch_conform"
    bl_label = "Switch to Conform Wrap"
    bl_description = "Switch this decal to Conform Wrap to unfold across curved surfaces without stretching"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        obj = _target_decal(context)
        return (context.mode == "OBJECT" and obj is not None and obj.type == "MESH"
                and obj.angelo_decal.is_decal and decal_props.editable(obj))

    def execute(self, context):
        obj = _target_decal(context)
        try:
            edit_decal(obj, projection="CONFORM", angle=175.0)
        except decal_spec.Refused as error:
            self.report({"ERROR"}, decal_spec.shown_text(error))
            return {"CANCELLED"}
        return {"FINISHED"}


class ANGELO_OT_decal_project_again(bpy.types.Operator):
    bl_idname = "angelo.decal_project_again"
    bl_label = "Project Decals Again"
    bl_description = ("Conform the selected decals to their hosts again and take up changes to the hosts' "
                      "materials")
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return any(obj.angelo_decal.is_decal for obj in context.selected_objects)

    def execute(self, context):
        """Rebuild the chosen decals and every decal sharing their hosts' materials from the hosts' current materials."""
        chosen = [obj for obj in context.selected_objects if obj.angelo_decal.is_decal]
        hosts = {obj.angelo_decal.host for obj in chosen if obj.angelo_decal.host is not None}
        old = []
        for host in hosts:
            decal.forget(host.session_uid)
            for material in bpy.data.materials:
                key = material.get(decal_material.KEY, "")
                if key.startswith("host|") and (decal_material._bound(material) or {}).get("host") == host \
                        and decal_material.unchanged(material):
                    old.append(material)
        failed = []
        decal_material.EXCLUDED.update(material.session_uid for material in old)
        try:
            for obj in set(chosen) | {d for host in hosts for d in decal.decals_of(host)}:
                if obj.angelo_decal.image is not None and decal_images.item_of(obj) is None:
                    failed.append(obj.name)
                    continue
                try:
                    with decal_images.transaction():
                        decal_props.refit(obj, refresh_facts=True)
                except decal_spec.Refused as error:
                    failed.append("%s (%s)" % (obj.name, error.shown) if getattr(error, "shown", None) else obj.name)
                    print("Angelo decal: %s kept as it was: %s" % (obj.name, error))
        finally:
            decal_material.EXCLUDED.difference_update(material.session_uid for material in old)
        for material in old:
            if material.users == 0 and decal_material.unchanged(material):
                bpy.data.materials.remove(material)
        for material in list(bpy.data.materials):
            key = material.get(decal_material.KEY, "")
            if material.users == 0 and key.endswith("|controls") and decal_material.unchanged(material):
                bpy.data.materials.remove(material)
        if failed:
            failed_names = ", ".join(sorted(failed))
            self.report({"WARNING"}, iface_(KEPT_AS_THEY_WERE, names=failed_names))
        return {"FINISHED"}


CLASSES = (ANGELO_OT_decal_edit, ANGELO_OT_decal_inspect, ANGELO_OT_decal_switch_conform)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
