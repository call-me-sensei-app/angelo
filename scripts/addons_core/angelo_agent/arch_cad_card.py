# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Dedicated CAD & Architecture Studio card: STEP/IGES/DXF/DWG/3DM, Attr Inspector, BIM, IFC, Section & NOAA Sun (NO_NUMPY_OK)."""

from dataclasses import dataclass

from . import (
    card_fold,
    card_keep_clear as keep,
    card_kit as kit,
    studio_card_controls as ctrl,
    studio_command_palette as pal,
)
from .ui_kit_field import FieldState
from .ui_text import iface_, is_rtl, join, language, n_, plural_

KIND = "arch_cad"
WIDTH = 445

TITLE = n_("CAD & Architecture Studio")
SUBTITLE = n_("STEP/IGES/DXF/3DM import, GeoNodes attribute inspector, BIM elements, IFC, section cuts & NOAA sun study.")
CHIP_ACTIVE = n_("Active: {name}")
CHIP_NO_SEL = n_("Select meshes for section cut or attribute inspection")
TAB_CAD = n_("CAD")
TAB_REMODEL = n_("Remodel")
TAB_SUN = n_("Sun")
TAB_INTERIOR = n_("Interior")
TAB_PRINT = n_("Print")
TAB_PRODUCT = n_("Product")
TAB_SCAN = n_("LiDAR")
REMODEL_HINT = n_("Clean Revit/IFC/CAD soup, resolve z-fighting, auto-instance repeated families, project 1m UVs & sync Rev 2 architect updates without losing remodeling work.")
SCAN_HINT = n_("Float64 georeferenced .LAS 1.2-1.4 / .XYZ / .PTS (+ optional laspy .LAZ & .E57 inspect), voxel LOD, SOR cleanup & RANSAC Scan-to-BIM.")
MAKER_SIZE_LABEL = n_("Metric Fastener Size")
MAKER_PROC_LABEL = n_("Print Process")
MAKER_GF_LABEL = n_("Gridfinity Grid Size")
PACK_TPL_LABEL = n_("Packaging Dieline Template")
PACK_FOLD_LABEL = n_("Dieline Fold")
PACK_EXPLODE_LABEL = n_("Exploded View Mode")
FLOOR_LABEL = n_("FloorGenerator Pattern")
MILLWORK_LABEL = n_("Molding / Millwork")
KELVIN_LABEL = n_("Interior Lighting (Kelvin)")
PRINT_KEY_LABEL = n_("Split Alignment Key")
FMT_LABEL = n_("CAD Format")
FILE_LABEL = n_("CAD / IFC File Path")
FILE_PH = n_("Path to .step, .iges, .dxf, .dwg, .3dm or .ifc")
ATTR_LABEL = n_("GeoNodes Attribute Name")
ATTR_PH = n_("angelo_field_weight")
ATTR_MODE_LABEL = n_("Inspector Overlay Mode")
BIM_LABEL = n_("Building Element")
VIEW_LABEL = n_("2D Drawing View")
OUT_LABEL = n_("Output Folder")
OUT_PH = n_("Project Exports/ArchCAD folder")
DONE = n_("Done")

