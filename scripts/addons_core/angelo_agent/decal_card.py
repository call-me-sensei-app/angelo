# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Decals card (``card_host``): pick a library decal and place it by hand, or bake a host's decals down.

Contract: doc/angelo/decals.rst, "The card". Opened by ``angelo.decals`` (the chat bar's + menu > Model > Decals,
F3). Drawn with ``card_kit``:

* **pick**: the library as a grid of picture tiles (``ui_kit_rows.draw_picture_tile``: hover, pressed, focus ring,
  the chosen one outlined) in three groups (Relief, Signs, Wear); the arrow keys move the choice, Tab reaches every
  tile and button, Return places. The chosen item's name and how the hand tool works. **Place on a Surface** closes
  the card and starts ``angelo.decal_place``'s hand tool. With no mesh in the scene the card says to add one and
  Place is off. When the active mesh carries decals: **Bake into Textures** at a size, or **Show Decals Again**.
* **baking**: a progress bar and "Baking N of M", Cancel; the scene is untouched until the last step.
* **Your Pictures**: the person's own pictures (``decal_images``) as tiles; **Add Pictures…** picks one or many PNG, JPEG or
  OpenEXR files; the chosen picture's use (colours, relief, normal map, material mask) and where it shows (its mask);
  **Place All on <mesh>** puts every picture on the mesh at once as a set (in rows, at one pixel density).
* a bake's result (or its refusal, with the fix) stays as a notice until the next action.

