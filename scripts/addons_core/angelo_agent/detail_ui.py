# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Detail Kit operators: panels on faces, cables and pipes between points, the node-group kit
(doc/angelo/detail_kit.rst).

``angelo.detail_panels`` adds panel detail to the active mesh; ``angelo.detail_cables`` adds a cables or pipes object
between anchors; ``angelo.detail_kit`` adds the kit's node groups to the file as assets. Run from their properties
alone (EXEC_DEFAULT) they are the agent's ``detail_panels`` and ``detail_cables`` operations (``detail_ops``); a
person's invoke opens the Detail card (``detail_card``) on the Panels or Cables page. Each pushes one Undo step. The
chat bar's + menu reaches the card through one row of its Model group.
"""

import json
import time

import numpy as np

import bpy

from . import detail_counts, detail_pieces_ui, detail_spec, detail_system
from .ui_text import iface_, n_, rpt_

TITLE = n_("Detail Kit")
WHY = n_("Panels, greebles, fasteners, grilles and cloth on faces, cables and pipes between points, and node groups")
PANELS_TITLE, CABLES_TITLE, KIT_TITLE = n_("Panel Detail"), n_("Cables and Pipes"), n_("Add Detail Kit")
_FACES = [(value, value.title(), "") for value in detail_spec.FACES]
_STYLES = [(value, value.title(), "") for value in detail_spec.STYLES]
_ROUTES = [(value, value.title(), "") for value in detail_spec.ROUTES]
_RESTS = [(value, value.title(), "") for value in detail_spec.RESTS]
P, C = detail_spec.PANEL_DEFAULTS, detail_spec.CABLE_DEFAULTS


def _object(name, what):
    if isinstance(name, bpy.types.Object):   # A card's own object, held by identity: never looked up by name.
        return name
    obj = bpy.data.objects.get(name) if isinstance(name, str) and name else None
    if obj is None:
        raise detail_system.refuse("%s: no object is named %s" % (what, name), "missing_object")
    return obj


RECEIPT_PROPERTY = "angelo_detail_receipt"   # The receipt as JSON on the new node group: what a script reads back.


def _keep(obj, modifier, receipt):
    obj.modifiers[modifier].node_group[RECEIPT_PROPERTY] = json.dumps(receipt)
    return receipt


def _target(obj):
    return {"digest": detail_system.mesh_digest(obj.data), "modifiers": [[m.name, m.type] for m in obj.modifiers]}


def apply_panels(context, obj, params):
    """Panels on ``obj`` for raw ``params``; the receipt the operator reports and the agent reads, with the
    verifier's checks (``detail_ops.panel_checks``) in it. Sizes, bounds and the receipt are world space."""
    from . import detail_ops
    if obj is None or obj.type != "MESH":
        raise detail_system.refuse("Panels go on a mesh object; make one active", "no_mesh")
    checked = detail_spec.check_panels(params)
    before = _target(obj)
    start = time.perf_counter()
    resolved, modifier = detail_system.add_panels(obj, checked, context.evaluated_depsgraph_get())
    facts = detail_system.panel_facts(obj, context.evaluated_depsgraph_get())
    receipt = {"object": obj.name, "modifier": modifier, "panels": facts["panels"], "greebles": facts["greebles"],
               "roles": facts["roles"], "chosen_faces": resolved["chosen"], "unchosen_faces": resolved["unchosen"],
               "input_faces": resolved["input_faces"], "estimate": resolved["estimate"],
               "limit": detail_spec.MAX_PANELS, "capped": facts["capped"], "faces": checked["faces"],
               "attribute": resolved["attribute"], "panel_size": round(resolved["panel_size"], 5),
               "gap": round(resolved["gap"], 5), "depth": round(resolved["depth"], 5), "seed": resolved["seed"],
               "bounds": facts["bounds"], "source_bounds": resolved["source_bounds"],
               "units": "world metres",   # i18n: the agent's receipt
               "mesh_unchanged": before["digest"] == detail_system.mesh_digest(obj.data),
               "build_ms": round((time.perf_counter() - start) * 1e3, 1)}
    receipt["checks"] = detail_ops.panel_checks(checked, {"target": before},
                                                {"target": _target(obj), "detail": receipt})
    return _keep(obj, modifier, receipt)


