# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Garment Studio corner card (``card_host``): non-modal tailored garment authoring over the 3D view.

Imports NO ``bpy`` and NO ``numpy`` (host-tested in LTR & RTL). Stays compact with collapsed
disclosures so the avatar stays clear in the 3D viewport.
"""

from dataclasses import dataclass

from . import card_fold, card_keep_clear as keep, card_kit as kit
from .cloth_fabric_library import FABRIC_UI_CHOICES
from .garment_studio_spec import GARMENT_BLOCK_CHOICES, PHONE_TRI_BUDGET
from .ui_text import iface_, is_rtl, join, language, n_

KIND = "garment_studio"
WIDTH = 460

TITLE = n_("Garment Studio")
SELECT_BODY_HINT = n_("Select an avatar body mesh in the 3D view to draft tailored garments.")
SELECT_GARMENT_HINT = n_("Draft or select a garment mesh first.")
BODY_LABEL = n_("Body: {name}")
GARMENT_LABEL = n_("Active Garment: {name}")
CHIP_TRIS_OK = n_("{tris} tris")
CHIP_TRIS_OVER = n_("{tris} / {budget} tris")
CHIP_TENSION_ON = n_("Live Tension")
CHIP_WRINKLE_MAPS = n_("{count} Wrinkle Maps")
BLOCK_LABEL = n_("Tailored Pattern Block")
FABRIC_LABEL = n_("Fabric Material")
DRAFT_PATTERN = n_("Draft Pattern")
DRAW_PANEL = n_("Draw Panel")
PATTERN_CAD_EDITOR = n_("2D Pattern CAD")
DRAPE_AND_CLEAN = n_("Sew & Drape")
CLEAN_QUADS = n_("Clean Quads")
SWAP_ROLES = n_("Swap Body / Garment")
CLEAR_DIAGNOSIS = n_("Clear Diagnosis Overlay")
TRIM_SECTION = n_("Trim, Hardware & Shading")
PATTERNS_SECTION = n_("Patterns, Arrange & Live Drape")
FLAT_RETOPO_SECTION = n_("2D Flat Cloth Retopo")
PATTERN_EDIT_LABEL = n_("Tailoring Edit")
IMPORT_PATTERN = n_("Import DXF / SVG")
EXPORT_PATTERN = n_("Export Pattern")
EXTRACT_PATTERNS = n_("Extract 2D Pattern")
APPLY_PATTERN_EDIT = n_("Apply Edit")
AUTO_ARRANGE = n_("Auto-Arrange")
LIVE_DRAPE = n_("Live Grab Drape")
MEASURE_EASE = n_("Measure Ease")
DIAGNOSE_CLOTH = n_("Diagnose Cloth")
BODY_SHELL = n_("Body Shell")
DAT_PHYSICS = n_("Physics Sim (Penetration-Free)")
RETOPO_PREPARE = n_("Prepare 2D Guide")
RETOPO_BUILD = n_("Build 2D Retopo")
RETOPO_SYNC = n_("Sync 3D Mirror")
RETOPO_FINALIZE = n_("Finalize 3D Mesh")
RETOPO_BAKE_MAPS = n_("Bake Guide Maps")
PROC_EDGE_GROW = n_("Grow Hem / Collar")
PROC_ZIPPER = n_("Add Zipper")
PROC_RIPS = n_("Rips & Threads")
PROC_HIDE_BODY = n_("Hide Covered Body")
FOLDS_SECTION = n_("Stylized Folds")
WRINKLES_SECTION = n_("Dynamic Wrinkles")
BEVEL_WIDTH_LABEL = n_("Fold Bevel Width")
SKETCH_FOLDS = n_("Sketch Folds")
PLANAR_FOLD_FINISH = n_("Planar Fold Finish")
BAKE_FOLD_NORMALS_LABEL = n_("Bake planar split normals for game export")
APPLY_SUBDIV_LABEL = n_("Apply subdiv into mesh for game export")
APPLY_SUBDIV_CAPTION = n_("Enable split-normal baking first")
WRINKLE_MODE_LABEL = n_("Target Mode")
WRINKLE_RES_LABEL = n_("Map Resolution")
DYNAMIC_WRINKLES = n_("Build Wrinkle Maps")
EXPORT_WRINKLES = n_("Export Wrinkle Pack")
HARDWARE_LABEL = n_("Rigid Hardware")
COLLAR_LABEL = n_("Add structured collar")
SPRING_HEM_LABEL = n_("Tag loose hems for spring physics")
APPLY_TRIM = n_("Apply Trim & Shader")
DONE = n_("Done")

HARDWARE_CHOICES = (("NONE", n_("None")), ("BUTTONS", n_("Buttons")), ("ZIPPER", n_("Zipper Pulls")), ("BUCKLES", n_("Buckles")))
BEVEL_CHOICES = (("3.0", n_("3 mm Crisp")), ("5.0", n_("5 mm Standard")), ("8.0", n_("8 mm Soft")))
WRINKLE_MODE_CHOICES = (("CLOTHING", n_("Clothing")), ("FACE", n_("Face")), ("GENERIC", n_("Generic")))
WRINKLE_RES_CHOICES = (("256", n_("256 px")), ("512", n_("512 px")), ("1024", n_("1024 px")))

PATTERN_EDIT_CHOICES = (
    ("ADD_DART", n_("Add Dart")),
    ("MOVE_DART", n_("Move Dart")),
    ("SLASH_AND_SPREAD", n_("Slash & Spread")),
    ("CUT_ALONG_LINE", n_("Cut Along Line")),
    ("EXTEND_OUTLINE", n_("Extend Outline")),
    ("PARALLEL_LINE", n_("Parallel Line")),
    ("SET_INTERLINING", n_("Add Interlining")),
    ("ADD_BUTTON_ROW", n_("Add Button Row")),
)

INFO_KIND, WARN_KIND, ERROR_KIND, SUCCESS_KIND = "info", "warn", "error", "success"  # i18n: ui_kit_status notice kinds
CHIP_DONE, CHIP_PREVIEW, CHIP_WARN = "done", "preview", "needs_you"  # i18n: ui_kit_status chip kinds
SESSION = {"collapsed": None, "anchor": None}


def place_at(builder, region_w, region_h, anchor):
    s, width, height, margin = builder.s, builder.width, builder.height(), 8 * builder.s
    x = min(max(anchor[0], margin), max(region_w - width - margin, margin))
    top = min(max(region_h - anchor[1], min(height + margin, region_h - 10 * s)), region_h - margin)
    return builder.place(x, top, False, (region_w, region_h))


@dataclass(frozen=True)
class Snapshot:
    """Live body and active garment state shown in Garment Studio."""

    body_name: str = ""
    garment_name: str = ""
    tri_count: int = 0
    has_live_tension: bool = False
    wrinkle_map_count: int = 0
    compute_badge: str = ""
    keep_clear: tuple = keep.NOTHING

    @property
    def has_body(self):
        return bool(self.body_name)

    @property
    def has_pair(self):
        return bool(self.body_name and self.garment_name and self.body_name != self.garment_name)

    @property
    def has_wrinkle_maps(self):
        return int(self.wrinkle_map_count) > 0


class GarmentStudioCard(kit.BaseCard):
    kind, modal, priority, cancel_action, outside_dismisses = KIND, False, 30, "done", False
    drag_action = "move"
    scene_actions = frozenset({
        "spawn_mannequin", "open_ref_sandbox",
        "draft", "draw_panel", "pattern_editor", "drape", "finalize", "trim_shade", "swap_roles", "clear_diagnosis", "fabric_physics",
        "sketch_folds", "planar_folds", "wrinkle_maps", "wrinkle_export",
        "import_pattern", "export_pattern", "extract_patterns", "pattern_edit_apply", "auto_arrange",
        "live_drape", "measure_ease", "diagnose_cloth", "body_shell", "dat_physics",
        "retopo_prepare", "retopo_build", "retopo_sync", "retopo_finalize", "retopo_bake_maps",
        "proc_edge_grow", "proc_zipper", "proc_rips", "proc_hide_body",
    })

    def __init__(self, source):
        self.source = source
        self.block = "FITTED_TEE"
        self.fabric_preset = "AUTO"
        self.hardware = "NONE"
        self.add_collar = False
        self.tag_spring_chains = False
        self.fold_bevel_mm = "5.0"
        self.bake_fold_normals = False
        self.apply_subdiv_for_game = False
        self.wrinkle_mode = "CLOTHING"
        self.wrinkle_res = "512"
        self.pattern_edit = "ADD_DART"
        self.patterns_open = False
        self.flat_retopo_open = False
        self.trim_open = False
        self.folds_open = False
        self.wrinkles_open = False
        self.open_choice = None
        self.status = None
        self.error = ""
        self._version = 0
        self.fold = card_fold.Fold(SESSION["collapsed"])
        self.screen = keep.NOTHING
        self.region_h = 0

    def drag(self, x, top):
        SESSION["anchor"] = (x, self.region_h - top)

    def undrag(self):
        SESSION["anchor"] = None

    def version(self):
        state = self.source.snapshot()
        self.screen = state.keep_clear
        return (
            state.body_name, state.garment_name, state.tri_count, state.has_live_tension,
            state.wrinkle_map_count, state.keep_clear,
            self.block, self.fabric_preset, self.hardware, self.add_collar, self.tag_spring_chains,
            self.fold_bevel_mm, self.bake_fold_normals, self.apply_subdiv_for_game,
            self.wrinkle_mode, self.wrinkle_res, self.pattern_edit,
            self.patterns_open, self.flat_retopo_open,
            self.trim_open, self.folds_open, self.wrinkles_open, self.open_choice,
            self.status, self.error, self.fold.folded, SESSION["anchor"], self._version, language(),
        )

    def layout(self, view, region_w, region_h, scale, ui):
        state = self.source.snapshot()
        self.screen = state.keep_clear
        self.region_h = region_h
        anchor = SESSION["anchor"]
        return card_fold.layout(
            self.fold,
            lambda size, folded: self._build(view, size, region_w, ui, state, folded),
            region_w, region_h, scale, self.screen, is_rtl(),
            anchored=(lambda b: place_at(b, region_w, region_h, anchor)) if anchor else None,
        )

    def _folded(self, b, state):
        parts = [iface_(TITLE)]
        if state.garment_name:
            parts.append(state.garment_name)
        b.heading(join(parts, card_fold.SEPARATOR), 15, width=b.inner - 2 * 28 * b.s - 16 * b.s)
        b.title_handle(self.drag_action, b.y + 6 * b.s, click="expand")
        b.collapse_button("collapse", True)
        b.close_button("done")
        return b

    def _choice(self, b, key, choices, current, *, enabled=True):
        b.choice(
            key,
            [(k, iface_(lbl)) for k, lbl in choices],
            current,
            "choice_open",
            open=lambda k=key: not self.fold.folded and self.open_choice == k,
            enabled=enabled,
            close_action="choice_close",
        )

    def _build_chips(self, b, state):
        chips = []
        if state.tri_count > 0:
            if state.tri_count <= PHONE_TRI_BUDGET:
                chips.append((CHIP_DONE, iface_(CHIP_TRIS_OK, tris=state.tri_count)))
            else:
                chips.append((CHIP_WARN, iface_(CHIP_TRIS_OVER, tris=state.tri_count, budget=PHONE_TRI_BUDGET)))
        if state.has_live_tension:
            chips.append((CHIP_DONE, iface_(CHIP_TENSION_ON)))
        if state.has_wrinkle_maps:
            chips.append((CHIP_PREVIEW, iface_(CHIP_WRINKLE_MAPS, count=state.wrinkle_map_count)))
        if state.compute_badge:
            chips.append((CHIP_DONE, state.compute_badge))
        if chips:
            b.gap(3)
            b.chips(chips)

    def _build(self, view, scale, region_w, ui, state, folded=False):
        b = kit.Builder(view, scale, min(WIDTH * scale, region_w - 40 * scale), ui, padding=14)
        if folded:
            return self._folded(b, state)

        top = b.y
        b.icon("garment_studio", b.pad, b.y, 34)
        text_x = b.pad + 44 * b.s
        room = b.width - text_x - b.pad - 2 * 28 * b.s
        b.paragraph(iface_(TITLE), 16.5, kit.TEXT, x=text_x, width=room, leading=1.25)
        b.header_bottom = max(b.y, top + 34 * b.s)
        b.title_handle(self.drag_action, b.header_bottom, click=None)
        b.y = b.header_bottom + 4 * b.s

        if self.error:
            b.notice(ERROR_KIND, self.error)
            b.gap(4)
        elif self.status:
            kind, title, body = self.status
            b.notice(kind, title, body)
            b.gap(4)

        if not state.has_body:
            b.notice(INFO_KIND, iface_(SELECT_BODY_HINT))
            b.gap(3)
            b.buttons([
                ("spawn_mannequin", None, iface_(n_("Spawn Mannequin")), "primary", True),
                ("open_ref_sandbox", None, iface_(n_("Reference Studio")), "secondary", True),
            ], align="left", height=28)
        else:
            b.paragraph(iface_(BODY_LABEL, name=state.body_name), 12.5, kit.TEXT, leading=1.3)
            if state.garment_name:
                b.paragraph(iface_(GARMENT_LABEL, name=state.garment_name), 12.5, kit.TEXT, leading=1.3)
            self._build_chips(b, state)
        b.gap(4)
        b.rule()
        b.gap(4)

        _picker_label(b, BLOCK_LABEL)
        self._choice(b, "block", GARMENT_BLOCK_CHOICES, self.block)
        b.gap(4)
        _picker_label(b, FABRIC_LABEL)
        choices = (("AUTO", n_("Auto (Saved Fabric or Pattern)")),) + FABRIC_UI_CHOICES
        self._choice(b, "fabric_preset", choices, self.fabric_preset)
        b.gap(4)
        b.buttons([
            ("draft", None, iface_(DRAFT_PATTERN), "primary", state.has_body),
            ("draw_panel", None, iface_(DRAW_PANEL), "secondary", state.has_body),
            ("pattern_editor", None, iface_(PATTERN_CAD_EDITOR), "secondary", True),
        ], align="left", height=30)
        b.gap(4)
        b.rule()
        b.gap(4)

        has_garment = bool(state.garment_name)
        b.buttons([
            ("drape", None, iface_(DRAPE_AND_CLEAN), "secondary", state.has_pair),
            ("live_drape", None, iface_(LIVE_DRAPE), "secondary", has_garment),
            ("finalize", None, iface_(CLEAN_QUADS), "secondary", state.has_pair),
        ], align="left", height=30)
        b.gap(4)
        b.rule()
        b.gap(4)

        b.disclosure("toggle_patterns", iface_(PATTERNS_SECTION), self.patterns_open, size=12.5)
        if self.patterns_open:
            b.gap(4)
            b.buttons([
                ("import_pattern", None, iface_(IMPORT_PATTERN), "secondary", True),
                ("export_pattern", None, iface_(EXPORT_PATTERN), "secondary", has_garment),
                ("extract_patterns", None, iface_(EXTRACT_PATTERNS), "secondary", has_garment),
            ], align="left", height=30)
            b.gap(4)
            _picker_label(b, PATTERN_EDIT_LABEL)
            self._choice(b, "pattern_edit", PATTERN_EDIT_CHOICES, self.pattern_edit)
            b.gap(4)
            b.buttons([
                ("pattern_edit_apply", None, iface_(APPLY_PATTERN_EDIT), "secondary", has_garment),
                ("auto_arrange", None, iface_(AUTO_ARRANGE), "secondary", state.has_pair),
            ], align="left", height=30)
            b.gap(4)
            b.buttons([
                ("measure_ease", None, iface_(MEASURE_EASE), "secondary", state.has_body),
                ("diagnose_cloth", None, iface_(DIAGNOSE_CLOTH), "secondary", has_garment),
            ], align="left", height=30)
            b.gap(4)
            b.buttons([
                ("body_shell", None, iface_(BODY_SHELL), "secondary", state.has_body),
                ("clear_diagnosis", None, iface_(CLEAR_DIAGNOSIS), "secondary", True),
            ], align="left", height=30)
            b.gap(4)
            b.buttons([
                ("dat_physics", None, iface_(DAT_PHYSICS), "secondary", has_garment),
                ("fabric_physics", None, iface_("Fabric Physics"), "secondary", has_garment),
            ], align="left", height=30)
        b.gap(4)

        b.disclosure("toggle_flat_retopo", iface_(FLAT_RETOPO_SECTION), self.flat_retopo_open, size=12.5)
        if self.flat_retopo_open:
            b.gap(4)
            b.buttons([
                ("retopo_prepare", None, iface_(RETOPO_PREPARE), "secondary", has_garment),
                ("retopo_build", None, iface_(RETOPO_BUILD), "secondary", has_garment),
            ], align="left", height=30)
            b.gap(4)
            b.buttons([
                ("retopo_sync", None, iface_(RETOPO_SYNC), "secondary", has_garment),
                ("retopo_finalize", None, iface_(RETOPO_FINALIZE), "secondary", has_garment),
                ("retopo_bake_maps", None, iface_(RETOPO_BAKE_MAPS), "secondary", has_garment),
            ], align="left", height=30)
        b.gap(4)

        b.disclosure("toggle_folds", iface_(FOLDS_SECTION), self.folds_open, size=12.5)
        if self.folds_open:
            b.gap(4)
            _picker_label(b, BEVEL_WIDTH_LABEL)
            self._choice(b, "fold_bevel_mm", BEVEL_CHOICES, self.fold_bevel_mm)
            b.gap(3)
            b.toggle("bake_fold_normals", None, iface_(BAKE_FOLD_NORMALS_LABEL), self.bake_fold_normals)
            b.gap(3)
            b.toggle(
                "apply_subdiv_for_game", None, iface_(APPLY_SUBDIV_LABEL),
                self.apply_subdiv_for_game and self.bake_fold_normals,
                caption="" if self.bake_fold_normals else iface_(APPLY_SUBDIV_CAPTION),
                enabled=self.bake_fold_normals,
            )
            b.gap(5)
            b.buttons([
                ("sketch_folds", None, iface_(SKETCH_FOLDS), "secondary", has_garment),
                ("planar_folds", None, iface_(PLANAR_FOLD_FINISH), "secondary", has_garment),
            ], align="left", height=32)
        b.gap(5)

        b.disclosure("toggle_wrinkles", iface_(WRINKLES_SECTION), self.wrinkles_open, size=12.5)
        if self.wrinkles_open:
            b.gap(4)
            _picker_label(b, WRINKLE_MODE_LABEL)
            self._choice(b, "wrinkle_mode", WRINKLE_MODE_CHOICES, self.wrinkle_mode)
            b.gap(3)
            _picker_label(b, WRINKLE_RES_LABEL)
            self._choice(b, "wrinkle_res", WRINKLE_RES_CHOICES, self.wrinkle_res)
            b.gap(5)
            w_ready = has_garment if self.wrinkle_mode == "CLOTHING" else bool(state.garment_name or state.body_name)
            b.buttons([
                ("wrinkle_maps", None, iface_(DYNAMIC_WRINKLES), "secondary", w_ready),
                ("wrinkle_export", None, iface_(EXPORT_WRINKLES), "secondary", w_ready and state.has_wrinkle_maps),
            ], align="left", height=32)
        b.gap(5)

        b.disclosure("toggle_trim", iface_(TRIM_SECTION), self.trim_open, size=12.5)
        if self.trim_open:
            b.gap(4)
            _picker_label(b, HARDWARE_LABEL)
            self._choice(b, "hardware", HARDWARE_CHOICES, self.hardware)
            b.gap(3)
            b.toggle("add_collar", None, iface_(COLLAR_LABEL), self.add_collar)
            b.gap(3)
            b.toggle("tag_spring_chains", None, iface_(SPRING_HEM_LABEL), self.tag_spring_chains)
            b.gap(5)
            b.buttons([("trim_shade", None, iface_(APPLY_TRIM), "secondary", has_garment)], align="left", height=32)
            b.gap(4)
            b.buttons([
                ("proc_edge_grow", None, iface_(PROC_EDGE_GROW), "secondary", has_garment),
                ("proc_zipper", None, iface_(PROC_ZIPPER), "secondary", has_garment),
            ], align="left", height=30)
            b.gap(4)
            b.buttons([
                ("proc_rips", None, iface_(PROC_RIPS), "secondary", has_garment),
                ("proc_hide_body", None, iface_(PROC_HIDE_BODY), "secondary", state.has_pair),
            ], align="left", height=30)

        b.gap(8)
        b.buttons([
            ("swap_roles", None, iface_(SWAP_ROLES), "secondary", bool(state.body_name or state.garment_name)),
            ("done", None, iface_(DONE), "secondary", True),
        ])
        b.collapse_button("collapse", False)
        b.close_button("done")
        return b

    def _options(self):
        return {
            "block": self.block,
            "fabric_preset": self.fabric_preset,
            "hardware": self.hardware,
            "add_collar": self.add_collar,
            "tag_spring_chains": self.tag_spring_chains,
            "fold_bevel_mm": float(self.fold_bevel_mm),
            "bake_fold_normals": self.bake_fold_normals,
            "apply_subdiv_for_game": self.apply_subdiv_for_game and self.bake_fold_normals,
            "wrinkle_mode": self.wrinkle_mode,
            "wrinkle_res": int(self.wrinkle_res),
            "pattern_edit": self.pattern_edit,
        }

    def act(self, action, value, host):
        if action in ("collapse", "expand"):
            self.open_choice = None
            self.fold.toggle()
            SESSION["collapsed"] = self.fold.folded
        elif action == "toggle_patterns":
            self.patterns_open, self.open_choice = not self.patterns_open, None
        elif action == "toggle_flat_retopo":
            self.flat_retopo_open, self.open_choice = not self.flat_retopo_open, None
        elif action == "toggle_trim":
            self.trim_open, self.open_choice = not self.trim_open, None
        elif action == "toggle_folds":
            self.folds_open, self.open_choice = not self.folds_open, None
        elif action == "toggle_wrinkles":
            self.wrinkles_open, self.open_choice = not self.wrinkles_open, None
        elif action == "bake_fold_normals":
            self.bake_fold_normals = not self.bake_fold_normals
        elif action == "apply_subdiv_for_game":
            self.apply_subdiv_for_game = not self.apply_subdiv_for_game
        elif action == "choice_open":
            self.open_choice = None if self.open_choice == value else value
        elif action == "choice_close":
            if value is None or self.open_choice == value:
                self.open_choice = None
        elif self.open_choice is not None and action in ("done", "close", "dismiss"):
            self.open_choice = None
        elif action in ("done", "close", "dismiss"):
            host.close("done")
            return
        elif action == "block":
            self.block, self.open_choice = value, None
        elif action == "fabric_preset":
            self.fabric_preset, self.open_choice = value, None
        elif action == "hardware":
            self.hardware, self.open_choice = value, None
        elif action == "fold_bevel_mm":
            self.fold_bevel_mm, self.open_choice = value, None
        elif action == "wrinkle_mode":
            self.wrinkle_mode, self.open_choice = value, None
        elif action == "wrinkle_res":
            self.wrinkle_res, self.open_choice = value, None
        elif action == "pattern_edit":
            self.pattern_edit, self.open_choice = value, None
        elif action == "add_collar":
            self.add_collar = not self.add_collar
        elif action == "tag_spring_chains":
            self.tag_spring_chains = not self.tag_spring_chains
        elif action in self.scene_actions:
            self.open_choice = None
            self.error = ""
            ok, kind, title, body = self.source.apply(action, self._options(), host)
            if ok:
                if action == "fabric_physics":
                    self.fabric_preset = "AUTO"
                self.status = (kind, title, body) if title else None
                self.error = ""
            else:
                self.error, self.status = title, None
        self._version += 1
        host.redraw()


def _picker_label(b, label):
    b.paragraph(iface_(label), 12.0, kit.MUTED, x=b.pad, leading=1.2)
    b.gap(2)