Thumbnails are drawn once per card from ``decal_art`` at tile size, never from file images. Everything Blender is
imported inside the functions that need it, so the card's state and layout are host-tested.
"""

from . import card_fold, card_keep_clear, card_kit as kit, studio_card_controls as ctrl
from . import decal_spec
from .ui_text import iface_, is_rtl, n_, plural_

WIDTH, COLUMNS = 540, 5
TITLE = n_("Decals")
SUBTITLE = n_("Labels, panel lines, bolts and wear that sit on any surface and shade like it. The surface and its "
              "UVs stay as they are.")
GROUPS = (("NORMAL", n_("Relief")), ("IMAGE", n_("Signs")), ("MATERIAL", n_("Wear")), ("OWN", n_("Your Pictures")))
ADD_PICTURES = n_("Add Pictures…")
REMOVE_PICTURE = n_("Remove Picture")
PLACED_SOME = n_("Some pictures weren't placed")
PICTURE_MISSING = n_("Its picture's file is missing: relink it in File > External Data")
PLACE_ALL = n_("Place All on {host}")
HOST_GONE = n_("{host} is no longer in the file")
NO_PICTURES = n_("Your own PNG, JPEG or OpenEXR pictures become decals here. Add one or many at once, or drop them on "
                 "a model in the 3D view.")
USE_LABELS = (("COLOR", n_("Colors")), ("RELIEF", n_("Relief")), ("NORMAL_MAP", n_("Normal Map")),
              ("MASK", n_("Material Mask")))
MASK_LABEL = n_("Where it shows")
MASK_LABELS = (("AUTO", n_("Automatic")), ("ALPHA", n_("Transparency")), ("LUMINANCE", n_("Light Parts")),
               ("DARK", n_("Dark Parts")), ("NONE", n_("Whole Picture")))
RELIEF_MASKS = ("AUTO", "ALPHA", "NONE")
PLACE, CLOSE, CANCEL = n_("Place on a Surface"), n_("Close"), n_("Cancel")
PLACE_HINT = n_("Click surfaces to place it. Wheel: size. Ctrl+wheel: rotate. C/W: Planar/Conform. [/]: Angle. Alt+[/]: Fade. Esc: done.")
PROJECTION_LABELS = (("PLANAR", n_("Planar")), ("CONFORM", n_("Conform Wrap")))
PROJECTION_HINT = n_("Conform Wrap unfolds across curved pipes, bottles and corrugated walls without stretching.")
WRAP_ANGLE_LABEL = n_("Wrap Angle")
CREASE_STOP_LABEL = n_("Crease Stop")
FACING_FADE_LABEL = n_("Facing Fade")
SLIDER_SPECS = {
    "angle": ("angle", 1.0, 180.0, 5.0),
    "crease": ("crease", 0.0, 180.0, 5.0),
    "fade": ("fade", 0.0, 60.0, 5.0),
}
NO_SURFACE = n_("Add a mesh first: decals sit on a mesh's surface.")
NO_SURFACE_TITLE = n_("Nothing to place on")
BAKE, UNBAKE = n_("Bake into Textures"), n_("Show Decals Again")
BAKING = n_("Baking {done} of {total}…")
COULD_NOT = n_("That didn't work")
SIZES = (1024, 2048, 4096)
ERROR, SUCCESS, WARN = "error", "success", "warn"   # i18n: notice kinds (ui_kit_status), never shown
SESSION = {"folded": None, "projection": "PLANAR", "angle": 80.0, "crease": 75.0, "fade": 0.0}   # Kept for the session.
ARROWS = {"LEFT_ARROW": -1, "RIGHT_ARROW": 1, "UP_ARROW": "row-", "DOWN_ARROW": "row+"}   # A row: the grid's columns.


class DecalCard(kit.BaseCard):
    kind, priority, cancel_action, default_action, outside_dismisses = "decals", 50, "close", "place", True
    modal = True
    # Placing works on its mesh in its window's scene: only while that is the card's own (card_scene).
    # Bake sets its scene's engine and samples and hides decals in its view layer; Show Decals Again shows them.
    scene_actions = frozenset({"place", "place_all", "bake", "unbake"})

    def __init__(self, host_name, decal_count, baked, place, bake, unbake, thumbnails=None, has_surface=True,
                 cancel_bake=None, pictures=None, start="", host=None):
        """``place(item_id, card)`` starts the hand tool once the card closes (returns why it cannot, or None); ``bake(host, size, card)`` starts a stepped bake that reports
        through ``progress``/``finished`` (returns an error text or None); ``cancel_bake()`` stops it, leaving the
        host as it was; ``unbake(host, card)``; ``thumbnails()`` gives ``{item id: painter}`` when the card opens.
        ``pictures``: the person's own pictures (``decal_ui.Pictures``: ``listed()`` [(item, chosen mask)],
        ``choose(item id, use, mask)``, ``remove(item id)``, ``painter(item)``, ``add()``, ``place_all(host) ->
        (status, text)``, status ``placed``, ``partly`` or ``refused``). Its tiles are made the first time Your
        Pictures shows, never for the library pages. ``host``: the mesh itself, held by identity
        (``live_target.object_ref``) and handed to ``bake``, ``unbake`` and ``place_all``; without it (a stand-in),
        its name is."""
        from . import live_target
        self._host_name, self._host = host_name, (live_target.object_ref(host) if host is not None else None)
        self.count, self._baked, self.has_surface = decal_count, baked, has_surface
        self._place, self._bake, self._unbake, self._thumbnails = place, bake, unbake, thumbnails
        self._cancel_bake, self._pictures = cancel_bake, pictures
        self.own, self.select_open = [], False   # [(item, chosen mask)] of the person's pictures; the mask menu.
        self.warning, self._own_read = "", False
        self._placed_all = None   # (host, pictures) a Place All placed in part: never placed twice.
        self._start = start   # The item to show first (a picture just added), once its pictures are read.
        self.group, self.item = "NORMAL", "panel_line"
        self.projection = SESSION.get("projection", "PLANAR")
        self.angle = float(SESSION.get("angle", 175.0 if self.projection == "CONFORM" else 80.0))
        self.crease = float(SESSION.get("crease", 75.0))
        self.fade = float(SESSION.get("fade", 0.0))
        self.size, self.error, self.done = 2048, "", ""
        self.phase, self.step = "pick", (0, 1)
        self.painters, self._version = {}, 0
        self._screen = card_keep_clear.NOTHING   # What the card keeps in view, read as it draws.
        self.fold = card_fold.Fold(SESSION["folded"])   # Folded to its title when open it would hide the mesh (CK-1).

    @property
    def baked(self):
        """Read from the mesh's own bake record, so it is right after an Undo or Redo (a stand-in: as it was told)."""
        return self._is_baked(self._host() if self._host is not None else None)

    def _is_baked(self, held):
        if held is None:
            return self._baked
        from . import decal_bake_records
        return decal_bake_records.UNBAKED in held

    @baked.setter
    def baked(self, value):
        self._baked = value

    @property
    def host(self):
        """The mesh's current name (it is held by identity), or the name it had once it is gone."""
        held = self._host() if self._host is not None else None
        return held.name if held is not None else self._host_name

    def _target(self):
        """What the actions act on: the mesh itself (None once it is gone; the card then says so), or a stand-in's
        name."""
        if self._host is None:
            return self._host_name
        held = self._host()
        if held is None:
            self.error = iface_(HOST_GONE, host=self._host_name)
        return held

    def opened(self, host):
        self.painters = self._thumbnails() if self._thumbnails else {}
        if self._start:
            self._read_own()
            if any(item.id == self._start for item, _mask in self.own):
                self.group, self.item = "OWN", self._start

    def _read_own(self):
        """The person's pictures and their tiles, read the first time Your Pictures shows."""
        if self._own_read or self._pictures is None:
            return
        self._own_read = True
        self.own = self._pictures.listed()
        self.painters.update({item.id: self._pictures.painter(item) for item, _mask in self.own})

    def closed(self, how):
        if self.phase == "baking" and self._cancel_bake:
            self._cancel_bake()
        self.painters = {}

    def version(self):
        # The host's screen rect (rounded, so a small orbit keeps the layout): the card moves aside when the view does.
        held = self._host() if self._host is not None else None
        target = (self._host_name or None) if self._host is None else held
        self._screen = card_keep_clear.view_screen((target,) if target is not None else ())
        return (self._version, self.group, self.item, self.projection, self.angle, self.crease, self.fade, self.size,
                self.error, self.done, self._is_baked(held), self.phase,
                self.step, len(self.painters), self._screen, self.fold.folded, self.select_open, self.warning)

    def items(self):
        if self.group == "OWN":
            return [item for item, _mask in self.own]
        return [item for item in decal_spec.LIBRARY if item.kind == self.group]

    def chosen(self):
        """The chosen item: a library item, or one of the person's pictures."""
        return decal_spec.BY_ID.get(self.item) or next((item for item, _ in self.own if item.id == self.item), None)

    def _chosen_mask(self):
        return next((mask for item, mask in self.own if item.id == self.item), "AUTO")

    # -- the bake's reports (from its timer) -----------------------------------------------------------------------
    def progress(self, done, total):
        self.step = (done, total)

    def finished(self, error=None):
        self.phase = "pick"
        self.error = error or ""
        if not error:
            self.baked, self.done = True, plural_(self.count, "Baked {count} decal into {host}'s textures",
                                                  "Baked {count} decals into {host}'s textures", host=self.host)

    # -- layout ----------------------------------------------------------------------------------------------
    def layout(self, view, region_w, region_h, scale, ui):
        """In the corner that hides least of the mesh (``card_fold``, CK-1): folded to its title when open it would hide
        more than a quarter of it in every corner, see-through while the pointer is away when open over it."""
        def build(size, folded):
            return self._build(view, size, region_w, ui, folded)
        return card_fold.layout(self.fold, build, region_w, region_h, scale, self._screen, is_rtl())

    def _build(self, view, scale, region_w, ui, folded=False):
        b = kit.Builder(view, scale, min(WIDTH * scale, region_w - 40 * scale), ui, padding=24)
        baking = self.phase == "baking"
        chosen = self.chosen()
        name = (chosen.title if chosen.image else iface_(chosen.title)) if chosen else ""
        # The title bar: folded, it says what the card holds (the chosen decal, the mesh it bakes) and opens it.
        title = card_fold.title(iface_(TITLE), [name, self.host or ""]) if folded \
            else iface_(TITLE)
        b.heading(title, 17, width=b.inner - 2 * 28 * b.s - 16 * b.s)
        b.title_handle("title", b.y + 6 * b.s, click="expand" if folded else None)
        b.collapse_button("collapse", folded)
        b.close_button("close")
        if folded:
            return b
        b.paragraph(iface_(SUBTITLE), 13, kit.MUTED, leading=1.45)
        b.gap(12)
        b.segmented("group", [(kind, iface_(label)) for kind, label in GROUPS], self.group, enabled=not baking)
        b.gap(12)
        values = [item.id for item in self.items()]
        if values:
            b.picture_tiles("pick", values, self.item, self.painters, COLUMNS, enabled=not baking)
            b.gap(10)
        elif self.group == "OWN":
            b.paragraph(iface_(NO_PICTURES), 12.5, kit.MUTED, leading=1.4)
            b.gap(10)
        if chosen is not None and (self.group == "OWN") == bool(chosen.image):
            b.paragraph(name, 14, kit.TEXT, leading=1.4)
            b.paragraph(iface_(PLACE_HINT), 12.5, kit.MUTED, leading=1.4)
            if chosen.missing:
                b.paragraph(iface_(PICTURE_MISSING), 12.5, kit.MUTED, leading=1.4)
            elif chosen.image:
                self._picture_choices(b, chosen, baking)
        b.gap(8)
        b.segmented("projection", [(code, iface_(label)) for code, label in PROJECTION_LABELS],
                    self.projection, enabled=not baking)
        if self.projection == "CONFORM":
            b.gap(4)
            b.paragraph(iface_(PROJECTION_HINT), 11.5, kit.MUTED, leading=1.35)
            b.gap(4)
            b.slider("slider", "angle", iface_(WRAP_ANGLE_LABEL), self.angle, 1.0, 180.0, unit="°")
            b.gap(2)
            b.slider("slider", "crease", iface_(CREASE_STOP_LABEL), self.crease, 0.0, 180.0, unit="°")
            b.gap(2)
            b.slider("slider", "fade", iface_(FACING_FADE_LABEL), self.fade, 0.0, 60.0, unit="°")
        if self.group == "OWN":
            b.gap(10)
            own_buttons = [("add_pictures", None, iface_(ADD_PICTURES), "secondary", not baking)]
            if chosen is not None and chosen.image:
                own_buttons.append(("remove_picture", None, iface_(REMOVE_PICTURE), "secondary", not baking))
            if len(self.own) > 1 and self.host:
                own_buttons.append(("place_all", None, iface_(PLACE_ALL, host=self.host), "secondary",
                                    self.has_surface and not baking and self._placed_all != self._batch()))
            b.buttons(own_buttons, align="left")
        if not self.has_surface:
            b.gap(10)
            b.notice(WARN, iface_(NO_SURFACE_TITLE), iface_(NO_SURFACE))
        if self.host and (self.count or self.baked):   # A live record offers Show Decals Again, decals gone or not.
            b.gap(10)
            b.rule()
            b.gap(10)
            if baking:
                done, total = self.step
                b.paragraph(iface_(BAKING, done=done, total=total), 12.5, kit.MUTED, leading=1.4)
                b.gap(4)
                b.progress(done / max(total, 1))
                b.gap(8)
                b.buttons([("cancel_bake", None, iface_(CANCEL), "secondary", True)], align="left")
            elif self.baked:
                b.buttons([("unbake", None, iface_(UNBAKE), "secondary", True)], align="left")
            else:
                b.paragraph(plural_(self.count, "{count} decal on {host}: bake it into its color, roughness, metallic "
                                    "and normal maps for export.", "{count} decals on {host}: bake them into "
                                    "its color, roughness, metallic and normal maps for export.", host=self.host),
                            12.5, kit.MUTED, leading=1.4)
                b.gap(6)
                b.segmented("size", [(str(size), "%dK" % (size // 1024)) for size in SIZES], str(self.size))
                b.gap(8)
                b.buttons([("bake", None, iface_(BAKE), "secondary", True)], align="left")
        if self.error:
            b.gap(10)
            b.notice(ERROR, iface_(COULD_NOT), self.error)
        elif self.warning:
            b.gap(10)
            b.notice(WARN, iface_(PLACED_SOME), self.warning)
        elif self.done and self.baked:   # Its notice follows the record (an Undo takes the bake away).
            b.gap(10)
            b.notice(SUCCESS, self.done)
        b.gap(14)
        b.buttons([("close", None, iface_(CLOSE), "secondary", not baking),
                   ("place", None, iface_(PLACE), "primary",
                    chosen is not None and self.has_surface and not baking and not chosen.missing
                    and (self.group == "OWN") == bool(chosen.image))])
        return b

    def _picture_choices(self, b, chosen, baking):
        """The chosen picture's use and where it shows (only the masks its use takes)."""
        b.gap(8)
        b.segmented("use", [(use, iface_(label)) for use, label in USE_LABELS], chosen.use, enabled=not baking)
        b.gap(8)
        masks = [(mask, iface_(label)) for mask, label in MASK_LABELS
                 if chosen.use not in ("RELIEF", "NORMAL_MAP") or mask in RELIEF_MASKS]
        values = [mask for mask, _label in masks]
        mask = self._chosen_mask()
        b.select("mask_open", None, masks, mask if mask in values else "AUTO",
                 open=lambda: self.phase == "pick" and not self.fold.folded and self.select_open,
                 label=iface_(MASK_LABEL), option_action="mask", enabled=not baking, close_action="mask_close")

    def _batch(self):
        return self.host, tuple(item.id for item, _mask in self.own)

    def _choose(self, use=None, mask=None):
        """Store a picture's use or mask (the image keeps them for its next decals) and redraw its tile."""
        chosen = self.chosen()
        if chosen is None or not chosen.image or chosen.missing or self._pictures is None:
            return
        use = use or chosen.use
        mask = mask or self._chosen_mask()
        if use in ("RELIEF", "NORMAL_MAP") and mask not in RELIEF_MASKS:
            mask = "AUTO"
        self.own = self._pictures.choose(chosen.id, use, mask)
        updated = next((item for item, _ in self.own if item.id == chosen.id), None)
        if updated is not None:
            self.painters[updated.id] = self._pictures.painter(updated)

    # -- input -----------------------------------------------------------------------------------------------
    def key_event(self, event, host):
        """The arrow keys move the choice through the grid (mirrored with the layout in a right-to-left language)."""
        if self.phase == "baking" or self.fold.folded:
            return False
        if self.select_open:
            if event.type in {"ESC", "TAB"}:
                self.select_open = False
                self._version += 1
            return True   # An open mask dropdown owns every key (never moves the grid beneath it).
        step = ARROWS.get(event.type)
        values = [item.id for item in self.items()]
        if step is None or self.phase == "baking" or not values:
            return False
        if step in ("row-", "row+"):
            step = COLUMNS if step == "row+" else -COLUMNS
        elif is_rtl():
            step = -step
        index = values.index(self.item) if self.item in values else 0
        self.item = values[min(max(index + step, 0), len(values) - 1)]
        self._version += 1
        return True

    def act(self, action, value, host):
        if action in {"collapse", "expand"} or (action == "title" and value == "expand"):
            self.fold.toggle()       # The chevron, or the folded title row: the person's choice stands, this session.
            self.select_open = False
            SESSION["folded"] = self.fold.folded
        elif action == "title":
            return                   # A press on the open title bar: nothing to do.
        elif action == "group":
            self.group, self.select_open = value, False
            if value == "OWN":
                self._read_own()
            items = self.items()
            self.item = items[0].id if items else ""
        elif action == "pick":
            self.item, self.select_open = value, False
        elif action == "projection":
            self.projection = value if value in ("PLANAR", "CONFORM") else "PLANAR"
            if self.projection == "CONFORM" and abs(self.angle - 80.0) < 1e-3:
                self.angle = 175.0
            elif self.projection == "PLANAR" and self.angle > 89.9:
                self.angle = 80.0
            self.fade = min(self.fade, self.angle)
            SESSION["projection"], SESSION["angle"], SESSION["fade"] = self.projection, self.angle, self.fade
        elif ctrl.step_slider(self, action, value, SLIDER_SPECS):
            self.fade = min(self.fade, self.angle)
            SESSION["angle"], SESSION["crease"], SESSION["fade"] = self.angle, self.crease, self.fade
        elif action == "use":
            self.select_open = False
            self._choose(use=value)
        elif action == "mask_open":
            self.select_open = not self.select_open
        elif action == "mask_close":
            self.select_open = False
        elif action == "mask":
            self.select_open = False
            self._choose(mask=value)
        elif action == "remove_picture":
            if self.phase == "baking" or self._pictures is None or self.chosen() is None:
                return
            values = [item.id for item in self.items()]
            index = values.index(self.item) if self.item in values else 0
            self.own = self._pictures.remove(self.item)
            remaining = [item.id for item in self.items()]
            self.item = remaining[min(index, len(remaining) - 1)] if remaining else ""
            self.select_open = False
        elif action == "add_pictures":
            if self.phase == "baking" or self._pictures is None:
                return
            host.close("done")
            self._pictures.add()
            return
        elif action == "place_all":
            if self.phase == "baking" or self._pictures is None or self._placed_all == self._batch():
                return
            self.error, self.done, self.warning = "", "", ""
            target = self._target()
            if target is not None:
                try:
                    status, text = self._pictures.place_all(
                        target, projection=self.projection, angle=self.angle, crease=self.crease, fade=self.fade,
                    )
                except TypeError:
                    status, text = self._pictures.place_all(target)
            else:
                status, text = ("refused", self.error)
            if status == "refused":
                self.error = text
            elif status == "partly":
                self.warning = text   # The card stays, saying how many: the placed ones are on the mesh.
                self._placed_all = self._batch()   # Done for this set on this mesh: a second click repeats nothing.
            else:
                host.close("done")
                return
        elif action == "size":
            self.size = int(value)
        elif action == "place":
            if not self.has_surface or self.phase == "baking":
                return
            if self.chosen() is None or self.chosen().missing:
                return
            why = self._place(self.item, self)   # Checked before the card closes: a refusal stays on it.
            if why:
                self.error = why
                self._version += 1
                return
            host.close("done")
            return
        elif action == "bake":
            self.error, self.done = "", ""
            target = self._target()
            error = self._bake(target, self.size, self) if target is not None else self.error
            if error:
                self.error = error
            else:
                self.select_open = False
                self.phase, self.step = "baking", (0, 1)
        elif action == "cancel_bake":
            if self._cancel_bake:
                self._cancel_bake()
            self.phase = "pick"
        elif action == "unbake":
            target = self._target()
            error = self._unbake(target, self) if target is not None else self.error
            if error:
                self.error = error
            else:
                self.error, self.baked, self.done = "", False, ""
        elif action in {"close", "dismiss"}:
            if self.phase == "baking":
                return
            host.close("closed")
            return
        self._version += 1
        host.redraw()