def order_along(objects):
    """A person's selected anchors in order along the line they spread most on (selection has no order)."""
    if len(objects) < 3:
        return list(objects)
    points = np.array([tuple(obj.matrix_world.translation) for obj in objects])
    centred = points - points.mean(axis=0)
    axis = np.linalg.svd(centred, full_matrices=False)[2][0]
    return [objects[i] for i in np.argsort(centred @ axis, kind="stable")]


def apply_cables(context, anchors=(), points=(), params=None, surface="", name="Cables"):
    """A cables or pipes object between ``anchors`` (object names) or ``points`` (world positions); its receipt."""
    if anchors and points:
        raise detail_spec.DetailError("Give anchors (objects) or points, not both", code="VALIDATION")
    from . import detail_ops
    objects = [_object(item, "anchors") for item in anchors]
    clean = [detail_spec.vector(p, "points") for p in points]
    checked = detail_spec.check_cables(params or {}, len(objects) or len(clean))
    surface_obj = _object(surface, "surface") if surface else None
    if surface_obj is not None and surface_obj.type != "MESH":
        raise detail_system.refuse("surface %s is not a mesh" % surface, "surface_not_mesh")
    before = set(bpy.data.objects)
    start = time.perf_counter()
    resolved, obj = detail_system.add_cables(context, objects, clean, checked, name=name or "Cables",
                                             surface=surface_obj)
    sides = detail_system.get_input(obj, detail_system.CABLES_MODIFIER, "Sides")
    facts = detail_system.cable_facts(obj, context.evaluated_depsgraph_get(), sides)
    lines = facts["lines"]
    pipe = resolved["style"] == "PIPE"
    receipt = {"object": obj.name, "collection": resolved["collection"], "style": resolved["style"],
               "runs": facts["runs"], "count": resolved["count"],
               "expected_runs": len(resolved["spans"]) * resolved["count"], "anchors": resolved["anchors"],
               "made_anchors": not objects, "spans": [round(s, 5) for s in resolved["spans"]],
               "radius": round(resolved["radius"], 5), "spread": round(resolved["spread"], 5),
               "spacing": round(resolved["spread"] or 3.0 * resolved["radius"], 5) if pipe else 0.0,
               "sag": resolved["sag"], "rest": resolved["rest"], "surface": surface or None,
               "estimate_faces": resolved["estimate_faces"], "faces": facts["faces"],
               "couplings": resolved["couplings"], "units": "world metres",   # i18n: the agent's receipt
               "lengths": [round(detail_spec.polyline_length(line), 5) for line in lines],
               "drops": [round(detail_spec.mid_span_drop(line), 5) for line in lines],
               "ends": [[np.round(line[0], 5).tolist(), np.round(line[-1], 5).tolist()] for line in lines],
               "positions": resolved["positions"], "build_ms": round((time.perf_counter() - start) * 1e3, 1)}
    created = [{"name": o.name, "type": o.type, "modifiers": [m.type for m in o.modifiers]}
               for o in bpy.data.objects if o not in before and o.modifiers]
    receipt["checks"] = detail_ops.cable_checks(checked, {}, {"created": created, "detail": receipt})
    return _keep(obj, detail_system.CABLES_MODIFIER, receipt)


