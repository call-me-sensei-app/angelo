# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Detail Kit's ``angelo.detail_pieces`` operator: fasteners, a grille or cloth on the active mesh
(doc/angelo/detail_kit.rst, "Fasteners, grilles and cloth").

Run from its properties alone (EXEC_DEFAULT) it is the agent's ``detail_pieces`` operation (``detail_pieces_ops``);
a person's invoke opens the Detail card on its Pieces page. One Undo step. ``apply_pieces`` returns the receipt the
operator reports, the card shows and a script reads back from the new node group (``detail_ui.RECEIPT_PROPERTY``).
"""

import json
import math
import time

import bpy

from . import detail_counts, detail_pieces_spec as spec, detail_spec, detail_system
from .ui_text import n_

PIECES_TITLE = n_("Fasteners, Grilles and Cloth")
D = spec.PIECE_DEFAULTS


def _items(values):
    return [(value, value.title(), "") for value in values]


def _sizes(kind, resolved):
    keys = {"FASTENERS": ("head", "layout", "size", "spacing", "margin"),
            "GRILLE": ("grille_pattern", "cell_size", "opening", "margin", "depth", "through"),
            "CLOTH": ("cloth_pattern", "cell_size", "puff", "variation", "stitches")}[kind]
    return {key: round(resolved[key], 5) if isinstance(resolved[key], float) else resolved[key] for key in keys}


def _length(context, value):
    """A length in Blender units as the scene shows lengths (its unit system and scale)."""
    units = context.scene.unit_settings
    if units.system == "NONE":
        return "%.4g" % value
    return bpy.utils.units.to_string(units.system, "LENGTH", value * units.scale_length, precision=4)


def apply_pieces(context, obj, params):
    """Fasteners, a grille or cloth on ``obj`` for raw ``params``; the receipt, with the verifier's checks
    (``detail_pieces_ops.piece_checks``) in it. Sizes, bounds and the receipt are world space."""
    from . import detail_pieces_system, detail_ui
    if obj is None or obj.type != "MESH":
        raise detail_system.refuse("Fasteners, grilles and cloth go on a mesh object; make one active", "no_mesh")
    checked = spec.check_pieces(params)
    before = detail_ui._target(obj)
    start = time.perf_counter()

    def keep(resolved, modifier, facts):   # Inside Add's transaction: a failure here takes everything back.
        receipt = _receipt(obj, checked, before, start, resolved, modifier, facts)
        json.dumps(receipt, allow_nan=False)   # Strict JSON only: a NaN or infinity is refused, never stored.
        return detail_ui._keep(obj, modifier, receipt)
    return detail_pieces_system.add_pieces(obj, checked, context.evaluated_depsgraph_get(), keep)[3]


def _receipt(obj, checked, before, start, resolved, modifier, facts):
    """What apply_pieces persists and returns: the facts, sizes and bounds, with the verifier's checks."""
    from . import detail_pieces_ops, detail_pieces_system, detail_ui
    kind = checked["kind"]
    receipt = {"object": obj.name, "modifier": modifier, "kind": kind, "pieces": facts["pieces"],
               "unit": detail_pieces_system.UNIT[kind],   # i18n: the agent's receipt
               "stitches": facts["stitches"], "roles": facts["roles"], "made_faces": facts["made_faces"],
               "kept_faces": facts["kept_faces"], "chosen_faces": resolved["chosen"],
               "unchosen_faces": resolved["unchosen"], "input_faces": resolved["input_faces"],
               "estimate": resolved["estimate"], "limit": spec.limit(kind), "capped": facts["capped"],
               "faces": checked["faces"], "attribute": resolved["attribute"], "sizes": _sizes(kind, resolved),
               "seed": resolved["seed"], "reach": round(spec.reach(kind, resolved), 6),
               "bounds": facts["bounds"], "made_bounds": facts["made_bounds"],
               "source_bounds": resolved["source_bounds"], "input_topology": resolved["input_topology"],
               "face_choice": detail_pieces_system.face_choice(obj, modifier),
               "units": "Blender units (world)",   # i18n: the agent's receipt (sizes, bounds and reach alike)
               "mesh_unchanged": before["digest"] == detail_system.mesh_digest(obj.data),
               "build_ms": round((time.perf_counter() - start) * 1e3, 1)}
    notes = [spec.restore_note()] if kind != "FASTENERS" else []
    if kind == "GRILLE" and resolved["depth"] < resolved["depth_floor"]:
        notes.append(spec.depth_note(resolved["depth"], resolved["depth_floor"]))
        receipt["depth_floor"] = round(resolved["depth_floor"], 9)
    if notes:
        receipt["notes"] = notes
    receipt["checks"] = detail_pieces_ops.piece_checks(checked, {"target": before},
                                                       {"target": detail_ui._target(obj), "detail": receipt})
    return receipt


# What a receipt states about Add's face choice: New Seed moves it under "at_add" (it measures only the result).
AT_ADD = ("faces", "attribute", "face_choice", "chosen_faces", "unchosen_faces", "input_faces", "estimate")


