# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Properties > Object > Decal: a placed decal's settings and checks, and its host's decals (doc/angelo/decals.rst,
"Editing a decal").

On a decal: what it draws (switch it to another library item in place), its finish or material, opacity, lift,
wrap angle and whether it follows its host, then its last placement check in words, and Project Again. On a mesh
that carries decals: how many, Bake into Textures at a size, or Show Decals Again after a bake. Native Blender
layout, as Properties is Blender's own editor; every label is translated where drawn.
"""

import json
import math

import bpy
from bpy.props import StringProperty

from . import decal, decal_bake, decal_images, decal_ops, decal_props, decal_spec
from .ui_text import iface_, join, n_, plural_

NO_HOST = n_("Its host was deleted: choose another")
NOT_DRAWN = n_("Its picture can't be drawn this way: choose another use or mask")
PICTURE_MISSING = n_("Its picture's file is missing: relink it in File > External Data")
CHECKS_OK = n_("Placement checks passed")
CHECKS_FAILED = n_("Check: {names}")
CHECK_NAMES = {"decal_made": n_("no surface under it"), "sits_on_surface": n_("not on the surface"),
               "shading_matches": n_("shades unlike its surface"), "fully_on_surface": n_("hangs off an edge"),
               "no_decal_fighting": n_("overlaps a decal on its layer"),
               "low_stretch": n_("stretches on curved surface")}
SECTION_PROJECTION = n_("Projection")
SECTION_LOOK = n_("Look")
MAX_FACING_LABEL = n_("Max Facing Angle")
WRAP_ANGLE_LABEL = n_("Wrap Angle")
FADE_BAND_INFO = n_("Fades {start:.0f}°–{end:.0f}°")
ROUGHNESS_HOST_HINT = n_("Roughness follows host (switch to Own Finish to override)")
PAINTED_STRENGTH_HINT = n_("Painted relief keeps its own shader")
STRETCH_WARN = n_("Surface stretches {stretch:.2f}x under Planar")
STRETCH_OK = n_("Stretch: {stretch:.2f}x")


class ANGELO_MT_decal_items(bpy.types.Menu):
    """The library (translated), then the file's own pictures (their names as they are, never translated)."""
    bl_label = "Decal"
    bl_idname = "ANGELO_MT_decal_items"
    bl_description = "Draw another library decal, or one of your pictures, in this decal's place"

    def draw(self, _context):
        layout = self.layout
        for item in decal_spec.LIBRARY:
            layout.operator(ANGELO_OT_decal_set_item.bl_idname, text=iface_(item.title),
                            translate=False).item = item.id
        pictures = decal_images.own_images()
        if pictures:
            layout.separator()
        for image in pictures:   # Read only here: a draw never writes marks. The row names its very image too.
            row = layout.operator(ANGELO_OT_decal_set_item.bl_idname, text=image.name, translate=False,
                                  icon='IMAGE_DATA')
            row.item = "image:%s|%s|%d" % (image[decal_images.SOURCE]["id"], image.name, image.session_uid)