TABS = (("CAD_BIM", TAB_CAD), ("REMODEL", TAB_REMODEL), ("SUN_PLANS", TAB_SUN), ("INTERIOR", TAB_INTERIOR), ("PRINT_PREP", TAB_PRINT), ("PRODUCT", TAB_PRODUCT), ("SCAN", TAB_SCAN))
MAKER_SIZES = (("M3", "M3"), ("M4", "M4"), ("M5", "M5"), ("M6", "M6"), ("M8", "M8"), ("M10", "M10"))
MAKER_PROCS = (("FDM", "FDM"), ("SLA", "SLA"))
MAKER_GF_SIZES = (("1x1", "1×1"), ("2x1", "2×1"), ("2x2", "2×2"), ("3x2", "3×2"))
PACK_EXPLODE_MODES = (
    ("RADIAL", n_("Radial")),
    ("AXIS_Z", n_("Vertical (Z)")),
    ("HIERARCHICAL", n_("Hierarchical")),
)
PACK_TEMPLATES = (
    ("FEFCO_0201_RSC", n_("FEFCO 0201 Box")),
    ("FEFCO_0427_MAILER", n_("FEFCO 0427 Mailer")),
    ("TUCK_END_CARTON", n_("Tuck-End Carton")),
    ("STANDUP_POUCH", n_("Stand-Up Pouch")),
    ("BOTTLE_LATHE", n_("Bottle Lathe")),
)
FLOOR_PATTERNS = (("HERRINGBONE", n_("Herringbone")), ("CHEVRON", n_("Chevron")), ("STAGGERED_PLANK", n_("Staggered Plank")))
MILLWORK_TYPES = (("BASE_CABINET", n_("Base Cabinet")), ("KITCHEN_ISLAND", n_("Kitchen Island")), ("BASEBOARD", n_("Baseboard")), ("CROWN_MOLDING", n_("Crown Molding")))
KELVIN_PRESETS = (("WARM_2700K", n_("Warm 2700K")), ("NEUTRAL_3500K", n_("Neutral 3500K")), ("DAYLIGHT_5000K", n_("Daylight 5000K")), ("OVERCAST_6500K", n_("Overcast 6500K")))
PRINT_KEYS = (("DOWEL_PIN", n_("Dowel Pin")), ("DOVETAIL", n_("Dovetail")))
CAD_FORMATS = (
    ("AUTO", n_("Auto")),
    ("STEP", n_("STEP")),
    ("IGES", n_("IGES")),
    ("DXF", n_("DXF")),
    ("DWG", n_("DWG")),
    ("3DM", n_("3DM")),
)
ATTR_MODES = (
    ("HEATMAP_COLOR", n_("Heatmap")),
    ("VECTOR_ARROWS", n_("Vectors")),
    ("BOTH", n_("Both")),
)
BIM_ELEMENTS = (
    ("WALL", n_("Wall")),
    ("SLAB", n_("Slab")),
    ("ROOF_GABLE", n_("Roof")),
    ("OPENING_DOOR", n_("Door")),
    ("OPENING_WINDOW", n_("Window")),
    ("STAIR_STRAIGHT", n_("Stair")),
)
DRAWING_VIEWS = (
    ("FLOOR_PLAN", n_("Floor Plan")),
    ("SECTION_X", n_("Section X")),
    ("SECTION_Y", n_("Section Y")),
    ("ELEVATION_FRONT", n_("Elevation")),
)
SLIDER_SPECS = {
    "bim_height": ("bim_height", 0.2, 12.0, 0.2),
    "bim_thick": ("bim_thick", 0.05, 2.0, 0.05),
    "cut_height": ("cut_height", 0.0, 20.0, 0.1),
    "latitude": ("latitude", -66.0, 66.0, 1.0),
    "longitude": ("longitude", -180.0, 180.0, 2.0),
    "month": ("month", 1, 12, 1),
    "hour": ("hour", 6.0, 20.0, 0.5),
    "pack_fold": ("pack_fold", 0.0, 1.0, 0.1),
}
CHIP_DONE, CHIP_WARN, INFO_KIND, ERROR_KIND = "done", "needs_you", "info", "error"  # i18n: status kinds
SESSION = {"collapsed": None, "anchor": None}


def place_at(builder, region_w, region_h, anchor):
    s, width, height, margin = builder.s, builder.width, builder.height(), 8 * builder.s
    x = min(max(anchor[0], margin), max(region_w - width - margin, margin))
    top = min(max(region_h - anchor[1], min(height + margin, region_h - 10 * s)), region_h - margin)
    return builder.place(x, top, False, (region_w, region_h))


@dataclass(frozen=True)
class Snapshot:
    mesh_name: str = ""
    selected_meshes: int = 0
    default_output_dir: str = ""
    keep_clear: tuple = keep.NOTHING
    is_cad_part: bool = False
    cloud_name: str = ""
    scene_mesh_count: int = 0
    sync_baseline_rev: str = ""
    sync_tracked_count: int = 0
    sync_remodeled_count: int = 0