class ANGELO_OT_detail_panels(bpy.types.Operator):
    bl_idname = "angelo.detail_panels"
    bl_label = PANELS_TITLE
    bl_description = n_("Split faces into seeded panels, raise or recess them and add greebles")
    bl_options = {"REGISTER", "UNDO"}

    faces: bpy.props.EnumProperty(name="Faces", items=_FACES, default=P["faces"])
    direction: bpy.props.FloatVectorProperty(name="Direction", size=3, default=P["direction"], subtype="DIRECTION")
    angle: bpy.props.FloatProperty(name="Angle", default=P["angle"], min=0.0, max=180.0)
    attribute: bpy.props.StringProperty(name="Attribute", default=P["attribute"], maxlen=63)
    panel_size: bpy.props.FloatProperty(name="Panel Size", default=P["panel_size"], min=0.0, max=1e4, unit="LENGTH",
                                        description="0: about eight panels across the chosen faces")
    variation: bpy.props.FloatProperty(name="Variation", default=P["variation"], min=0.0, max=1.0, subtype="FACTOR")
    gap: bpy.props.FloatProperty(name="Gap", default=P["gap"], min=0.0, max=1e3, unit="LENGTH",
                                 description="0: 4% of the panel size")
    depth: bpy.props.FloatProperty(name="Depth", default=P["depth"], min=0.0, max=1e3, unit="LENGTH",
                                   description="0: 12% of the panel size")
    raise_chance: bpy.props.FloatProperty(name="Raised", default=P["raise_chance"], min=0.0, max=1.0,
                                          subtype="FACTOR")
    recess_chance: bpy.props.FloatProperty(name="Recessed", default=P["recess_chance"], min=0.0, max=1.0,
                                           subtype="FACTOR")
    bevel: bpy.props.FloatProperty(name="Bevel", default=P["bevel"], min=0.0, max=1.0, subtype="FACTOR")
    greeble_chance: bpy.props.FloatProperty(name="Greebles", default=P["greeble_chance"], min=0.0, max=1.0,
                                            subtype="FACTOR")
    greeble_size: bpy.props.FloatVectorProperty(name="Greeble Size", size=2, default=P["greeble_size"],
                                                min=0.05, max=0.95)
    seed: bpy.props.IntProperty(name="Seed", default=P["seed"], min=0)

    @classmethod
    def poll(cls, context):
        obj = context.active_object
        return context.mode in {"OBJECT", "EDIT_MESH"} and obj is not None and obj.type == "MESH"

    def invoke(self, context, event):
        """A person's Panel Detail is the Detail card; this run changes nothing, so it pushes no Undo step."""
        from . import detail_card
        detail_card.open_card(context, "panels", self.report)
        return {"CANCELLED"}

    def params(self):
        return {key: (list(getattr(self, key)) if key in {"direction", "greeble_size"} else getattr(self, key))
                for key in detail_spec.PANEL_DEFAULTS}

    def execute(self, context):
        obj = context.active_object
        try:
            detail_system.check_local(obj)   # Before the mode changes: a refusal leaves the person where they were.
        except detail_spec.DetailError as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        if context.mode == "EDIT_MESH":
            # Edit Mode's selection reaches the mesh only on leaving it, and the detail stays in Object Mode: an Undo
            # step pushed in Edit Mode holds the mesh only, so Ctrl+Z would leave the new modifier in place.
            bpy.ops.object.mode_set(mode="OBJECT")
        try:
            receipt = apply_panels(context, obj, self.params())
        except detail_spec.DetailError as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        self.report({"INFO"}, detail_counts.panels(receipt["panels"], receipt["greebles"], receipt["object"]))
        return {"FINISHED"}


