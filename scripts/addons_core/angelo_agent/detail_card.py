# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Detail Kit card (``card_host``), centred over the 3D view while choosing, then a corner card with the result
(doc/angelo/detail_kit.rst, "The card").

Four pages, chosen at the top: **Panels** (on the mesh that was active when it opened: which faces, panel size,
depth, greebles), **Cables** (between the selected objects in order along their spread: cables or pipes, how many,
sag or route), **Pieces** (on that mesh: fasteners, a grille or cloth, with their style and size;
``detail_pieces_ui``) and **Node Groups** (the kit's groups added to the file as assets). Choices are a few steps each;
everything else stays on the modifier, which a person edits like any other. Apply runs the operator's own path
(``detail_ui.apply_panels`` / ``apply_cables``) and pushes one Undo step; the result card's New Seed reshuffles what
was added (one more Undo step, the receipt read again). A refusal stays on the card as a sentence in the person's
language, and Add is off while the card can already tell it would be refused. Add from Edit Mode leaves the mesh in
Object Mode: an Undo step pushed in Edit Mode holds only the mesh, so Ctrl+Z would leave the detail in place. Blender
is imported only when the card acts, so layouts are host-testable.
"""

from . import card_kit as kit, detail_counts, detail_spec
from .detail_card_held import GONE, LAYER_GONE, HeldTargets
from .ui_text import iface_, language, n_

KIND = "detail_kit"
WIDTH = 440
TITLE, SUBTITLE = n_("Detail Kit"), n_("Seeded detail as Geometry Nodes you can keep editing")
PAGES = (("panels", n_("Panels")), ("cables", n_("Cables")), ("pieces", n_("Pieces")), ("kit", n_("Node Groups")))
FACES = (("ALL", n_("All Faces")), ("SELECTED", n_("Selected")), ("FACING", n_("Top Faces")))
SIZES = (("small", n_("Small"), 0.5), ("medium", n_("Medium"), 1.0), ("large", n_("Large"), 2.0))
DEPTHS = (("shallow", n_("Shallow"), 0.06), ("medium", n_("Medium"), 0.12), ("deep", n_("Deep"), 0.24))
GREEBLES = (("none", n_("None"), 0.0), ("some", n_("Some"), 0.35), ("many", n_("Many"), 0.7))
STYLES = (("CABLE", n_("Cables")), ("PIPE", n_("Pipes")))
COUNTS = ((1, "1"), (3, "3"), (5, "5"), (8, "8"))
SAGS = (("taut", n_("Taut"), 0.03), ("loose", n_("Loose"), 0.08), ("heavy", n_("Heavy"), 0.2))
ROUTES = (("DIRECT", n_("Direct")), ("BRIDGE", n_("Up and Over")))
KINDS = (("FASTENERS", n_("Fasteners")), ("GRILLE", n_("Grille")), ("CLOTH", n_("Cloth")))
HEADS = (("RIVET", n_("Rivets")), ("SCREW", n_("Screws")), ("BOLT", n_("Bolts")), ("MIXED", n_("Mixed")))
LAYOUTS = (("ROWS", n_("In Rows")), ("CORNERS", n_("At Corners")))
# A grille style: its pattern, how open each cell is, and whether the openings go through.
GRILLES = (("holes", n_("Holes"), ("ROUND", 0.55, False)), ("slots", n_("Vent Slots"), ("SLOT", 0.6, False)),
           ("mesh", n_("Wire Mesh"), ("SQUARE", 0.85, True)))
CLOTHS = (("SQUARES", n_("Squares")), ("CHANNELS", n_("Channels")), ("DIAMONDS", n_("Diamonds")))
# Words of their own, not Head, Rows or Slots: those are already translated in other senses (a body's head, a
# table's rows, expansion slots).
PIECE_SIZE, HEAD, LAYOUT, PATTERN = n_("Size"), n_("Fastener"), n_("Layout"), n_("Pattern")
ADD_PIECES = {"FASTENERS": n_("Add Fasteners"), "GRILLE": n_("Add Grille"), "CLOTH": n_("Add Cloth")}
ON_MESH = n_("On {name}")
NO_MESH = n_("Make a mesh active to add panels to it")
BETWEEN = n_("Between {names}")
LIST = n_("{list}, {item}")   # Joins one more name to a list of names (translators: the language's separator).
NO_ANCHORS = n_("Select two or more objects to connect, in a row")
TOO_MANY_ANCHORS = n_("Select {most} objects or fewer to connect")
SIZE, DEPTH, GREEBLE, STYLE, COUNT, SAG, ROUTE = (n_("Panel Size"), n_("Depth"), n_("Greebles"), n_("Style"),
                                                  n_("How Many"), n_("Sag"), n_("Route"))
NEW_SEED = n_("New Seed")
KIT_BODY = n_("Adds Angelo's node groups to this file as assets: they appear in Add Modifier and in the Geometry "
              "Nodes Add menu.")
KIT_GROUPS = n_("Panels, Cables, Pipes, Falloff, Grow Curves, Edge Wires, Fasteners, Grilles, Cloth")
ADD_PANELS, ADD_CABLES, ADD_KIT, CLOSE, DONE = (n_("Add Panels"), n_("Add Cables"), n_("Add to File"), n_("Close"),
                                                n_("Done"))
TWEAK = n_("Change any value on the modifier; New Seed reshuffles it.")
TWEAK_UNSEEDED = n_("Change any value on the modifier.")   # A grille: nothing seeded, so no New Seed.
ERROR = "warn"   # ui_kit_status.NOTICE_KINDS: a refusal the person can correct
# The refusals this card can meet, in the person's language (the operator's own words, English, are for the agent).
REFUSALS = {
    "no_faces": n_("{name} has no faces of that kind: choose All Faces, or select faces in Edit Mode first"),
    "no_area": n_("The chosen faces have no area to put panels on"),
    "too_many_panels": n_("That would make too many panels: choose a larger panel size or fewer faces"),
    "no_mesh": NO_MESH,
    "same_place": n_("Two of these objects are at the same place: a cable needs a gap between them"),
    "too_many_points": n_("Too many cables at once: choose fewer"),
    "not_editable": n_("{name} is linked from another file: make it local before adding detail to it"),
    "anchor_count": TOO_MANY_ANCHORS,
    "missing_object": n_("An object this card was using is gone: close the card and open it again"),
    "not_in_scene": n_("Some of these objects are not in this scene's view layer"),
    "layer_gone": LAYER_GONE,   # launch_view's (W-20 review r2 MUST-5).
    "has_instances": n_("{name} gets instances from a modifier above: realize them before adding panels"),
    "too_many_pieces": n_("That would make too many pieces: choose a larger size or fewer faces"),
    "no_room": n_("None of the chosen faces has room for that: choose a smaller size, or four-sided faces"),
}
# The Pieces page's own sentences where the panels' would name panels.
NO_MESH_PIECES = n_("Make a mesh active to add pieces to it")
UNKEPT = n_("{name} has attributes this detail can't keep (text, or point or edge data of an unusual type): remove "
            "them, or add the detail to a copy")
PIECES_REFUSALS = {
    "no_mesh": NO_MESH_PIECES,
    "has_instances": n_("{name} gets instances from a modifier above: realize them before adding pieces"),
    "text_attributes": UNKEPT,
    "unkept_attributes": UNKEPT,
    "not_finite": n_("{name} has a vertex with no real position: fix or remove it first"),
    "modifier_off": n_("{name} is switched off in the viewport: turn it on to try a new seed"),
    "too_many_elements": n_("{name} has over 4 million vertices, edges or faces, too many for grilles and cloth: "
                            "use fasteners, or a lighter copy"),
}
REFUSED = n_("That can't be added here: change a choice and try again")
STALE = n_("The detail this card added was removed or replaced: add the detail again")
INPUT_CHANGED = n_("{name} changed under this detail since it was added, so its checks failed: add the detail again")
FAILED = n_("Something went wrong while adding detail: undo to be sure nothing changed")


def _value(table, key):
    return next(row[2] for row in table if row[0] == key)


def panel_params(state):
    """The operator parameters for the card's Panels choices."""
    params = {"faces": state["faces"], "seed": state["seed"], "greeble_chance": _value(GREEBLES, state["greebles"])}
    if state["faces"] == "FACING":
        params.update(direction=[0.0, 0.0, 1.0], angle=30.0)
    return params, _value(SIZES, state["size"]), _value(DEPTHS, state["depth"])


def piece_params(state):
    """The operator parameters for the card's Pieces choices, and the size scale for the automatic sizes."""
    kind = state["piece_kind"]
    params = {"kind": kind, "faces": state["faces"], "seed": state["seed"]}
    if state["faces"] == "FACING":
        params.update(direction=[0.0, 0.0, 1.0], angle=30.0)
    if kind == "FASTENERS":
        params.update(head=state["head"], layout=state["layout"])
    elif kind == "GRILLE":
        pattern, opening, through = _value(GRILLES, state["grille"])
        params.update(grille_pattern=pattern, opening=opening, through=through)
    else:
        params["cloth_pattern"] = state["cloth"]
    return params, _value(SIZES, state["piece_size"])


def cable_params(state):
    params = {"style": state["style"], "count": state["count"], "seed": state["seed"]}
    if state["style"] == "CABLE":
        params["sag"] = _value(SAGS, state["sag"])
    else:
        params["route"] = state["route"]
    return params


class DetailCard(HeldTargets, kit.BaseCard):
    kind, priority, cancel_action, outside_dismisses = KIND, 50, "close", False
    # Add and New Seed write its window's scene: only while that is the card's own (card_scene).
    scene_actions = frozenset({"apply", "reseed"})

    def __init__(self, page, mesh, anchors):
        self.page = page or ("cables" if len(anchors) >= 2 and not mesh else "panels")
        self.hold_targets(mesh, anchors)   # detail_card_held: by identity, never by name.
        self.state = {"faces": "ALL", "size": "medium", "depth": "medium", "greebles": "some", "seed": 0,
                      "style": "CABLE", "count": 1, "sag": "loose", "route": "DIRECT",
                      "piece_kind": "FASTENERS", "head": "SCREW", "layout": "ROWS", "grille": "holes",
                      "cloth": "SQUARES", "piece_size": "medium"}
        self.result, self.error, self._version = None, "", 0
        self.made = None   # (object, modifier) of what Add made, for New Seed.
        self.made_ids = None   # Their object's and group's session_uid at Add: New Seed acts on that Add alone.

    @property
    def modal(self):
        return self.result is None

    @property
    def default_action(self):
        """Return with nothing focused: the page's Add when it can run, Done on the result."""
        if self.result is not None:
            return "close"
        return "apply" if self.ready() else None

    def ready(self):
        return {"panels": bool(self.mesh), "cables": 2 <= len(self.anchors) <= detail_spec.MAX_ANCHORS,
                "pieces": bool(self.mesh), "kit": True}[self.page]

    def version(self):
        return (self._version, self.page, tuple(sorted(self.state.items())), self.result, self.error, language())

    # -- layout --------------------------------------------------------------------------------------------
    def layout(self, view, region_w, region_h, scale, ui):
        from .update_card import corner_plan
        if self.result is not None:
            return kit.fit(lambda size: corner_plan(self._done(view, size, region_w, ui), region_w, region_h),
                           region_w, region_h, scale)

        def plan(size):
            b = self._compose(view, size, region_w, ui)
            top = min(region_h - 16 * b.s, (region_h + b.height()) / 2)
            return b.place((region_w - b.width) / 2, top, True, (region_w, region_h))
        return kit.fit(plan, region_w, region_h, scale)

    def _label(self, b, text):
        b.gap(12)
        b.paragraph(iface_(text), 12.5, x=b.pad + 2 * b.s)
        b.gap(4)

    def _steps(self, b, action, table, chosen):
        self._choices(b, action, [(row[0], iface_(row[1]) if isinstance(row[1], str) and not row[1].isdigit()
                                   else row[1]) for row in table], chosen)

    @staticmethod
    def _choices(b, action, segments, chosen):
        """A segmented choice that never cuts a label, in any language and at any width: as many segments to a row
        as the widest label fits in (the control's own padding included), the rest in further rows."""
        from . import ui_kit, ui_tokens
        size = ui_tokens.TYPE_SMALL * b.s
        widest = max(ui_kit.measure(b.view, str(label), size) for _value, label in segments)
        per_row = max(1, min(len(segments), int(b.inner // (widest + 28 * b.s))))
        for start in range(0, len(segments), per_row):
            row = segments[start:start + per_row]
            if start:
                b.gap(6)
            b.segmented(action, row, chosen, width=b.inner * len(row) / per_row)

    def _compose(self, view, scale, region_w, ui):
        b = kit.Builder(view, scale, min(WIDTH * scale, region_w - 40 * scale), ui, padding=24)
        b.heading(iface_(TITLE), 17)
        b.paragraph(iface_(SUBTITLE), 12.5, kit.MUTED)
        b.gap(12)
        self._choices(b, "page", [(key, iface_(label)) for key, label in PAGES], self.page)
        b.gap(10)
        getattr(self, "_" + self.page)(b)
        if self.error:
            b.gap(10)
            b.notice(ERROR, self.error)
        b.close_button("close")
        return b

    def _panels(self, b):
        b.paragraph(iface_(ON_MESH, name=self.mesh) if self.mesh else iface_(NO_MESH), 13, kit.MUTED, role="label")
        self._steps(b, "faces", FACES, self.state["faces"])
        for action, label, table in (("size", SIZE, SIZES), ("depth", DEPTH, DEPTHS), ("greebles", GREEBLE, GREEBLES)):
            self._label(b, label)
            self._steps(b, action, table, self.state[action])
        b.gap(14)
        b.buttons([("apply", "panels", iface_(ADD_PANELS), "primary", self.ready())])

    def _pieces(self, b):
        b.paragraph(iface_(ON_MESH, name=self.mesh) if self.mesh else iface_(NO_MESH_PIECES), 13, kit.MUTED, role="label")
        self._steps(b, "faces", FACES, self.state["faces"])
        b.gap(8)
        kind = self.state["piece_kind"]
        self._steps(b, "piece_kind", KINDS, kind)
        if kind == "FASTENERS":
            rows = (("head", HEAD, HEADS), ("layout", LAYOUT, LAYOUTS))
        elif kind == "GRILLE":
            rows = (("grille", PATTERN, GRILLES),)
        else:
            rows = (("cloth", PATTERN, CLOTHS),)
        for action, label, table in rows + (("piece_size", PIECE_SIZE, SIZES),):
            self._label(b, label)
            self._steps(b, action, table, self.state[action])
        b.gap(14)
        b.buttons([("apply", "pieces", iface_(ADD_PIECES[kind]), "primary", self.ready())])

    def _names(self):
        names = self.anchors[0]
        for name in self.anchors[1:4]:
            names = iface_(LIST, list=names, item=name)
        return names + ("…" if len(self.anchors) > 4 else "")

    def _cables(self, b):
        if len(self.anchors) > detail_spec.MAX_ANCHORS:
            line = iface_(TOO_MANY_ANCHORS, most=detail_spec.MAX_ANCHORS)
        else:
            line = iface_(BETWEEN, names=self._names()) if len(self.anchors) >= 2 else iface_(NO_ANCHORS)
        b.paragraph(line, 13, kit.MUTED)
        self._label(b, STYLE)
        self._steps(b, "style", STYLES, self.state["style"])
        self._label(b, COUNT)
        self._steps(b, "count", COUNTS, self.state["count"])
        if self.state["style"] == "CABLE":
            self._label(b, SAG)
            self._steps(b, "sag", SAGS, self.state["sag"])
        else:
            self._label(b, ROUTE)
            self._steps(b, "route", ROUTES, self.state["route"])
        b.gap(14)
        b.buttons([("apply", "cables", iface_(ADD_CABLES), "primary", self.ready())])

    def _kit(self, b):
        b.paragraph(iface_(KIT_BODY), 13, kit.MUTED)
        b.gap(8)
        b.paragraph(iface_(KIT_GROUPS), 12.5)
        b.gap(14)
        b.buttons([("apply", "kit", iface_(ADD_KIT), "primary", True)])

    def _done(self, view, scale, region_w, ui):
        b = kit.Builder(view, scale, min(360 * scale, region_w - 40 * scale), ui, padding=20)
        b.heading(iface_(TITLE), 16)
        b.paragraph(self.result, 13)
        if self.page != "kit":
            b.gap(6)
            b.paragraph(iface_(TWEAK if self.made else TWEAK_UNSEEDED), 12, kit.MUTED)
        if self.error:   # A New Seed refusal, shown where the person clicked it.
            b.gap(8)
            b.notice(ERROR, self.error)
        b.gap(12)
        left = [("reseed", None, iface_(NEW_SEED), "secondary", True)] if self.made else []
        b.buttons([("close", None, iface_(DONE), "primary", True)], left=left)
        b.close_button("close")
        return b

    # -- input ---------------------------------------------------------------------------------------------
    def act(self, action, value, host):
        if action in {"close", "dismiss", "done"}:
            host.close("done")
            return
        if action == "page":
            self.page, self.error = value, ""
        elif action == "reseed" and self.made:
            self._reseed(host)
        elif action in self.state:
            self.state[action] = value
        elif action == "apply" and self.ready():
            self._apply(value or self.page, host)   # Return arrives without a value: the page shown.
        self._version += 1
        host.redraw()

    def _apply(self, page, host):
        gone = self.gone(page)
        if gone is not None:   # Never another object that took its name.
            self.result, self.error = None, iface_(GONE, name=gone)
            return
        import bpy
        from . import detail_kit, detail_ui
        try:
            with self.in_launch(bpy, host.window()):
                if page == "panels":
                    self.result = self._apply_panels(bpy, detail_ui)
                elif page == "pieces":
                    self.result = self._apply_pieces(bpy)
                elif page == "cables":
                    anchors = self.anchors_shown(bpy)   # By identity, each in the launch layer, before any mode change.
                    if bpy.context.mode != "OBJECT":
                        bpy.ops.object.mode_set(mode="OBJECT")
                    receipt = detail_ui.apply_cables(bpy.context, anchors, (), cable_params(self.state))
                    self.made = (receipt["object"], detail_ui.detail_system.CABLES_MODIFIER)
                    self._bind(bpy)
                    self.result = detail_counts.cables(receipt["runs"], len(receipt["anchors"]))
                else:
                    done = detail_kit.add_kit()
                    self.result = detail_counts.kit(len(done["added"]), len(done["present"]))
                bpy.ops.ed.undo_push(message="Detail Kit")  # i18n: undo history entry, named in English
            self.error = ""
        except detail_spec.DetailError as error:
            self.result, self.error = None, refusal_text(error, self.mesh, page)
        except Exception:   # Not a refusal the kit foresaw: the person still gets a sentence, the log the detail.
            import traceback
            traceback.print_exc()
            self.result, self.error = None, iface_(FAILED)
            with bpy.context.temp_override(window=host.window()):   # Its own step: Ctrl+Z undoes only this.
                bpy.ops.ed.undo_push(message="Detail Kit (failed)")  # i18n: undo history entry, named in English

    def _apply_panels(self, bpy, detail_ui):
        from . import detail_system
        obj = self.mesh_object()   # Held by identity: never another object of its name.
        params, size_scale, depth_share = panel_params(self.state)
        detail_system.check_local(obj)   # Before the mode changes: a refusal leaves the person where they were.
        if bpy.context.mode != "OBJECT":   # Any other mode's Undo step holds less than the whole file; stays out.
            bpy.ops.object.mode_set(mode="OBJECT")
        if obj is not None and obj.type == "MESH":
            faces = detail_system.input_faces(obj, bpy.context.evaluated_depsgraph_get())
            chosen = detail_system.chosen_faces(obj, detail_spec.check_panels(params), faces)
            if chosen.any():
                size = detail_spec.auto_panel_size(float(faces["area"][chosen].sum())) * size_scale
                params.update(panel_size=size, depth=size * depth_share)
        receipt = detail_ui.apply_panels(bpy.context, obj, params)
        self.made = (receipt["object"], receipt["modifier"])
        self._bind(bpy)
        return detail_counts.panels(receipt["panels"], receipt["greebles"], receipt["object"])

    def _apply_pieces(self, bpy):
        """Fasteners, a grille or cloth on the card's mesh: the automatic sizes scaled by Size."""
        from . import detail_pieces_spec, detail_pieces_system, detail_pieces_ui, detail_system
        obj = self.mesh_object()
        params, scale = piece_params(self.state)
        detail_system.check_local(obj)   # Before the mode changes: a refusal leaves the person where they were.
        checked = detail_pieces_spec.check_pieces(params)
        if bpy.context.mode not in {"OBJECT", "EDIT_MESH"}:   # Any other mode's Undo step holds less: it stays out.
            bpy.ops.object.mode_set(mode="OBJECT")
        with detail_pieces_ui.in_object_mode(bpy.context):   # A refusal from here on goes back to Edit Mode.
            if obj is not None and obj.type == "MESH":
                faces = detail_system.input_faces(obj, bpy.context.evaluated_depsgraph_get())
                chosen = detail_system.chosen_faces(obj, checked, faces)
                if chosen.any():
                    import numpy as np
                    auto = detail_pieces_spec.resolve_pieces(checked, float(np.median(faces["area"][chosen])))
                    for key in detail_pieces_system.SCALED[params["kind"]]:
                        params[key] = auto[key] * scale
            receipt = detail_pieces_ui.apply_pieces(bpy.context, obj, params)
        # A grille has no seed: nothing for New Seed to reshuffle.
        self.made = (receipt["object"], receipt["modifier"]) if receipt["kind"] != "GRILLE" else None
        self._bind(bpy)
        return detail_counts.pieces(receipt["kind"], receipt["pieces"], receipt["object"])

    def _bind(self, bpy):
        """Remember exactly what this Add made: its object (session_uid), its modifier (persistent_uid, unique on
        the object while it exists: a duplicate gets its own) and its group (session_uid). Never by name: a name can
        be reused, and a rename should not lose the card."""
        from . import card_scene   # The object Add just made, in the card's scene: never a namesake elsewhere.
        obj = getattr(card_scene.scene_of(self), "objects", bpy.data.objects).get(self.made[0]) if self.made else None
        mod = obj.modifiers.get(self.made[1]) if obj is not None else None
        group = mod.node_group if mod is not None and mod.type == "NODES" else None
        # Not the modifier's address: an undo re-reads the object and moves it, which would orphan a live card. A
        # modifier that later takes over the removed one's uid and this group is the one detail holding it; the
        # receipt then follows its names (below).
        self.made_ids = ((obj.session_uid, mod.persistent_uid, group.session_uid) if group is not None else None)

    def _made_now(self, bpy):
        """The object and modifier this Add made, found by identity (wherever they are now named), or None."""
        if not self.made_ids:
            return None, None
        obj_uid, mod_uid, _group_uid = self.made_ids
        obj = next((o for o in bpy.data.objects if o.session_uid == obj_uid), None)
        mod = next((m for m in obj.modifiers if m.persistent_uid == mod_uid), None) if obj is not None else None
        return obj, mod

    def _reseed(self, host):
        """New Seed on the result: the next seed on what Add made, one Undo step; the counts read again."""
        import bpy
        from . import detail_system
        obj, mod = self._made_now(bpy)
        if obj is None:
            self.made, self.error = None, iface_(REFUSALS["missing_object"])
            return
        if mod is None or mod.type != "NODES":   # Removed or replaced: nothing of this Add's to reseed.
            self.error = iface_(STALE)
            return
        name, modifier = obj.name, mod.name
        if not mod.show_viewport:   # Its facts would be another modifier's: nothing changes.
            self.error = iface_(PIECES_REFUSALS["modifier_off"], name=modifier)
            return
        import json
        from . import detail_pieces_spec
        from .detail_ui import RECEIPT_PROPERTY
        group = obj.modifiers[modifier].node_group
        try:   # The receipt this result card made, checked before anything changes.
            receipt = json.loads(group.get(RECEIPT_PROPERTY, "{}")) if group is not None else None
        except ValueError:
            receipt = None
        own = group is not None and self.made_ids == (obj.session_uid, mod.persistent_uid, group.session_uid)
        if not own or not isinstance(receipt, dict) or (self.page == "pieces" and receipt.get("kind")
                                                        not in detail_pieces_spec.KINDS):
            self.error = iface_(STALE)   # Its group was replaced (by another Add's or a bare one): nothing changes.
            return
        old = detail_system.get_input(obj, modifier, "Seed")
        seed = (old + 1) % (2 ** 31 - 1)
        receipt["seed"] = seed   # The receipt a script reads back follows what the modifier now holds,
        if self.page != "cables":   # under the names its object and modifier have now (a rename keeps the card).
            receipt.update(object=name, modifier=modifier)
        with bpy.context.temp_override(window=host.window()):
            try:   # Any failure from the seed's write to the receipt's storage puts the seed back.
                detail_system.set_inputs(obj, modifier, {"Seed": seed})
                if self.page == "panels":
                    facts = detail_system.panel_facts(obj, bpy.context.evaluated_depsgraph_get())
                    receipt.update(panels=facts["panels"], greebles=facts["greebles"], roles=facts["roles"],
                                   bounds=facts["bounds"], capped=facts["capped"])
                    result = detail_counts.panels(facts["panels"], facts["greebles"], name)
                elif self.page == "pieces":
                    from . import detail_pieces_ui   # This modifier's own facts, wherever it sits now.
                    receipt = detail_pieces_ui.refresh(bpy.context, obj, modifier, receipt)
                    result = detail_counts.pieces(receipt.get("kind"), receipt["pieces"], name)
                else:   # Cables: the seed alone, as the Detail Kit reseeds them (their counts do not change).
                    result = self.result
                group[RECEIPT_PROPERTY] = json.dumps(receipt, allow_nan=False)
            except Exception as error:   # noqa: BLE001  Refused or failed: the seed and receipt stay as they were.
                detail_system.set_inputs(obj, modifier, {"Seed": old})
                self.error = (refusal_text(error, name, self.page) if isinstance(error, detail_spec.DetailError)
                              else iface_(FAILED))
                return
            changed = any(check.get("name") == "input_unchanged" and not check.get("passed")
                          for check in receipt.get("checks", ()))
            self.result, self.error = result, iface_(INPUT_CHANGED, name=name) if changed else ""
            bpy.ops.ed.undo_push(message="Detail Kit seed")  # i18n: undo history entry, named in English


def refusal_text(error, name, page=None):
    """A refusal as the person reads it: the card's own sentence for its reason (the Pieces page's where it has
    one), else a general one (the operator's English words are for the agent)."""
    reason = (getattr(error, "details", None) or {}).get("reason")
    if page == "pieces" and reason in PIECES_REFUSALS:
        return iface_(PIECES_REFUSALS[reason], name=name or "")
    if reason in REFUSALS:
        return iface_(REFUSALS[reason], name=name or "", most=detail_spec.MAX_ANCHORS)
    return iface_(REFUSED)


def open_card(context, page, report=None):
    """Open the card on ``page`` (None: Panels on a mesh, else Cables when objects are selected), its mesh and anchors
    from one scene (``card_scene.resolve``); a refusal goes to ``report`` (an operator's) and opens nothing."""
    from . import card_host, card_scene, detail_ui
    if card_host.is_active(KIND):
        return
    try:
        scope = card_scene.resolve(context)
        active = scope.active()
        mesh = active if active is not None and active.type == "MESH" else None   # Objects: held by identity.
        chosen = [obj for obj in scope.selected() if obj.type != "CAMERA"]
        scope.take([mesh, *chosen])
    except card_scene.Refused as why:
        if report is not None:
            report({"ERROR"}, str(why))
        return
    anchors = list(detail_ui.order_along(chosen))
    if page is None and len(anchors) >= 2:
        page = "cables"
    card_host.request(DetailCard(page, mesh, anchors), scope=scope)
    card_host.pump(lambda: True)
