# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Pixel Art card (doc/angelo/pixel_art.rst, "By hand"): what a person sets up, then what came out.

Opened by ``angelo.pixel_art`` (chat bar + > Model > Pixel Art, F3) on the active mesh. Compose, centred in the 3D
view, or beside the mesh when that hides less of it: the pixel size in words people use (pixels per metre, and how big
one pixel is on the model), the palette (Automatic from the Current Look, or a palette of the file), the number of
colours (greyed while a palette brings its own), Start from, Shading, the UVs behind a disclosure, Start Painting, and
Make Pixel Art. A refusal stays on the card in the person's language. Done, in the corner that hides none of Angelo's
overlays and least of the mesh (``card_keep_clear``): the texture itself drawn texel for texel, its palette as
swatches, its size and colours, and Export, Paint and Done; compact (a small texture beside the facts) when the full
card would hide the mesh in every corner or would scroll, so the result stays in view on a short or narrow window
(2.2.0 UI/UX audit PX-7). When even the compact card would hide more than a quarter of the mesh in every corner, it
opens folded to its title bar ("Pixel Art · Crate"), which opens it with a click (``card_fold``, CK-1); the person's
fold or open stands. The texture is an item of the card (``pixel_art_well``), so it scrolls and clips with it.

The card holds no Blender data: ``actions`` (``pixel_art_ui.CardActions``) runs the set-up, starts painting, exports
and paints the thumbnail, so the card's state and layout stay host-testable; ``actions.screen()``, when it has one,
reads the keep-clear rects and the mesh's screen rect as the card draws.
"""

from . import card_fold, card_keep_clear as keep
from . import card_kit as kit
from . import ui_kit, uv_layout_refusals
from .ui_text import iface_, language, n_

KIND = "pixel_art"
WIDTH, CORNER_WIDTH = 460, 380
THUMB, THUMB_COMPACT = 168, 88
SWATCH, SWATCHES_PER_ROW, SHOWN_SWATCHES = 7, 16, 64
SIZES = (8, 16, 32, 64, 128)
COLOURS = (4, 8, 16, 32, 64)

TITLE = n_("Pixel Art")
SUBTITLE = n_("{name}: even texel density per UV island, in the colors of one palette")
NO_MESH = n_("Select a mesh to turn it into pixel art")
PIXEL_SIZE = n_("Pixel size")
PIXEL_STEP = n_("{size} cm")   # One step of Pixel size: how big one pixel is on the model.
PIXEL_CAPTION = n_("{count} pixels per metre: one pixel is {size} cm on the model")
PALETTE = n_("Palette")
AUTOMATIC = n_("Automatic from the Current Look")   # A list entry: Title Case (UI house rule)
COLOURS_LABEL = n_("Colors")
COLOURS_FROM_PALETTE = n_("The palette brings its own colors")
START_FROM = n_("Start from")
LOOK, BLANK = n_("Current Look"), n_("Blank")
SHADING = n_("Shading")
LIT, FLAT = n_("Lit"), n_("Flat")
UVS = n_("UVs")
UNWRAP = n_("Unwrap")
SMART, SEAMS, KEEP = n_("Smart Project"), n_("From Seams"), n_("Keep UVs")
SNAP = n_("Snap")
ISLANDS, CORNERS, NONE = n_("Islands"), n_("Every Corner"), n_("None")
START_PAINTING = n_("Start Painting")   # A toggle: Title Case like Blender's controls (UI house rule)
START_PAINTING_CAPTION = n_("Texture Paint with the Pixel Pencil, once it is made")
MAKE, CANCEL = n_("Make Pixel Art"), n_("Cancel")
DONE_TITLE = n_("Pixel art on {name}")
DONE_FACTS = n_("{width} x {height} pixels, {used} of {colours} colors, {density} pixels per metre")
EXPORT, PAINT, DONE = n_("Export…"), n_("Paint"), n_("Done")
UNWRAPS = (("SMART", SMART), ("SEAMS", SEAMS), ("KEEP", KEEP))
SNAPS = (("ISLANDS", ISLANDS), ("CORNERS", CORNERS), ("NONE", NONE))
ERROR = "error"   # i18n: a notice kind (ui_kit_status), never shown


def _well(view, rect, scale, ui, painter=None):
    """The result's texture on an inset well (its unused, transparent texels read as empty): a kit component, so the
    texture is an item that moves and clips with the card's scroll section (break-it review of v8, SHOULD-2)."""
    x, y, w, h = rect
    view.shape(x - 1, y - 1, w + 2, h + 2, kit.LINE, 7 * scale)
    view.shape(x, y, w, h, kit.INSET, 6 * scale)
    if painter is not None:
        inset = min(4 * scale, w / 4, h / 4)
        painter((x + inset, y + inset, w - 2 * inset, h - 2 * inset), getattr(view, "_alpha", 1.0))