def refresh(context, obj, modifier, receipt):
    """``receipt`` (a pieces modifier's, as apply_pieces made it) read again after its inputs changed (New Seed): the
    facts of that modifier itself, wherever it sits in the stack, and the checks that rest on them; the Add's own
    facts (mesh unchanged, one modifier added) stand as they were. Everything the other checks rest on is read
    again with them: the modifier's own values as they are now (a person may have changed them on the modifier),
    the reach those give, and the bounds of what reaches it; a depth notice whose values changed is dropped. A
    modifier switched off in the viewport is refused (its facts would be another modifier's). Returns the receipt."""
    from . import detail_pieces_ops, detail_pieces_system
    mod = obj.modifiers.get(modifier)
    if mod is None or not mod.show_viewport:
        raise detail_system.refuse("%s is switched off in the viewport; turn it on to read it again" % modifier,
                                   "modifier_off")
    kind = receipt.get("kind")
    if kind not in spec.KINDS:   # Not a pieces receipt (the group was replaced): nothing of Add's to read again.
        raise detail_system.refuse("%s holds no pieces receipt; add the detail again" % modifier, "no_receipt")
    live = detail_pieces_system.live_values(obj, modifier, kind)
    sizes = _sizes(kind, live)
    if sizes != receipt.get("sizes") and "depth_floor" in receipt:   # The depth notice rested on the old values.
        receipt.pop("depth_floor")
        receipt["notes"] = [note for note in receipt.get("notes", ()) if note == spec.restore_note()]
    now = detail_pieces_system.input_state(obj, modifier, kind)
    receipt.update(sizes=sizes, seed=live["seed"], reach=round(spec.reach(kind, live), 6), source_bounds=now["bounds"])
    facts = detail_pieces_system.piece_facts(obj, context.evaluated_depsgraph_get(), modifier)
    bounds = [receipt["source_bounds"], facts["bounds"] or receipt["source_bounds"]]
    if not all(math.isfinite(v) for pair in bounds for corner in pair for v in corner):
        raise detail_system.refuse("what reaches %s has a vertex with no finite position; fix or remove it first"
                                   % modifier, "not_finite")
    receipt.update({key: facts[key] for key in ("pieces", "stitches", "roles", "made_faces", "kept_faces", "capped",
                                                "bounds", "made_bounds")})
    # The face choice and the counts it gave are Add's, never re-certified: New Seed measures what the modifier makes
    # now, and states Add's choice under at_add, so no check pairs today's pieces with Add's faces.
    if "at_add" not in receipt:
        receipt["at_add"] = {key: receipt[key] for key in AT_ADD if key in receipt}
    for key in AT_ADD:
        receipt.pop(key, None)
    stand = ("mesh_unchanged", "one_modifier")   # Add's own facts, as Add checked them.
    old = {check.get("name"): check for check in receipt.get("checks", ()) if isinstance(check, dict)}
    fresh = detail_pieces_ops.piece_checks(None, {"target": {"digest": "", "modifiers": []}}, {
        "target": {"digest": "", "modifiers": [["", "NODES"]]}, "detail": receipt})
    receipt["checks"] = [old[name] for name in stand if name in old] + fresh
    # What reaches the modifier, against what Add read: after a topology change or instances upstream, this fails and
    # says to add the detail again.
    added = receipt.get("input_topology")
    same = (added is not None and None not in added and now["topology"] == added   # A real digest, never counts alone.
            and not now["instances"])
    receipt["checks"].append(detail_pieces_ops._check(
        "input_unchanged", same, "the topology reaching the modifier (which vertices make each edge and face) is as "  # i18n: the agent's receipt
        "Add read it, with no instances; the face choice and its masks are not checked" if same else  # i18n: the agent's receipt
        "the topology reaching the modifier changed since Add (%s now %s%s): run Add again" % (  # i18n: the agent's receipt
            added, now["topology"], ", with instances" if now["instances"] else "")))  # i18n: the agent's receipt
    return receipt


class in_object_mode:
    """Object Mode for the call; on a refusal (an exception out of the block, or a refused result) the mode it
    left is restored, so a refused call leaves the person where they were."""

    def __init__(self, context):
        self.context, self.left = context, None

    def __enter__(self):
        if self.context.mode == "EDIT_MESH":
            self.left = "EDIT"
            bpy.ops.object.mode_set(mode="OBJECT")
        return self

    def refused(self):
        if self.left:
            bpy.ops.object.mode_set(mode=self.left)
            self.left = None

    def __exit__(self, kind, error, trace):
        if kind is not None:
            self.refused()
        return False