class ANGELO_OT_detail_cables(bpy.types.Operator):
    bl_idname = "angelo.detail_cables"
    bl_label = CABLES_TITLE
    bl_description = n_("Hang cables or run pipes between objects or points, seeded")
    bl_options = {"REGISTER", "UNDO"}

    anchors: bpy.props.StringProperty(name="Anchors", default="", options={"SKIP_SAVE", "HIDDEN"},
                                      description="JSON: the anchor objects' names, in order")
    points: bpy.props.StringProperty(name="Points", default="", options={"SKIP_SAVE", "HIDDEN"},
                                     description="JSON: world positions [[x, y, z], ...], in order")
    surface: bpy.props.StringProperty(name="Surface", default="", options={"SKIP_SAVE"},
                                      description="A mesh the cables drape on or hug")
    style: bpy.props.EnumProperty(name="Style", items=_STYLES, default=C["style"])
    route: bpy.props.EnumProperty(name="Route", items=_ROUTES, default=C["route"])
    rest: bpy.props.EnumProperty(name="Rest", items=_RESTS, default=C["rest"])
    count: bpy.props.IntProperty(name="Count", default=C["count"], min=1, max=detail_spec.MAX_CABLES)
    spread: bpy.props.FloatProperty(name="Spread", default=C["spread"], min=0.0, max=1e4, unit="LENGTH")
    sag: bpy.props.FloatProperty(name="Sag", default=C["sag"], min=0.0, max=2.0,
                                 description="The mid-span drop as a share of the span")
    sag_variation: bpy.props.FloatProperty(name="Sag Variation", default=C["sag_variation"], min=0.0, max=1.0,
                                           subtype="FACTOR")
    radius: bpy.props.FloatProperty(name="Radius", default=C["radius"], min=0.0, max=1e3, unit="LENGTH",
                                    description="0: 0.6% of the mean span")
    radius_variation: bpy.props.FloatProperty(name="Radius Variation", default=C["radius_variation"], min=0.0,
                                              max=1.0, subtype="FACTOR")
    rise: bpy.props.FloatProperty(name="Rise", default=C["rise"], min=0.0, max=1e4, unit="LENGTH")
    bend_radius: bpy.props.FloatProperty(name="Bend Radius", default=C["bend_radius"], min=0.0, max=1e3,
                                         unit="LENGTH")
    coupling_spacing: bpy.props.FloatProperty(name="Coupling Spacing", default=C["coupling_spacing"], min=0.0,
                                              max=1e4, unit="LENGTH")
    resolution: bpy.props.IntProperty(name="Resolution", default=C["resolution"], min=4,
                                      max=detail_spec.MAX_RESOLUTION)
    seed: bpy.props.IntProperty(name="Seed", default=C["seed"], min=0)
    system_name: bpy.props.StringProperty(name="Name", default="Cables", maxlen=63)

    @classmethod
    def poll(cls, context):
        return context.mode == "OBJECT"

    def invoke(self, context, event):
        from . import detail_card
        detail_card.open_card(context, "cables", self.report)
        return {"CANCELLED"}

    def execute(self, context):
        try:
            anchors = json.loads(self.anchors) if self.anchors else []
            points = json.loads(self.points) if self.points else []
        except ValueError:
            self.report({"ERROR"}, rpt_("anchors and points are JSON lists"))
            return {"CANCELLED"}
        if not isinstance(anchors, list) or not isinstance(points, list):
            self.report({"ERROR"}, rpt_("anchors and points are JSON lists"))
            return {"CANCELLED"}
        if not anchors and not points:
            chosen = [obj for obj in context.selected_objects if obj.type != "CAMERA"]
            anchors = [obj.name for obj in order_along(chosen)]
        params = {key: getattr(self, key) for key in detail_spec.CABLE_DEFAULTS}
        try:
            receipt = apply_cables(context, anchors, points, params, self.surface, self.system_name)
        except detail_spec.DetailError as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        self.report({"INFO"}, detail_counts.cables_in(receipt["runs"], receipt["object"]))
        return {"FINISHED"}


class ANGELO_OT_detail_kit(bpy.types.Operator):
    bl_idname = "angelo.detail_kit"
    bl_label = KIT_TITLE
    bl_description = n_("Add Angelo's detail node groups to this file as assets (Add Modifier and the Add menu)")
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        from . import detail_kit
        result = detail_kit.add_kit()
        self.report({"INFO"}, detail_counts.kit(len(result["added"]), len(result["present"])))
        return {"FINISHED"}


class ANGELO_OT_detail_card(bpy.types.Operator):
    bl_idname = "angelo.detail_card"
    bl_label = TITLE
    bl_description = WHY
    bl_options = {"REGISTER"}

    def execute(self, context):
        from . import detail_card
        detail_card.open_card(context, None, self.report)
        return {"CANCELLED"}   # Opening a card changes nothing: no Undo step.


CLASSES = (ANGELO_OT_detail_panels, ANGELO_OT_detail_cables, ANGELO_OT_detail_kit,
           ANGELO_OT_detail_card) + detail_pieces_ui.CLASSES   # Fasteners, grilles and cloth.


def register():
    """The operators, the card and the + menu row; none of them with ``ANGELO_DISABLE_DETAIL_KIT=1`` (a build as
    without the kit: the measured baseline arm of an agent comparison)."""
    from . import chat_destinations, product_env
    if product_env.flag("DISABLE_DETAIL_KIT"):
        return
    from . import detail_frame
    detail_frame.register()
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    chat_destinations.register(chat_destinations.Feature(   # The chat bar's + menu: a row of its Model group.
        "detail_kit", TITLE, WHY, glyph="detail_kit", order=48, section=n_("Model"),
        operator=ANGELO_OT_detail_card.bl_idname, owner="detail_ui", opens="card"))


def unregister():
    from . import chat_destinations
    from . import detail_frame
    detail_frame.unregister()
    chat_destinations.unregister("detail_kit")   # A no-op when it was never registered.
    for cls in reversed(CLASSES):
        if getattr(bpy.types, cls.__name__, None) is not None:   # Never registered, or already gone.
            bpy.utils.unregister_class(cls)