class ArchCadCard(kit.BaseCard):
    kind, modal, priority, cancel_action, outside_dismisses = KIND, False, 30, "done", False
    drag_action = "move"
    scene_actions = frozenset({
        "import_cad", "export_dxf", "export_step", "export_iges", "export_3dm",
        "cad_new_box", "cad_new_ring", "cad_fillet", "cad_chamfer", "cad_shell",
        "inspect_attr", "clear_attr",
        "build_bim", "import_ifc", "export_ifc", "section_cut",
        "export_2d", "solar_sky", "daylight_map",
        "floor_plan_bim", "interior_shot", "cutaway_restore", "floor_gen", "molding_millwork", "ffe_schedule", "takes_360",
        "print_overhang", "print_clear_heatmap", "print_hollow", "print_split", "print_3mf",
        "maker_bolt", "maker_nut", "maker_insert", "maker_snap", "maker_hinge", "maker_gf_bin", "maker_gf_plate",
        "pack_create", "pack_fold_static", "pack_fold_apply", "pack_explode", "pack_reset",
        "cad_sketch_new", "cad_sketch_solve", "cad_sketch_extrude",
        "lidar_inspect", "lidar_import", "lidar_downsample", "lidar_clean", "lidar_planes", "lidar_to_bim", "lidar_commit",
        "bim_diagnose", "bim_clean_planar", "bim_zfight", "bim_auto_instance", "bim_metric_uv", "bim_rebuild",
        "bim_reg_baseline", "bim_diff_rev", "bim_apply_sync", "bim_clear_overlay",
    })

    def __init__(self, source):
        self.source = source
        self.tab = "CAD_BIM"
        self.cad_format = "AUTO"
        self.live_dims = True
        self.attr_mode = "HEATMAP_COLOR"
        self.bim_element = "WALL"
        self.bim_height = 3.0
        self.bim_thick = 0.22
        self.drawing_view = "FLOOR_PLAN"
        self.cut_height = 1.2
        self.latitude = 35.7
        self.longitude = 139.7
        self.month = 6
        self.hour = 14.0
        self.floor_pattern = "HERRINGBONE"
        self.millwork_type = "BASE_CABINET"
        self.kelvin_preset = "WARM_2700K"
        self.print_key_type = "DOWEL_PIN"
        self.maker_size = "M6"
        self.maker_proc = "FDM"
        self.maker_gf_size = "2x1"
        self.pack_template = "FEFCO_0201_RSC"
        self.pack_fold = 0.0
        self.pack_explode_mode = "RADIAL"
        self.file_field = FieldState()
        self.scan_field = FieldState()
        self.attr_field = FieldState(text="angelo_field_weight")
        self.output_field = FieldState()
        self._fields = {"file": self.file_field, "scan": self.scan_field, "attr": self.attr_field, "output": self.output_field}
        self._seeded_output = False
        self.open_choice = None
        self.status = None
        self.error = ""
        self._version = 0
        self.fold = card_fold.Fold(SESSION["collapsed"])
        self.screen = keep.NOTHING
        self.region_h = 0

    def editor_fields(self):
        return tuple(self._fields.values())

    def set_picked_file(self, filepath):
        target = self.scan_field if self.tab == "SCAN" else self.file_field
        target.text = str(filepath or "").strip()
        target.editing = False
        self._version += 1

    def drag(self, x, top):
        SESSION["anchor"] = (x, self.region_h - top)

    def undrag(self):
        SESSION["anchor"] = None

    def select_target_tab(self, target_tab):
        tok = str(target_tab or "").strip().upper()
        if tok in ("CAD_BIM", "REMODEL", "SUN_PLANS", "INTERIOR", "PRINT_PREP", "PRODUCT", "SCAN"):
            self.tab = tok
        elif tok in ("CAD_BIM_REMODEL", "BIM_SYNC", "REVIT", "BIM_REMODEL"):
            self.tab = "REMODEL"
        elif tok in ("BIM_IFC", "SKETCHER", "CAD_SKETCHER"):
            self.tab = "CAD_BIM"
        elif tok in ("LIDAR", "LIDAR_SCAN", "POINT_CLOUD"):
            self.tab = "SCAN"
        elif tok in ("PRINT", "MAKER"):
            self.tab = "PRINT_PREP"
        elif tok in ("PACKAGING", "PRODUCT_VIZ"):
            self.tab = "PRODUCT"
        self.open_choice = None
        self._version += 1

    def _sync_defaults(self, snap):
        if not self._seeded_output and not self.output_field.text and snap.default_output_dir:
            self.output_field.text = snap.default_output_dir
            self._seeded_output = True

    def version(self):
        snap = self.source.snapshot()
        self.screen = snap.keep_clear
        self._sync_defaults(snap)
        return (
            snap.mesh_name, snap.cloud_name, snap.selected_meshes, snap.is_cad_part, snap.keep_clear,
            snap.scene_mesh_count, snap.sync_baseline_rev, snap.sync_tracked_count, snap.sync_remodeled_count, self.tab,
            self.cad_format, self.live_dims, self.attr_mode, self.bim_element,
            self.bim_height, self.bim_thick, self.drawing_view,
            self.cut_height, self.latitude, self.longitude, self.month, self.hour,
            self.floor_pattern, self.millwork_type, self.kelvin_preset, self.print_key_type,
            self.maker_size, self.maker_proc, self.maker_gf_size,
            self.pack_template, self.pack_fold, self.pack_explode_mode,
            self.file_field.text, self.file_field.editing,
            self.scan_field.text, self.scan_field.editing,
            self.attr_field.text, self.attr_field.editing,
            self.output_field.text, self.output_field.editing,
            self.open_choice, self.status, self.error, self.fold.folded,
            SESSION["anchor"], self._version, language(),
        )

    def layout(self, view, region_w, region_h, scale, ui):
        snap = self.source.snapshot()
        self.screen = snap.keep_clear
        self.region_h = region_h
        self._sync_defaults(snap)
        anchor = SESSION["anchor"]
        return card_fold.layout(
            self.fold,
            lambda size, folded: self._build(view, size, region_w, ui, snap, folded),
            region_w, region_h, scale, self.screen, is_rtl(),
            anchored=(lambda b: place_at(b, region_w, region_h, anchor)) if anchor else None,
        )

    def _folded(self, b, snap):
        cnt = plural_(snap.selected_meshes, "{count} mesh selected", "{count} meshes selected")
        b.heading(join([iface_(TITLE), cnt], card_fold.SEPARATOR), 15, width=b.inner - 2 * 28 * b.s - 16 * b.s)
        b.title_handle(self.drag_action, b.y + 6 * b.s, click="expand")
        b.collapse_button("collapse", True)
        b.close_button("done")
        return b

    def _build(self, view, scale, region_w, ui, snap, folded=False):
        b = kit.Builder(view, scale, min(WIDTH * scale, region_w - 40 * scale), ui, padding=16)
        if folded:
            return self._folded(b, snap)
        top = b.y
        b.icon("pro_scene", b.pad, b.y, 34)
        text_x = b.pad + 44 * b.s
        b.paragraph(iface_(TITLE), 16.5, kit.TEXT, x=text_x, width=b.width - text_x - b.pad - 56 * b.s, leading=1.25)
        b.header_bottom = max(b.y, top + 34 * b.s)
        b.title_handle(self.drag_action, b.header_bottom, click=None)
        b.y = b.header_bottom + 4 * b.s
        chips = [(CHIP_DONE if snap.selected_meshes else CHIP_WARN,
                  plural_(snap.selected_meshes, "{count} mesh selected", "{count} meshes selected")
                  if snap.selected_meshes else iface_(CHIP_NO_SEL))]
        if snap.mesh_name:
            chips.append((CHIP_DONE, iface_(CHIP_ACTIVE, name=snap.mesh_name)))
        if snap.cloud_name and (self.tab == "SCAN" or not snap.mesh_name):
            chips.append((CHIP_DONE, iface_("Cloud: {name}", name=snap.cloud_name)))
        b.chips(chips)
        b.gap(4)
        b.paragraph(iface_(SUBTITLE), 11.5, kit.MUTED, leading=1.2)
        b.gap(5)
        b.segmented("tab", [(k, iface_(l)) for k, l in TABS], self.tab, width=b.inner)
        b.gap(5)
        if self.error:
            b.notice(ERROR_KIND, self.error)
            b.gap(5)
        elif self.status:
            kind, title, body = self.status
            b.notice(kind, title, body)
            b.gap(5)
        if self.tab == "CAD_BIM":
            self._build_cad_bim(b, snap)
        elif self.tab == "REMODEL":
            self._build_remodel(b, snap)
        elif self.tab == "INTERIOR":
            self._build_interior(b, snap)
        elif self.tab == "PRINT_PREP":
            self._build_print_prep(b, snap)
        elif self.tab == "PRODUCT":
            self._build_product(b, snap)
        elif self.tab == "SCAN":
            self._build_scan(b, snap)
        else:
            self._build_sun_plans(b, snap)
        b.collapse_button("collapse", False)
        b.close_button("done")
        return b

    def _build_cad_bim(self, b, snap):
        has_mesh = bool(snap.mesh_name)
        b.paragraph(iface_(FMT_LABEL), 11.5, kit.MUTED, leading=1.2)
        b.gap(2)
        b.choice("cad_format", [(k, iface_(l)) for k, l in CAD_FORMATS], self.cad_format, "choice_open",
                 open=lambda: not self.fold.folded and self.tab == "CAD_BIM" and self.open_choice == "cad_format",
                 close_action="choice_close")
        b.gap(3)
        b.text_field("field", "file", self.file_field, placeholder=iface_(FILE_PH), label=iface_(FILE_LABEL))
        b.gap(3)
        b.toggle("toggle_dims", None, iface_("Create Live Dimension Check"), self.live_dims)
        b.gap(3)
        b.buttons([
            ("browse_file", None, iface_("Pick File..."), "secondary", True),
            ("import_cad", None, iface_("Import CAD"), "primary", bool(self.file_field.text.strip())),
            ("export_dxf", None, iface_("Export DXF"), "secondary", True),
        ], align="left", height=26)
        b.gap(3)
        b.buttons([
            ("cad_sketch_new", None, iface_("New 2D Sketch"), "secondary", True),
            ("cad_sketch_solve", None, iface_("Solve Sketch"), "secondary", True),
            ("cad_sketch_extrude", None, iface_("Extrude Sketch"), "secondary", True),
        ], align="left", height=24)
        b.gap(3)
        b.buttons([
            ("cad_new_box", None, iface_("B-Rep Box"), "secondary", True),
            ("cad_new_ring", None, iface_("B-Rep Ring"), "secondary", True),
            ("cad_fillet", None, iface_("Fillet"), "secondary", snap.is_cad_part),
            ("cad_chamfer", None, iface_("Chamfer"), "secondary", snap.is_cad_part),
            ("cad_shell", None, iface_("Shell"), "secondary", snap.is_cad_part),
        ], align="left", height=24)
        b.gap(2)
        b.buttons([
            ("export_step", None, iface_("Export STEP"), "secondary", has_mesh),
            ("export_iges", None, iface_("Export IGES"), "secondary", has_mesh),
            ("export_3dm", None, iface_("Export 3DM"), "secondary", has_mesh),
        ], align="left", height=24)
        b.gap(4)
        b.text_field("field", "attr", self.attr_field, placeholder=iface_(ATTR_PH), label=iface_(ATTR_LABEL))
        b.gap(2)
        b.choice("attr_mode", [(k, iface_(l)) for k, l in ATTR_MODES], self.attr_mode, "choice_open",
                 open=lambda: not self.fold.folded and self.tab == "CAD_BIM" and self.open_choice == "attr_mode",
                 close_action="choice_close")
        b.gap(3)
        b.buttons([
            ("inspect_attr", None, iface_("Inspect Attribute"), "secondary", has_mesh),
            ("clear_attr", None, iface_("Clear Overlay"), "secondary", has_mesh),
        ], align="left", height=26)
        b.gap(4)
        b.paragraph(iface_(BIM_LABEL), 11.5, kit.MUTED, leading=1.2)
        b.gap(2)
        b.choice("bim_element", [(k, iface_(l)) for k, l in BIM_ELEMENTS], self.bim_element, "choice_open",
                 open=lambda: not self.fold.folded and self.tab == "CAD_BIM" and self.open_choice == "bim_element",
                 close_action="choice_close")
        b.gap(3)
        b.slider("slider", "bim_height", iface_("Element Height"), self.bim_height, 0.2, 12.0, unit="m")
        b.gap(2)
        b.slider("slider", "bim_thick", iface_("Thickness"), self.bim_thick, 0.05, 2.0, unit="m")
        b.gap(4)
        b.buttons([
            ("build_bim", None, iface_("Build Element"), "primary", True),
            ("import_ifc", None, iface_("Import IFC"), "secondary", bool(self.file_field.text.strip())),
            ("export_ifc", None, iface_("Export IFC"), "secondary", True),
            ("done", None, iface_(DONE), "secondary", True),
        ], align="left", height=28)

    def _build_remodel(self, b, snap):
        b.notice(INFO_KIND, iface_(REMODEL_HINT))
        b.gap(3)
        scope_lbl = (
            iface_("Scope: {n} selected", n=snap.selected_meshes)
            if snap.selected_meshes else iface_("Scope: All {n} scene meshes", n=snap.scene_mesh_count)
        )
        if snap.sync_baseline_rev:
            base_chip = (
                CHIP_DONE,
                iface_("Baseline: {rev} ({t} tracked, {r} remodeled)", rev=snap.sync_baseline_rev, t=snap.sync_tracked_count, r=snap.sync_remodeled_count),
            )
        else:
            base_chip = (CHIP_WARN, iface_("No Rev 1 baseline registered"))
        b.chips([(CHIP_DONE if snap.selected_meshes else CHIP_WARN, scope_lbl), base_chip])
        b.gap(4)
        b.text_field("field", "file", self.file_field, placeholder=iface_("Path to Rev 2 .ifc / .fbx / .obj / .glb / .dxf"), label=iface_("Revision File Path (For Diff & Sync)"))
        b.gap(4)
        b.buttons([
            ("bim_diagnose", None, iface_("Diagnose CAD/BIM"), "primary", True),
            ("bim_clean_planar", None, iface_("Planar Clean & Bevel"), "secondary", True),
            ("bim_zfight", None, iface_("Fix Z-Fighting"), "secondary", True),
        ], align="left", height=26)
        b.gap(3)
        b.buttons([
            ("bim_auto_instance", None, iface_("Auto-Instance Families"), "secondary", True),
            ("bim_metric_uv", None, iface_("Metric 1m UVs"), "secondary", True),
            ("bim_rebuild", None, iface_("Rebuild Arch Element"), "secondary", bool(snap.selected_meshes)),
        ], align="left", height=26)
        b.gap(5)
        b.paragraph(iface_("3-Way Architect Revision Sync"), 12.0, kit.TEXT, leading=1.2)
        b.gap(3)
        can_sync = bool(self.file_field.text.strip()) and bool(snap.sync_baseline_rev)
        b.buttons([
            ("bim_reg_baseline", None, iface_("Register Rev 1 Baseline"), "secondary", True),
            ("bim_diff_rev", None, iface_("Diff Rev 2"), "secondary", can_sync),
            ("bim_apply_sync", None, iface_("Apply Sync"), "primary", can_sync),
        ], align="left", height=26)
        b.gap(3)
        b.buttons([
            ("browse_file", None, iface_("Pick Revision File..."), "secondary", True),
            ("bim_clear_overlay", None, iface_("Clear Diff Colors"), "secondary", True),
            ("done", None, iface_(DONE), "secondary", True),
        ], align="left", height=26)

    def _build_sun_plans(self, b, snap):
        b.text_field("field", "output", self.output_field, placeholder=iface_(OUT_PH), label=iface_(OUT_LABEL))
        b.gap(3)
        b.paragraph(iface_(VIEW_LABEL), 11.5, kit.MUTED, leading=1.2)
        b.gap(2)
        b.choice("drawing_view", [(k, iface_(l)) for k, l in DRAWING_VIEWS], self.drawing_view, "choice_open",
                 open=lambda: not self.fold.folded and self.tab == "SUN_PLANS" and self.open_choice == "drawing_view",
                 close_action="choice_close")
        b.gap(4)
        b.slider("slider", "cut_height", iface_("Section Cut Height"), self.cut_height, 0.0, 20.0, unit="m")
        b.gap(2)
        b.slider("slider", "latitude", iface_("Latitude"), self.latitude, -66.0, 66.0, unit="°")
        b.gap(2)
        b.slider("slider", "longitude", iface_("Longitude"), self.longitude, -180.0, 180.0, unit="°")
        b.gap(2)
        b.slider("slider", "month", iface_("Month"), self.month, 1, 12, unit="")
        b.gap(2)
        b.slider("slider", "hour", iface_("Solar Hour"), self.hour, 6.0, 20.0, unit="h")
        b.gap(5)
        b.buttons([
            ("section_cut", None, iface_("Live Section Cut"), "primary", snap.selected_meshes > 0),
            ("export_2d", None, iface_("Export 2D Plan"), "secondary", True),
        ], align="left", height=28)
        b.gap(4)
        b.buttons([
            ("solar_sky", None, iface_("NOAA Solar Sky"), "secondary", True),
            ("daylight_map", None, iface_("Daylight Heatmap"), "secondary", bool(snap.mesh_name)),
            ("done", None, iface_(DONE), "secondary", True),
        ], align="left", height=28)

    def _build_interior(self, b, snap):
        b.paragraph(iface_(FLOOR_LABEL), 11.5, kit.MUTED, leading=1.2)
        b.gap(2)
        b.choice("floor_pattern", [(k, iface_(l)) for k, l in FLOOR_PATTERNS], self.floor_pattern, "choice_open",
                 open=lambda: not self.fold.folded and self.tab == "INTERIOR" and self.open_choice == "floor_pattern",
                 close_action="choice_close")
        b.gap(3)
        b.paragraph(iface_(MILLWORK_LABEL), 11.5, kit.MUTED, leading=1.2)
        b.gap(2)
        b.choice("millwork_type", [(k, iface_(l)) for k, l in MILLWORK_TYPES], self.millwork_type, "choice_open",
                 open=lambda: not self.fold.folded and self.tab == "INTERIOR" and self.open_choice == "millwork_type",
                 close_action="choice_close")
        b.gap(3)
        b.paragraph(iface_(KELVIN_LABEL), 11.5, kit.MUTED, leading=1.2)
        b.gap(2)
        b.choice("kelvin_preset", [(k, iface_(l)) for k, l in KELVIN_PRESETS], self.kelvin_preset, "choice_open",
                 open=lambda: not self.fold.folded and self.tab == "INTERIOR" and self.open_choice == "kelvin_preset",
                 close_action="choice_close")
        b.gap(4)
        b.buttons([
            ("floor_plan_bim", None, iface_("Plan -> BIM Shell"), "primary", True),
            ("interior_shot", None, iface_("1-Click Interior Shot"), "secondary", True),
            ("cutaway_restore", None, iface_("Restore Cutaway"), "secondary", True),
        ], align="left", height=28)
        b.gap(3)
        b.buttons([
            ("floor_gen", None, iface_("FloorGenerator"), "secondary", True),
            ("molding_millwork", None, iface_("Millwork / Trim"), "secondary", True),
        ], align="left", height=28)
        b.gap(3)
        b.buttons([
            ("ffe_schedule", None, iface_("FF&E CSV/JSON"), "secondary", True),
            ("takes_360", None, iface_("360° Takes A/B/C"), "secondary", True),
            ("done", None, iface_(DONE), "secondary", True),
        ], align="left", height=28)

    def _build_print_prep(self, b, snap):
        has_mesh = bool(snap.mesh_name)
        b.paragraph(iface_(PRINT_KEY_LABEL), 11.5, kit.MUTED, leading=1.2)
        b.gap(2)
        b.choice("print_key_type", [(k, iface_(l)) for k, l in PRINT_KEYS], self.print_key_type, "choice_open",
                 open=lambda: not self.fold.folded and self.tab == "PRINT_PREP" and self.open_choice == "print_key_type",
                 close_action="choice_close")
        b.gap(4)
        b.buttons([
            ("print_overhang", None, iface_("Overhang Heatmap"), "primary", has_mesh),
            ("print_clear_heatmap", None, iface_("Clear Heatmap"), "secondary", has_mesh),
            ("print_hollow", None, iface_("Hollow + Drain Holes"), "secondary", has_mesh),
        ], align="left", height=28)
        b.gap(3)
        b.buttons([
            ("print_split", None, iface_("Keyed Cut & Pin"), "secondary", has_mesh),
            ("print_3mf", None, iface_("Multi-Filament .3mf"), "secondary", has_mesh),
        ], align="left", height=28)
        b.gap(4)
        b.rule()
        b.gap(4)
        b.paragraph(iface_(MAKER_PROC_LABEL), 11.5, kit.MUTED, leading=1.2)
        b.gap(2)
        b.segmented("maker_proc", [(k, l) for k, l in MAKER_PROCS], self.maker_proc, width=b.inner)
        b.gap(3)
        b.paragraph(iface_(MAKER_SIZE_LABEL), 11.5, kit.MUTED, leading=1.2)
        b.gap(2)
        b.choice("maker_size", [(k, l) for k, l in MAKER_SIZES], self.maker_size, "choice_open",
                 open=lambda: not self.fold.folded and self.tab == "PRINT_PREP" and self.open_choice == "maker_size",
                 close_action="choice_close")
        b.gap(3)
        b.paragraph(iface_(MAKER_GF_LABEL), 11.5, kit.MUTED, leading=1.2)
        b.gap(2)
        b.segmented("maker_gf_size", [(k, l) for k, l in MAKER_GF_SIZES], self.maker_gf_size, width=b.inner)
        b.gap(4)
        b.buttons([
            ("maker_bolt", None, iface_("ISO Bolt"), "secondary", True),
            ("maker_nut", None, iface_("ISO Nut"), "secondary", True),
            ("maker_insert", None, iface_("Insert Pocket"), "secondary", True),
        ], align="left", height=26)
        b.gap(3)
        b.buttons([
            ("maker_snap", None, iface_("Snap-Fit"), "secondary", True),
            ("maker_hinge", None, iface_("Living Hinge"), "secondary", True),
        ], align="left", height=26)
        b.gap(3)
        b.buttons([
            ("maker_gf_bin", None, iface_("Gridfinity Bin"), "secondary", True),
            ("maker_gf_plate", None, iface_("Gridfinity Plate"), "secondary", True),
            ("done", None, iface_(DONE), "secondary", True),
        ], align="left", height=26)

    def _build_product(self, b, snap):
        b.paragraph(iface_(PACK_TPL_LABEL), 11.5, kit.MUTED, leading=1.2)
        b.gap(2)
        b.choice("pack_template", [(k, iface_(l)) for k, l in PACK_TEMPLATES], self.pack_template, "choice_open",
                 open=lambda: not self.fold.folded and self.tab == "PRODUCT" and self.open_choice == "pack_template",
                 close_action="choice_close")
        b.gap(3)
        b.slider("slider", "pack_fold", iface_(PACK_FOLD_LABEL), self.pack_fold, 0.0, 1.0, unit="")
        b.gap(3)
        b.paragraph(iface_(PACK_EXPLODE_LABEL), 11.5, kit.MUTED, leading=1.2)
        b.gap(2)
        b.segmented("pack_explode_mode", [(k, iface_(l)) for k, l in PACK_EXPLODE_MODES], self.pack_explode_mode, width=b.inner)
        b.gap(5)
        b.buttons([
            ("pack_create", None, iface_("Create Dieline"), "primary", True),
            ("pack_fold_static", None, iface_("Set Fold"), "secondary", bool(snap.mesh_name)),
            ("pack_fold_apply", None, iface_("Animate Fold"), "secondary", bool(snap.mesh_name)),
        ], align="left", height=28)
        b.gap(4)
        b.buttons([
            ("pack_explode", None, iface_("Explode Selected"), "secondary", snap.selected_meshes > 0),
            ("pack_reset", None, iface_("Reset Explode"), "secondary", True),
            ("done", None, iface_(DONE), "secondary", True),
        ], align="left", height=28)

    def _build_scan(self, b, snap):
        has_cloud = bool(snap.cloud_name or snap.mesh_name)
        has_path = bool(self.scan_field.text.strip())
        b.paragraph(iface_(SCAN_HINT), 11.5, kit.MUTED, leading=1.25)
        b.gap(4)
        b.text_field("field", "scan", self.scan_field, placeholder=iface_("Path to .las, .laz, .e57, .xyz or .pts scan"), label=iface_("LiDAR Point Cloud Path"))
        b.gap(4)
        b.buttons([
            ("browse_file", None, iface_("Pick Scan..."), "secondary", True),
            ("lidar_import", None, iface_("Import LiDAR"), "primary", has_path),
            ("lidar_inspect", None, iface_("Inspect"), "secondary", has_cloud or has_path),
        ], align="left", height=28)
        b.gap(3)
        b.buttons([
            ("lidar_downsample", None, iface_("Downsample"), "secondary", has_cloud),
            ("lidar_clean", None, iface_("Clean SOR"), "secondary", has_cloud),
            ("lidar_commit", None, iface_("Commit"), "secondary", has_cloud),
        ], align="left", height=26)
        b.gap(3)
        b.buttons([
            ("lidar_planes", None, iface_("Extract Planes"), "secondary", has_cloud),
            ("lidar_to_bim", None, iface_("Scan-to-BIM"), "secondary", has_cloud),
            ("done", None, iface_(DONE), "secondary", True),
        ], align="left", height=26)

    def _params(self):
        return {
            "cad_format": self.cad_format,
            "filepath": self.file_field.text.strip(),
            "scan_filepath": self.scan_field.text.strip(),
            "live_dims": bool(self.live_dims),
            "attribute_name": self.attr_field.text.strip() or "angelo_field_weight",
            "attr_mode": self.attr_mode,
            "bim_element": self.bim_element,
            "bim_height": float(self.bim_height),
            "bim_thick": float(self.bim_thick),
            "drawing_view": self.drawing_view,
            "cut_height": float(self.cut_height),
            "latitude": float(self.latitude),
            "longitude": float(self.longitude),
            "month": int(self.month),
            "hour": float(self.hour),
            "floor_pattern": self.floor_pattern,
            "millwork_type": self.millwork_type,
            "kelvin_preset": self.kelvin_preset,
            "print_key_type": self.print_key_type,
            "maker_size": self.maker_size,
            "maker_proc": self.maker_proc,
            "maker_gf_size": self.maker_gf_size,
            "pack_template": self.pack_template,
            "pack_fold": float(self.pack_fold),
            "pack_explode_mode": self.pack_explode_mode,
            "output_dir": self.output_field.text.strip(),
        }

    def key_event(self, event, host):
        if pal.card_field_key(self._fields, event):
            self._version += 1
            host.redraw()
            return True
        return False

    def act(self, action, value, host):
        if pal.card_field_act(self._fields, action, value):
            self.open_choice = None
            self._version += 1
            host.redraw()
            return
        pal.card_field_blur(self._fields)
        if action in ("collapse", "expand"):
            self.open_choice = None
            self.fold.toggle()
            SESSION["collapsed"] = self.fold.folded
        elif action == "choice_open":
            self.open_choice = None if self.open_choice == value else value
        elif action == "choice_close":
            self.open_choice = None
        elif self.open_choice is not None and action in ("done", "close", "dismiss"):
            self.open_choice = None
        elif action in ("done", "close", "dismiss"):
            host.close("done")
            return
        elif action == "tab":
            self.tab, self.open_choice = value, None
        elif action == "cad_format":
            self.cad_format, self.open_choice = value, None
        elif action == "attr_mode":
            self.attr_mode, self.open_choice = value, None
        elif action == "bim_element":
            self.bim_element, self.open_choice = value, None
        elif action == "drawing_view":
            self.drawing_view, self.open_choice = value, None
        elif action in ("floor_pattern", "millwork_type", "kelvin_preset", "print_key_type", "maker_size", "maker_proc", "maker_gf_size", "pack_template", "pack_explode_mode"):
            setattr(self, action, value)
            self.open_choice = None
        elif action == "toggle_dims":
            self.live_dims = not self.live_dims
        elif ctrl.step_slider(self, action, value, SLIDER_SPECS):
            pass
        elif action == "browse_file":
            self.open_choice = None
            ok, kind, title, body = self.source.browse_file(host)
            if ok:
                self.status, self.error = (kind, title, body), ""
            else:
                self.error, self.status = title, None
        elif action in self.scene_actions:
            self.open_choice = None
            ok, kind, title, body = self.source.apply(action, self._params(), host)
            if ok:
                self.status, self.error = (kind, title, body), ""
            else:
                self.error, self.status = title, None
        self._version += 1
        host.redraw()
