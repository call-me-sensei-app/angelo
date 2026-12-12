# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""An undoable fabric editor shared by Clothing Refit, Garment Studio and F3."""

import bpy

from . import card_scene
from .cloth_fabric_library import FABRIC_UI_CHOICES
from .cloth_fabric_settings import (
    FABRIC_PROP, SCALES, TUNABLE, control_bounds, defaults, garment_controls, match_fabric, save_settings,
)
from .ui_text import iface_, n_, rpt_
from .display_text import Text, error_message


def open_fabric(garment, selected):
    options = {"fabric_preset": selected} if selected and selected != "AUTO" else {}
    return bpy.ops.angelo.fabric_physics("INVOKE_DEFAULT", True, garment_name=garment.name, **options)


def _preset_changed(props, context):
    if props.editing:
        if props.fabric_label and match_fabric(props.fabric_label) != props.fabric_preset:
            props.fabric_label = ""
        for name, value in defaults(props.fabric_preset).items():
            setattr(props, name, value)


def _label_changed(props, context):
    key = match_fabric(props.fabric_label)
    if key and key != props.fabric_preset:
        props.fabric_preset = key


def _control(key, name, description):
    lo, hi = control_bounds(key)
    return bpy.props.FloatProperty(name=name, description=description, min=lo, max=hi,
                                   default=defaults("COTTON_POPLIN")[key], options={"SKIP_SAVE"})


def _target(context, name):
    from .cloth_refit_ops import check_writable_targets

    scope = card_scene.resolve(context)
    obj = scope.scene.objects.get(name) if name else scope.active()
    if obj is None:
        raise ValueError(Text(n_("Select a garment mesh first")))
    scope.take([obj])
    check_writable_targets([obj])
    if obj.data.users - int(obj.data.use_fake_user) > 1:
        raise ValueError(Text(n_("Make the garment mesh single-user before editing its fabric")))
    return obj


def _identity(obj):
    return (obj.session_uid, obj.data.session_uid, obj.data.get(FABRIC_PROP),
            obj.active_material_index, getattr(obj.active_material, "session_uid", None))