class ANGELO_OT_decal_set_item(bpy.types.Operator):
    bl_idname = "angelo.decal_set_item"
    bl_label = "Change Decal"
    bl_description = "Draw another library decal, or one of your pictures, in this decal's place"
    bl_options = {"REGISTER", "UNDO"}
    item: StringProperty(name="Decal", options={'SKIP_SAVE'},
                         description="A library id, or image: and a picture's identity")

    @classmethod
    def poll(cls, context):
        obj = context.object
        return obj is not None and obj.angelo_decal.is_decal

    def _chosen(self):
        """The item asked for: a library id, ``image:<identity>``, or (a menu row, or its Repeat Last)
        ``image:<identity>|<image name>|<session uid>``: that very datablock, even one that shared a copied identity (it
        gets its own on reading), whatever it is named now; a row whose image is gone is refused, never resolved to
        another picture. A row without the uid (``<identity>|<name>``) is resolved by name."""
        key, _bar, rest = self.item.partition("|")
        if not rest:
            return decal_images.item_for(key)
        name, _bar, uid = rest.rpartition("|") if rest.count("|") else (rest, "", "")
        # The very datablock the row was drawn for (a rename or a namesake never counts).
        image = next((i for i in bpy.data.images if str(i.session_uid) == uid), None) if uid else \
            bpy.data.images.get(name)
        if image is None or not decal_images.is_picture(image) or image.get(decal_images.SOURCE) is None:
            raise decal_spec.Refused("the picture %r is no longer in this file" % name)
        return decal_images.own_item(image)

    def execute(self, context):
        obj = context.object
        settings = obj.angelo_decal
        if obj.mode != 'OBJECT':   # Edit Mode holds the mesh a projection rewrites: nothing is changed.
            from .decal_tool import NEEDS_MESH
            self.report({"ERROR"}, iface_(NEEDS_MESH))
            return {"CANCELLED"}
        kept = (obj.scale.x, settings.item, settings.image, settings.use, settings.mask, settings.material)
        from .decal_material import SOURCE
        bound = obj[SOURCE].to_dict() if hasattr(obj.get(SOURCE), "to_dict") else None   # The source, by identity.
        pending = obj.session_uid in decal_props._dirty_decals   # Work queued before this call (an earlier edit).
        written = False
        try:
            with decal_images.transaction():   # Refused: the decal keeps its item, picture, choices and size.
                new = self._chosen()   # Resolved first: a refusal here has changed nothing.
                if new is None:
                    return {"CANCELLED"}
                written = True
                # The box's own shape, whatever its old picture can do now (its file may be missing).
                aspect = abs(obj.scale.x / obj.scale.y) if obj.scale.y else new.aspect
                if abs(aspect - new.aspect) > 1e-6:   # Keep its height and mirroring; its width follows the new shape.
                    obj.scale.x = math.copysign(abs(obj.scale.y) * new.aspect, obj.scale.x)
                    context.view_layer.update()   # Its box is projected with the scale it has now.
                settings.item = new.id
                if new.image:
                    settings.image = decal_images.image_of(new)
                    settings.use, settings.mask = new.use, new.mask
                else:
                    settings.image = None
                if new.kind != "MATERIAL":
                    settings.material = ""
                # The new box missing the host there is refused before the mesh is touched: never a decal erased.
                miss = iface_(CHECKS_FAILED, names=iface_(CHECK_NAMES["decal_made"]))
                if decal.reproject(obj, miss=miss) is None:   # No host, or nothing it can draw: kept as it was.
                    raise decal_spec.Refused("this decal has no host it can be drawn on", iface_(NO_HOST))
        except (ValueError, RuntimeError) as error:   # A refusal (a ValueError), or Blender refusing an edit.
            if written:   # Only what this call set is put back; no refit is left queued by the attempt itself.
                obj.scale.x, settings.item, settings.image, settings.use, settings.mask, settings.material = kept
                if bound is not None:   # The field's update bound it by name again: the very material it had.
                    obj[SOURCE] = bound
                else:
                    obj.pop(SOURCE, None)
                if not pending:
                    decal_props._dirty_decals.discard(obj.session_uid)
            self.report({"ERROR"}, decal_spec.shown_text(error))
            return {"CANCELLED"}
        decal_props._refresh_facts(obj)
        return {"FINISHED"}