class ANGELO_OT_detail_pieces(bpy.types.Operator):
    bl_idname = "angelo.detail_pieces"
    bl_label = PIECES_TITLE
    bl_description = n_("Add seeded screws, bolts or rivets, a grille of holes or slots, or quilted cloth to faces. "
                        "Grilles and cloth keep the mesh's attributes as they were at Add: one added later (and every "
                        "one with the bare node groups) is blended along the replaced border, so add the detail again "
                        "to include it")
    bl_options = {"REGISTER", "UNDO"}

    kind: bpy.props.EnumProperty(name="Kind", items=_items(spec.KINDS), default=D["kind"])
    faces: bpy.props.EnumProperty(name="Faces", items=_items(detail_spec.FACES), default=D["faces"])
    direction: bpy.props.FloatVectorProperty(name="Direction", size=3, default=D["direction"], subtype="DIRECTION")
    angle: bpy.props.FloatProperty(name="Angle", default=D["angle"], min=0.0, max=180.0)
    attribute: bpy.props.StringProperty(name="Attribute", default=D["attribute"], maxlen=63)
    head: bpy.props.EnumProperty(name="Fastener", items=_items(spec.HEADS), default=D["head"])
    layout: bpy.props.EnumProperty(name="Layout", items=[("CORNERS", "At Corners", ""), ("ROWS", "In Rows", "")],
                                   default=D["layout"])   # Words of their own: "Rows" is a table's rows elsewhere.
    size: bpy.props.FloatProperty(name="Size", default=D["size"], min=0.0, max=1e3, unit="LENGTH",
                                  description="Head diameter; 0: automatic")
    spacing: bpy.props.FloatProperty(name="Spacing", default=D["spacing"], min=0.0, max=1e4, unit="LENGTH",
                                     description="0: four head sizes")
    margin: bpy.props.FloatProperty(name="Margin", default=D["margin"], min=0.0, max=1e3, unit="LENGTH",
                                    description="In from each face's edge; 0: automatic")
    grille_pattern: bpy.props.EnumProperty(name="Grille", items=[("ROUND", "Round", ""), ("SQUARE", "Square", ""),
                                                                 ("SLOT", "Vent Slots", "")],
                                           default=D["grille_pattern"])
    cloth_pattern: bpy.props.EnumProperty(name="Cloth", items=_items(spec.CLOTH_PATTERNS),
                                          default=D["cloth_pattern"])
    cell_size: bpy.props.FloatProperty(name="Cell Size", default=D["cell_size"], min=0.0, max=1e4, unit="LENGTH",
                                       description="0: automatic from the faces' size")
    opening: bpy.props.FloatProperty(name="Opening", default=D["opening"], min=0.05, max=0.95, subtype="FACTOR")
    depth: bpy.props.FloatProperty(name="Depth", default=D["depth"], min=0.0, max=1e3, unit="LENGTH",
                                   description="0: half a cell")
    through: bpy.props.BoolProperty(name="Through", default=D["through"])
    puff: bpy.props.FloatProperty(name="Puff", default=D["puff"], min=0.0, max=1e3, unit="LENGTH",
                                  description="0: a fifth of a cell")
    variation: bpy.props.FloatProperty(name="Variation", default=D["variation"], min=0.0, max=1.0, subtype="FACTOR")
    stitches: bpy.props.BoolProperty(name="Stitches", default=D["stitches"])
    seed: bpy.props.IntProperty(name="Seed", default=D["seed"], min=0)

    @classmethod
    def poll(cls, context):
        obj = context.active_object
        return context.mode in {"OBJECT", "EDIT_MESH"} and obj is not None and obj.type == "MESH"

    def invoke(self, context, event):
        """A person's run is the Detail card's Pieces page; this run changes nothing, so it pushes no Undo step."""
        from . import detail_card
        detail_card.open_card(context, "pieces", self.report)
        return {"CANCELLED"}

    def params(self):
        """The properties as parameters: the kind's own, and any other one the call set (``spec.check_pieces``
        refuses another kind's value rather than ignore it)."""
        used = set(spec.SHARED) | set(spec.KIND_KEYS[self.kind])
        return {key: (list(getattr(self, key)) if key == "direction" else getattr(self, key))
                for key in spec.PIECE_DEFAULTS if key in used or self.properties.is_property_set(key)}

    def execute(self, context):
        obj = context.active_object
        try:   # Before the mode changes: a refusal it can tell now leaves the person where they were.
            detail_system.check_local(obj)
            spec.check_pieces(self.params())
        except detail_spec.DetailError as error:
            self.report({"ERROR"}, str(error))   # English: the agent reads it (the card has its own sentences).
            return {"CANCELLED"}
        with in_object_mode(context) as mode:   # As for panels: Edit Mode's selection reaches the mesh.
            try:
                receipt = apply_pieces(context, obj, self.params())
            except detail_spec.DetailError as error:
                mode.refused()
                self.report({"ERROR"}, str(error))
                return {"CANCELLED"}
        self.report({"INFO"}, detail_counts.pieces(receipt["kind"], receipt["pieces"], receipt["object"]))
        if "depth_floor" in receipt:
            self.report({"WARNING"}, detail_counts.deepened(_length(context, self.depth),
                                                            _length(context, receipt["depth_floor"])))
        return {"FINISHED"}


CLASSES = (ANGELO_OT_detail_pieces,)