ui_kit.register_component("pixel_art_well", _well)


def pixel_cm(count):
    """One pixel's side on the model, in centimetres, as people read it (at most one decimal: 12.5, 3.1, 0.8)."""
    return ("%.1f" % (100.0 / count)).rstrip("0").rstrip(".")


class PixelArtCard(kit.BaseCard):
    kind, priority, cancel_action, outside_dismisses = KIND, 50, "cancel", False
    scene_actions = frozenset({"make", "export", "paint"})   # Its model's scene only (card_scene.refused).

    def __init__(self, name, palettes, actions, spec=None):
        """``name``: the mesh (None: none is active); ``palettes``: the file's palettes with colours, by name;
        ``actions``: ``run(spec)`` -> receipt or raises (``template``, ``fields``) refusals, ``check()`` (raises
        Paint's refusal, a deleted launch layer, while the card is open), ``paint()``, ``export()`` and
        ``painter(receipt)`` -> the thumbnail's paint function or None."""
        self.name, self.palettes, self.actions = name, list(palettes), actions
        self.spec = dict({"density": 32, "colours": 32, "from_palette": "", "source": "LOOK", "shading": "LIT",
                          "unwrap": "SMART", "snap": "ISLANDS", "start_painting": True}, **(spec or {}))
        self.phase, self.error, self.receipt = "compose", None, None
        self.uvs_open = self.palette_open = self.unwrap_open = False
        self.painter = None
        self.screen = keep.NOTHING   # (keep-clear rects, the mesh's screen rect, edges), read in ``version``
        self.fold = card_fold.Fold()   # The result card's folded state and corner (card_fold), new for each result.

    @property
    def modal(self):
        return self.phase == "compose"

    @property
    def default_action(self):   # Return: Make Pixel Art while composing (with a mesh), Done afterwards.
        return ("make" if self.name else "cancel") if self.phase == "compose" else "done"

    def version(self):
        screen = getattr(self.actions, "screen", None)
        self.screen = screen() if screen else keep.NOTHING
        return (self.phase, tuple(sorted(self.spec.items())), self.error, self.uvs_open, self.palette_open,
                self.unwrap_open, self.painter is not None, language(), self.screen, self.fold.folded)

    def closed(self, how):
        self.painter = None

    # -- layout --------------------------------------------------------------------------------------------------
    def layout(self, view, region_w, region_h, scale, ui):
        from .ui_text import is_rtl
        rtl = is_rtl()
        keep_clear, target, edges = self.screen
        # kit.fit leaves out the asset shelf (Plan.inset): the full region height goes in.
        if self.phase == "compose":   # In what the asset shelf leaves (Director's shelf header too), beside the mesh.
            return kit.fit(lambda size: keep.place_beside(self._compose(view, size, region_w, ui), region_w, region_h,
                                                          target, rtl, edges)[0], region_w, region_h, scale)

        def open_card(size):
            # The full card where it hides none of the overlays and least of the mesh; the compact one when the full
            # card would still hide more than COVER_LIMIT of the mesh, or would scroll, and the compact one hides no
            # more of it (a card that fits shows its texture and its buttons at once). Built again for card_fold,
            # which places it: a placed builder holds its scroll section. Each build starts from the Tab and scroll
            # state the layout began with: a trial build follows Tab once per size (card_kit_fit.follow_focus), so the
            # full card's offset for the focused control would stand on the compact card, where that control sits
            # elsewhere (4x in 663 x 671: Tab to Export scrolled it out of view).
            followed, scroll = getattr(ui, "followed", None), dict(ui.scroll)

            def built(compact):
                ui.followed, ui.scroll = followed, dict(scroll)
                return self._done(view, size, region_w, ui, compact)
            chosen = None
            for compact in (False, True):
                b = built(compact)
                _plan, _corner, share = keep.place_corner(b, region_w, region_h, keep_clear, target, rtl,
                                                          self.fold.corner, edges)
                scrolls = bool(b.section and b.section.get("shown") is not None)
                # The compact card when it hides less, or no more (both hide the mesh: the smaller card shows more).
                if chosen is None or share < chosen[1] or (compact and (share <= chosen[1] or chosen[2])):
                    chosen = (compact, share, scrolls)
                if share <= keep.COVER_LIMIT and not scrolls:
                    break
            return built(chosen[0])

        def build(size, folded):
            return self._folded(view, size, region_w, ui) if folded else open_card(size)
        return card_fold.layout(self.fold, build, region_w, region_h, scale, self.screen, rtl)

    def _heading(self, b, title, subtitle, buttons=1):
        top = b.y
        icon = min(40, max(0, (b.width - b.pad) / b.s - 16 - 32 * buttons))
        if icon:
            b.icon("pixel_art", b.pad, b.y, icon)
        text_x = b.pad + (icon + 14) * b.s
        text_w = b.width - text_x - b.pad - buttons * 32 * b.s   # Clear of the header's round buttons.
        if text_w < 60 * b.s:
            b.y = max(top + icon * b.s, 40 * b.s) + 6 * b.s
            text_x, text_w = b.pad, b.inner
        b.paragraph(title, 17, kit.TEXT, x=text_x, width=text_w, leading=1.3)
        if subtitle:
            b.paragraph(subtitle, 13, kit.MUTED, x=text_x, width=text_w, leading=1.45)
        b.y = max(b.y, top + 40 * b.s) + 14 * b.s
        if b.header_bottom is None:   # The icon, title and subtitle stay put when the card scrolls (card_kit_fit).
            b.header_bottom = b.y

    def _notice(self, b):
        if self.error is not None:
            template, fields = self.error
            b.notice(ERROR, uv_layout_refusals.text(uv_layout_refusals.Refusal(template, **fields)))
            b.gap(12)

    def _label(self, b, text):
        b.paragraph(iface_(text), 12.5, kit.TEXT, x=b.pad + 2 * b.s)
        b.gap(4)

    def _compose(self, view, scale, region_w, ui):
        b = kit.Builder(view, scale, min(WIDTH * scale, region_w - 40 * scale), ui, padding=26)
        spec = self.spec
        self._heading(b, iface_(TITLE), iface_(SUBTITLE, name=self.name) if self.name else "")
        if not self.name:
            b.notice(ERROR, iface_(NO_MESH))
            b.gap(18)
            b.buttons([("cancel", None, iface_(DONE), "primary", True)])
            b.close_button("cancel")
            return b
        self._notice(b)
        self._label(b, PIXEL_SIZE)
        # Steps named by how big a pixel is, so the control reads coarse to fine (2.2.0 UI/UX audit PX-8); the
        # caption gives the pixels per metre the set-up uses.
        b.segmented("density", [(value, iface_(PIXEL_STEP, size=pixel_cm(value))) for value in SIZES],
                    spec["density"], width=b.inner)
        b.gap(4)
        b.paragraph(iface_(PIXEL_CAPTION, count=spec["density"], size=pixel_cm(spec["density"])), 12, kit.MUTED,
                    x=b.pad + 2 * b.s)
        b.gap(10)
        self._label(b, PALETTE)
        options = [("", iface_(AUTOMATIC))] + [(name, name) for name in self.palettes]
        b.select("palette_open", None, options, spec["from_palette"],
                 open=lambda: self.phase == "compose" and self.palette_open,
                 option_action="palette_pick", close_action="palette_close")
        b.gap(10)
        self._label(b, COLOURS_LABEL)
        own = bool(spec["from_palette"])
        b.segmented("colours", [(value, str(value)) for value in COLOURS], spec["colours"], width=b.inner,
                    enabled=not own)
        if own:
            b.gap(4)
            b.paragraph(iface_(COLOURS_FROM_PALETTE), 12, kit.MUTED, x=b.pad + 2 * b.s)
        b.gap(10)
        self._label(b, START_FROM)
        b.segmented("source", [("LOOK", iface_(LOOK)), ("BLANK", iface_(BLANK))], spec["source"], width=b.inner)
        b.gap(10)
        self._label(b, SHADING)
        b.segmented("shading", [("LIT", iface_(LIT)), ("FLAT", iface_(FLAT))], spec["shading"], width=b.inner)
        b.gap(12)
        b.disclosure("uvs", iface_(UVS), self.uvs_open)
        if self.uvs_open:
            b.gap(6)
            self._label(b, UNWRAP)
            b.select("unwrap_open", None, [(value, iface_(label)) for value, label in UNWRAPS], spec["unwrap"],
                     open=lambda: self.phase == "compose" and self.uvs_open and self.unwrap_open,
                     available=lambda: self.phase == "compose" and self.uvs_open,
                     option_action="unwrap_pick", close_action="unwrap_close")
            b.gap(10)
            self._label(b, SNAP)
            b.segmented("snap", [(value, iface_(label)) for value, label in SNAPS], spec["snap"], width=b.inner)
        b.gap(12)
        b.toggle("start_painting", None, iface_(START_PAINTING), spec["start_painting"],
                 caption=iface_(START_PAINTING_CAPTION))
        b.gap(18)
        b.buttons([("make", None, iface_(MAKE), "primary", True)], left=[("cancel", None, iface_(CANCEL),
                                                                            "secondary", True)])
        b.close_button("cancel")
        return b

    def _done(self, view, scale, region_w, ui, compact=False):
        """The result card; ``compact``: the texture small beside its facts and swatches, so the card is about two
        thirds as tall and a sixth narrower (``layout`` uses it only when the full card would hide the mesh)."""
        width = CORNER_WIDTH - (60 if compact else 0)
        b = kit.Builder(view, scale, min(width * scale, region_w - 40 * scale), ui, padding=18 if compact else 22)
        receipt = self.receipt
        self._heading(b, iface_(DONE_TITLE, name=receipt["object"]), "", buttons=2)
        self._notice(b)
        density = receipt.get("density_px_per_m") or {"mean": 0.0}
        facts = iface_(DONE_FACTS, width=receipt["size"][0], height=receipt["size"][1], used=receipt["colours_used"],
                       colours=len(receipt["palette"]), density=round(density["mean"]))
        swatches = receipt["palette"][:SHOWN_SWATCHES]
        top = b.y
        gap, swatch_step = 12 * b.s, (SWATCH + 4) * b.s
        side = min((THUMB_COMPACT if compact else THUMB) * b.s, b.inner)
        # Leave the facts at least two thirds of the usable row. Stack below the well in a narrow host.
        columns = compact and b.inner >= gap + 6 * swatch_step
        if columns:
            side = min(side, (b.inner - gap) / 3)
        b.items.append(("kit", "pixel_art_well", b.pad, top, side, side, {"painter": self.painter}))
        if columns:
            x = b.pad + side + gap
            detail_width = b.width - x - b.pad
            b.paragraph(facts, 12, kit.MUTED, x=x, width=detail_width, leading=1.4)
            b.gap(6)
            self._swatches(b, swatches, x, detail_width // swatch_step)
            b.y = max(b.y, top + side) + 14 * b.s
        else:
            b.y = top + side + 10 * b.s
            b.paragraph(facts, 12.5, kit.MUTED)
            b.gap(8)
            self._swatches(b, swatches, b.pad, min(SWATCHES_PER_ROW, b.inner // swatch_step))
            b.gap(12)
        b.buttons([("done", None, iface_(DONE), "primary", True)],
                  left=[("export", None, iface_(EXPORT), "secondary", True),
                        ("paint", None, iface_(PAINT), "secondary", True)])
        b.collapse_button("collapse", False)
        b.close_button("done")
        return b

    def _folded(self, view, scale, region_w, ui):
        """The result card folded to its title bar: what it holds ("Pixel Art · Crate"), the whole row and the
        chevron open it, the x closes it (``card_fold``)."""
        b = kit.Builder(view, scale, min((CORNER_WIDTH - 60) * scale, region_w - 40 * scale), ui, padding=14)
        top = b.y
        b.icon("pixel_art", b.pad, b.y, 24)
        text_x = b.pad + 34 * b.s
        b.paragraph(card_fold.title(iface_(TITLE), [self.receipt["object"]]), 14, kit.TEXT, x=text_x,
                    width=b.width - text_x - b.pad - 64 * b.s, leading=1.3)
        b.y = max(b.y, top + 24 * b.s)   # The padding below matches the padding above: the title sits centred.
        b.header_bottom = b.y
        b.title_handle("expand", b.y)   # No drag: a click on the title row opens the card.
        b.collapse_button("collapse", True)
        b.close_button("done")
        return b

    def _swatches(self, b, swatches, x, per_row):
        """The palette as dots, ``per_row`` to a row from ``x``; ``b.y`` ends below them."""
        per_row = max(1, int(per_row))
        r, step = SWATCH / 2 * b.s, (SWATCH + 4) * b.s
        rows = (len(swatches) + per_row - 1) // per_row
        for i, hex_colour in enumerate(swatches):
            column, row = i % per_row, i // per_row
            colour = tuple(int(hex_colour[k:k + 2], 16) / 255.0 for k in (1, 3, 5)) + (1.0,)
            b.items.append(("dot", x + r + column * step, b.y + r + row * step, r, colour))
        b.gap(rows * (SWATCH + 4))

    # -- input ---------------------------------------------------------------------------------------------------
    def refuse(self, message):
        """A scene action refused (``card_scene.refused``): ``message`` is already in the interface language."""
        self.error = ("{reason}", {"reason": message})

    def act(self, action, value, host):
        spec = self.spec
        if action == "palette_open":
            self.palette_open = not self.palette_open
        elif action == "palette_close":
            self.palette_open = False
        elif action == "palette_pick":
            self.palette_open, spec["from_palette"] = False, value or ""
        elif action == "unwrap_open":
            self.unwrap_open = not self.unwrap_open
        elif action == "unwrap_close":
            self.unwrap_open = False
        elif action == "unwrap_pick":
            self.unwrap_open, spec["unwrap"] = False, value
        elif (self.palette_open or self.unwrap_open) and action in {"cancel", "close", "dismiss"}:
            self.palette_open = self.unwrap_open = False   # Escape or a click beside a list closes the list first.
        elif action in {"density", "colours", "source", "shading", "snap"}:
            spec[action] = value
        elif action == "start_painting":
            spec["start_painting"] = not spec["start_painting"]
        elif action == "uvs":
            self.uvs_open = not self.uvs_open
            if not self.uvs_open:
                self.unwrap_open = False
        elif action in {"collapse", "expand"}:   # The chevron, or the folded card's title row (card_fold).
            self.fold.toggle()
        elif action == "make":
            self._make(host)
            return
        elif action == "export":
            try:
                self.actions.export()
            except uv_layout_refusals.Refusal as error:
                self.error = error.template, error.fields
        elif action == "paint":
            try:   # A deleted launch layer is said on the card, which stays (W-20 review r5 SHOULD).
                self.actions.check()
            except uv_layout_refusals.Refusal as error:
                self.error = error.template, error.fields
                host.redraw()
                return
            host.close("done")
            self.actions.paint()
            return
        elif action in {"cancel", "done", "close", "dismiss"}:
            host.close("done")
            return
        host.redraw()

    def _make(self, host):
        try:
            self.receipt = self.actions.run(dict(self.spec))
        except Exception as error:   # A refusal stays on the card, in the person's language.
            template = getattr(error, "template", None)
            self.error = (template, getattr(error, "fields", {})) if template else ("{reason}", {"reason": str(error)})
            host.redraw()
            return
        self.palette_open = self.unwrap_open = False
        self.error, self.phase, self.fold = None, "done", card_fold.Fold()   # Each result opens by the rule again.
        self.painter = self.actions.painter(self.receipt)   # Start Painting ran inside Make's Undo step.
        host.redraw()