class ANGELO_PT_decal(bpy.types.Panel):
    bl_label = "Decal"
    bl_space_type = 'PROPERTIES'
    bl_region_type = 'WINDOW'
    bl_context = "object"

    @classmethod
    def poll(cls, context):
        obj = context.object
        return obj is not None and obj.type == 'MESH' and (obj.angelo_decal.is_decal or any(
            other.angelo_decal.is_decal and other.angelo_decal.host == obj for other in obj.children))

    def draw(self, context):
        obj = context.object
        if obj.angelo_decal.is_decal:
            self._decal(self.layout, obj)
        else:
            self._host(self.layout, obj)

    @staticmethod
    def _decal(layout, obj):
        settings = obj.angelo_decal
        image = settings.image   # Read only: a draw never marks a picture (item_of may).
        item = None if image is not None else decal_spec.BY_ID.get(settings.item)
        title = image.name if image is not None else (iface_(item.title) if item else settings.item)
        layout.use_property_split = True
        layout.use_property_decorate = False
        from .decal_props import editable
        layout.enabled = editable(obj)   # A decal linked from a library shows its settings, read-only.
        row = layout.row(align=True)
        row.menu(ANGELO_MT_decal_items.bl_idname, text=title, icon='IMAGE_DATA', translate=False)
        if image is not None:
            layout.prop(settings, "use")
            layout.prop(settings, "mask")
            from .decal_sources import check_choice
            if not image.size[0]:
                layout.label(text=iface_(PICTURE_MISSING), icon='ERROR', translate=False)
            elif check_choice(settings.use, settings.mask):
                layout.label(text=iface_(NOT_DRAWN), icon='ERROR', translate=False)
        if settings.host is None:
            layout.label(text=iface_(NO_HOST), icon='ERROR', translate=False)
        layout.prop(settings, "host")
        from .decal_sources import KIND_OF_USE
        kind = KIND_OF_USE.get(settings.use) if image is not None else (item.kind if item else "")

        parsed_facts = {}
        try:
            parsed_facts = json.loads(settings.facts or "{}") if settings.facts else {}
        except ValueError:
            parsed_facts = {}
        facts_data = parsed_facts.get("facts") or {}

        # -- Projection section -----------------------------------------------------------------------------
        proj_box = layout.box()
        proj_box.label(text=iface_(SECTION_PROJECTION), icon='MOD_SHRINKWRAP', translate=False)
        proj_box.prop(settings, "projection", expand=True)
        ang_label = iface_(WRAP_ANGLE_LABEL) if settings.projection == 'CONFORM' else iface_(MAX_FACING_LABEL)
        proj_box.prop(settings, "angle", text=ang_label, translate=False)
        if settings.projection == 'PLANAR' and settings.angle > 89.9:
            proj_box.label(text=iface_("Planar clamps wrap angle to 89.9° (switch to Conform for >90°)"),
                           icon='INFO', translate=False)
        if settings.projection == 'CONFORM':
            proj_box.prop(settings, "crease")
        proj_box.prop(settings, "fade")
        if settings.fade > 1e-4:
            limit = min(float(settings.angle), 89.9) if settings.projection == 'PLANAR' else min(float(settings.angle), 180.0)
            band = min(float(settings.fade), limit)
            proj_box.label(text=iface_(FADE_BAND_INFO, start=max(0.0, limit - band), end=limit),
                           icon='SMOOTHCURVE', translate=False)
        proj_box.prop(settings, "offset")
        proj_box.prop(settings, "follow")

        stretch = facts_data.get("stretch")
        unfold_rep = decal.unfold_report(obj) or facts_data.get("unfold_report")
        if settings.projection == 'CONFORM' and isinstance(unfold_rep, dict):
            tris = int(unfold_rep.get("chart_triangles", 0))
            st_val = float(unfold_rep.get("max_stretch", stretch if stretch is not None else 1.0))
            dropped = int(unfold_rep.get("flipped_dropped") or 0) + int(unfold_rep.get("seam_dropped") or 0)
            has_fold = bool(unfold_rep.get("foldover")) or dropped > 0
            proj_box.label(
                text=iface_("Conform chart: {tris} tris · {stretch:.2f}x stretch · {folds} foldovers",
                            tris=tris, stretch=st_val, folds=dropped),
                icon='ERROR' if has_fold else 'INFO',
                translate=False,
            )
        elif stretch is not None and float(stretch) > decal_ops.PLANAR_STRETCH_WARN and settings.projection == 'PLANAR':
            proj_box.label(text=iface_(STRETCH_WARN, stretch=float(stretch)), icon='ERROR', translate=False)
            proj_box.operator("angelo.decal_switch_conform", icon='MOD_SHRINKWRAP')
        elif stretch is not None:
            proj_box.label(text=iface_(STRETCH_OK, stretch=float(stretch)), icon='INFO', translate=False)

        # -- Look section -----------------------------------------------------------------------------------
        look_box = layout.box()
        look_box.label(text=iface_(SECTION_LOOK), icon='SHADING_RENDERED', translate=False)
        if kind == "IMAGE":
            look_box.prop(settings, "finish", expand=True)
            if settings.finish == "OWN":
                look_box.prop(settings, "roughness", slider=True)
            else:
                hint_row = look_box.row()
                hint_row.enabled = False
                hint_row.label(text=iface_(ROUGHNESS_HOST_HINT), translate=False)
        if kind == "NORMAL":
            painted = bool(image is not None and obj.material_slots
                           and all(decal._painted(slot.material) for slot in obj.material_slots))
            if painted:
                hint_row = look_box.row()
                hint_row.enabled = False
                hint_row.label(text=iface_(PAINTED_STRENGTH_HINT), translate=False)
            else:
                look_box.prop(settings, "normal_strength", slider=True)
        if kind == "MATERIAL":
            look_box.prop_search(settings, "material", bpy.data, "materials")
        look_box.prop(settings, "opacity", slider=True)

        failed = [c["name"] for c in parsed_facts.get("checks", ()) if not c.get("passed")]
        if settings.facts:
            text = iface_(CHECKS_FAILED, names=join([iface_(CHECK_NAMES.get(n, n)) for n in failed])) \
                if failed else iface_(CHECKS_OK)
            layout.label(text=text, icon='ERROR' if failed else 'CHECKMARK', translate=False)
        layout.operator("angelo.decal_project_again", icon='FILE_REFRESH')

    @staticmethod
    def _host(layout, obj):
        decals = decal.decals_of(obj)
        layout.label(text=plural_(len(decals), "{count} decal on this mesh", "{count} decals on this mesh"),
                     translate=False)
        if decal_bake.UNBAKED in obj:
            layout.operator("angelo.decal_unbake", icon='HIDE_OFF')
            return
        row = layout.row(align=True)
        row.operator_menu_enum("angelo.decal_bake", "size", icon='RENDER_STILL')


CLASSES = (ANGELO_OT_decal_set_item, ANGELO_MT_decal_items, ANGELO_PT_decal)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