class ANGELO_OT_fabric_physics(bpy.types.Operator):
    bl_idname = "angelo.fabric_physics"
    bl_label = "Fabric Physics"
    bl_description = "Set how this garment bends, stretches and slides during the next drape or refit"
    bl_options = {"UNDO"}

    garment_name: bpy.props.StringProperty(name="Garment", options={"SKIP_SAVE"})
    editing: bpy.props.BoolProperty(options={"HIDDEN", "SKIP_SAVE"})
    fabric_label: bpy.props.StringProperty(
        name="Describe fabric", description="Enter a short English description such as heavy leather jacket",
        maxlen=120, update=_label_changed, options={"SKIP_SAVE"},
    )
    fabric_preset: bpy.props.EnumProperty(
        name="Fabric", items=[(key, label, "") for key, label in FABRIC_UI_CHOICES],
        default="COTTON_POPLIN", update=_preset_changed, options={"SKIP_SAVE"},
    )
    stretch_scale: _control("stretch_scale", n_("Stretch stiffness"), n_("Resistance to stretching along both grain directions, relative to the preset"))
    bend_scale: _control("bend_scale", n_("Bend stiffness"), n_("Higher values resist folding. 1.0 uses the preset at this weight"))
    hem_support: _control(
        "hem_support", n_("Hem support"),
        n_("Keep the edge shape in pinned cloth bakes with moving colliders and rest shape enabled. "
           "0 turns support off, 1 uses the fabric, higher values reinforce the hem"),
    )
    gsm: _control("gsm", n_("Weight (g/m²)"), n_("Fabric mass per square metre, also affects bending rigidity"))
    thickness_mm: _control("thickness_mm", n_("Thickness (mm)"), n_("Physical thickness for layer separation"))
    damping: _control("damping", n_("Damping"), n_("How quickly movement settles"))
    friction_skin: _control("friction_skin", n_("Body friction"), n_("Resistance to sliding against the body"))
    friction_cloth: _control("friction_cloth", n_("Fabric friction"), n_("Resistance to sliding across another garment in layered fitting"))
    reset: bpy.props.BoolProperty(name="Use preset defaults", options={"SKIP_SAVE"})
    realistic_finish: bpy.props.BoolProperty(
        name="Apply realistic finish", description="Assign a new procedural material to the active slot only",
        options={"SKIP_SAVE"},
    )
    color: bpy.props.FloatVectorProperty(
        name="Color", size=3, subtype="COLOR_GAMMA", min=0, max=1,
        default=(0.30, 0.15, 0.085), options={"SKIP_SAVE"},
    )

    def _key(self):
        if self.fabric_label.strip():
            key = match_fabric(self.fabric_label)
            if not key:
                raise ValueError(Text(n_("Describe one known fabric or choose a preset")))
            return key
        return self.fabric_preset if self.properties.is_property_set("fabric_preset") else None

    def invoke(self, context, event):
        try:
            garment = _target(context, self.garment_name)
            self.garment_name = garment.name
            self._original = _identity(garment)
            self._invalid = False
            try:
                key, controls = garment_controls(garment, self._key(), fallback="COTTON_POPLIN")
            except ValueError:
                self._invalid = True
                key = self.fabric_preset
                controls = defaults(key)
            self.fabric_preset = key
            for name, value in controls.items():
                if not self.properties.is_property_set(name):
                    setattr(self, name, value)
            self.editing = True
        except (ValueError, ReferenceError) as error:
            self.report({"ERROR"}, error_message(error))
            return {"CANCELLED"}
        return context.window_manager.invoke_props_dialog(self, width=430, confirm_text=iface_("Save Fabric"))

    def draw(self, context):
        layout = self.layout
        layout.label(text=self.garment_name, icon="MOD_CLOTH", translate=False)
        if self._invalid:
            layout.label(text=iface_("Saving will replace unreadable fabric settings"), icon="ERROR", translate=False)
        form = layout.column()
        form.use_property_split = True
        form.use_property_decorate = False
        form.prop(
            self,
            "fabric_label",
            text=iface_("Describe fabric"),
            placeholder=iface_("e.g. leather jacket"),
            translate=False,
        )
        if self.fabric_label.strip() and not match_fabric(self.fabric_label):
            form.label(text=iface_("Describe one known fabric or choose a preset"), icon="ERROR", translate=False)
        form.prop(self, "fabric_preset")
        form.separator()
        form.prop(self, "reset")
        controls = form.column(align=True)
        controls.enabled = not self.reset
        for name in SCALES + TUNABLE:
            controls.prop(self, name, slider=True)
        form.separator()
        form.prop(self, "realistic_finish")
        if self.realistic_finish:
            form.prop(self, "color")
            layout.label(text=iface_("Replaces the active material slot only"), icon="MATERIAL", translate=False)
        layout.label(text=iface_("Bake motion again to apply hem support"), icon="INFO", translate=False)
        layout.label(text=iface_("Run Drape or Refit to see the new physics"), icon="INFO", translate=False)

    def execute(self, context):
        try:
            garment = _target(context, self.garment_name)
            if self.editing and getattr(self, "_original", None) != _identity(garment):
                raise ValueError(Text(n_("The garment changed. Reopen Fabric Physics.")))
            key = self._key()
            if getattr(self, "_invalid", False):
                key = key or self.fabric_preset
                controls = defaults(key)
            else:
                key, controls = garment_controls(garment, key, fallback="COTTON_POPLIN")
            if self.reset:
                controls = defaults(key)
            else:
                for name in controls:
                    if self.properties.is_property_set(name):
                        # Blender uses float32, including at the lower RNA bounds.
                        controls[name] = round(getattr(self, name), 6)
            before = garment.data.get(FABRIC_PROP)
            save_settings(garment, key, controls)
            if self.realistic_finish:
                try:
                    from .garment_fabric_finish import apply_fabric_finish

                    apply_fabric_finish(garment, key, (*self.color, 1.0))
                except Exception:
                    if before is None:
                        del garment.data[FABRIC_PROP]
                    else:
                        garment.data[FABRIC_PROP] = before
                    raise
        except (ValueError, RuntimeError, ReferenceError, KeyError, TypeError) as error:
            self.report({"ERROR"}, error_message(error))
            return {"CANCELLED"}
        self.report({"INFO"}, rpt_("Saved fabric for {name}. Drape, refit or bake motion again.", name=garment.name))
        return {"FINISHED"}
