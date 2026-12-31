# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Dedicated Game Dev Studio card: Cage Bake, UV/Trim, LOD, Collision Hulls, Preflight & Live Engine Link (NO_NUMPY_OK)."""

from dataclasses import dataclass

from . import (
    card_fold,
    card_keep_clear as keep,
    card_kit as kit,
    studio_card_controls as ctrl,
    studio_command_palette as pal,
)
from .ui_kit_field import FieldState
from .ui_text import iface_, is_rtl, join, language, n_
from .studios.gsplat_rig import card_section as gs_sec
from .studios.level_blockout import card_section as ld_sec

KIND = "game_dev"
WIDTH = 440

TITLE = n_("Game Dev Studio")
SUBTITLE = n_("Cage PBR bake, UV/LOD/hulls, Live Link, VAT & animated 3DGS/4DGS splats.")
CHIP_ACTIVE = n_("Target: {name}")
CHIP_NONE = n_("Select a mesh object")
CHIP_GN = n_("GeoNodes: {name}")
TAB_ASSETS = n_("Assets")
TAB_LINK = n_("Link")
TAB_VAT = n_("VAT")
TAB_BAKE_CAGE = n_("Cage")
TAB_SHADERS = n_("Shaders")
CAGE_HINT = n_("Marmoset-grade paintable normal skew & cage offset vertex groups, _low/_high matching & BVH miss preview.")
SHADERS_HINT = n_("Translate Blender procedural shaders to UE5 HLSL/Python, Unity URP/HDRP, Godot 4 & Three.js TSL with auto fallback baking.")
VAT_MODE_LABEL = n_("VAT Deformation Mode")
GR_ENGINE_LABEL = n_("Game-Ready Target Engine")
GR_DELIGHT_TOGGLE = n_("Surface-SH Albedo Delighting")
GR_ENGINES = (
    ("UNREAL", n_("Unreal 5 (ORM / DirectX)")),
    ("UNITY_URP", n_("Unity URP (OpenGL)")),
    ("UNITY_HDRP", n_("Unity HDRP (MaskMap)")),
    ("GODOT", n_("Godot 4 (ORM / OpenGL)")),
)
PROFILE_LABEL = n_("Engine Profile")
UV_LABEL = n_("UV / Trim Prep")
HULL_LABEL = n_("Collision Hull Mode")
LINK_ENGINE_LABEL = n_("Live Link Engine")
MODIFIER_LABEL = n_("Geometry Nodes Modifier")
MODIFIER_PH = n_("Auto-detect first Geometry Nodes modifier")
OUTPUT_LABEL = n_("Output Folder")
OUTPUT_PH = n_("Project Exports/GameDev folder")
TOKEN_LABEL = n_("Auth Token (Optional)")
TOKEN_PH = n_("Bearer token for Angelo Link recook")
DONE = n_("Done")

TABS = (
    ("ASSETS", TAB_ASSETS),
    ("LIVE_LINK", TAB_LINK),
    ("VAT_CLEANUP", TAB_VAT),
    ("BAKE_CAGE", TAB_BAKE_CAGE),
    ("SHADERS", TAB_SHADERS),
    ("GSPLAT", gs_sec.TAB_GSPLAT),
    ("BLOCKOUT", ld_sec.TAB_BLOCKOUT),
)
VAT_MODES = (
    ("SOFT_BODY", n_("Soft-Body / Cloth")),
    ("RIGID_BODY", n_("Rigid-Body Destruction")),
    ("FLUID_TOPOLOGY", n_("Changing-Topology Fluid")),
)
ENGINE_PROFILES = (
    ("UE5_HUMANOID", n_("Unreal 5")),
    ("UNITY_HUMANOID", n_("Unity")),
    ("GODOT_HUMANOID", n_("Godot 4")),
    ("VRM_HUMANOID", n_("VRM")),
)
UV_OPS = (
    ("LIGHTMAP_UV2", n_("Lightmap UV2")),
    ("EQUALIZE_TEXEL_DENSITY", n_("Texel Density")),
    ("TRIM_SHEET_SNAP", n_("Trim Sheet")),
    ("PACK_ORM_CHANNELS", n_("Pack ORM")),
)
HULL_MODES = (
    ("CONVEX_DECOMPOSITION", n_("Convex Hulls")),
    ("FIT_BOX", n_("Box")),
    ("FIT_SPHERE", n_("Sphere")),
    ("FIT_CAPSULE", n_("Capsule")),
    ("AUTO_BEST", n_("Auto Fit")),
)
LINK_ENGINES = (
    ("UNITY", n_("Unity")),
    ("UNREAL", n_("Unreal")),
    ("GODOT", n_("Godot 4")),
    ("ALL", n_("All Engines")),
)
SLIDER_SPECS = {
    "cage_offset": ("cage_offset", 0.005, 0.50, 0.005),
    "bake_res": ("bake_res", 128, 2048, 128),
    "lod_levels": ("lod_levels", 1, 4, 1),
    "lod_ratio": ("lod_ratio", 0.15, 0.85, 0.05),
    "max_hulls": ("max_hulls", 1, 24, 1),
    "vat_frames": ("vat_frames", 8, 240, 8),
    "target_faces": ("target_faces", 500, 25000, 500),
    **gs_sec.GSPLAT_SLIDER_SPECS,
}
CHIP_DONE, CHIP_WARN, ERROR_KIND = "done", "needs_you", "error"  # i18n: status kinds
SESSION = {"collapsed": None, "anchor": None}


def place_at(builder, region_w, region_h, anchor):
    s, width, height, margin = builder.s, builder.width, builder.height(), 8 * builder.s
    x = min(max(anchor[0], margin), max(region_w - width - margin, margin))
    top = min(max(region_h - anchor[1], min(height + margin, region_h - 10 * s)), region_h - margin)
    return builder.place(x, top, False, (region_w, region_h))


@dataclass(frozen=True)
class Snapshot:
    mesh_name: str = ""
    gn_modifier: str = ""
    default_output_dir: str = ""
    keep_clear: tuple = keep.NOTHING
    splat_name: str = ""
    splat_count: int = 0
    splat_bound_mesh: str = ""
    splat_has_rig: bool = False
    splat_heatmap_on: bool = False
    splat_topology_ok: bool = True
    splat_sh_degree: int = 0
    splat_scale_mode: str = ""
    splat_scale_mult: float = 1.0
    splat_opacity_mult: float = 1.0
    mesh_has_uv: bool = False
    mesh_tex_count: int = 0
    scene_frame_start: int = 1
    scene_frame_end: int = 24
    default_gs_output_dir: str = ""


class GameDevCard(kit.BaseCard):
    kind, modal, priority, cancel_action, outside_dismisses = KIND, False, 30, "done", False
    drag_action = "move"
    scene_actions = frozenset({
        "cage_bake", "uv_prep", "lod_chain", "collision_hulls", "preflight",
        "inspect_link", "export_link",
        "vat_bake", "flipbook_pack", "livelink_v2", "ai_mesh_cleanup",
        "game_ready_run", "game_ready_restore",
        "cage_match", "cage_init", "cage_auto_unskew", "cage_preview_rays",
        "shader_inspect", "shader_translate", "shader_bake", "shader_export",
        "gs_mesh_to_anim", "gs_bind_captured", "gs_update_rig", "gs_heatmap",
        "gs_optimize", "gs_unbind", "gs_remove", "gs_export_4dgs",
        *ld_sec.BLOCKOUT_ACTIONS,
    })

    def __init__(self, source):
        self.source = source
        self.tab = "ASSETS"
        self.engine_profile = "UE5_HUMANOID"
        self.uv_op = "LIGHTMAP_UV2"
        self.hull_mode = "CONVEX_DECOMPOSITION"
        self.link_engine = "ALL"
        self.vat_mode = "SOFT_BODY"
        self.gr_engine = "UNREAL"
        self.gr_delight = True
        self.cage_offset = 0.05
        self.bake_res = 512
        self.lod_levels = 3
        self.lod_ratio = 0.50
        self.max_hulls = 8
        self.vat_frames = 24
        self.target_faces = 2500
        self.bake_impostor = False
        self.stream_glb = True
        self.gs_sampling = "ADAPTIVE"
        self.gs_scale_mode = "ANISOTROPIC"
        self.gs_export_fmt = "SPZ_V2"
        self.gs_target_splats = 35000
        self.gs_silhouette = 0.75
        self.gs_keep_ratio = 0.50
        self.gs_scale_mult = 1.0
        self.gs_opacity_mult = 1.0
        self.gs_attach_rig = True
        self.gs_relight = True
        self.gs_hide_source = False
        self.gs_frame_start = 1
        self.gs_frame_end = 24
        self.gs_overwrite = False
        self.gs_confirm_remove = False
        self.modifier_field = FieldState()
        self.output_field = FieldState()
        self.gs_output_field = FieldState()
        self.token_field = FieldState(secret=True)
        self._fields = {
            "modifier": self.modifier_field,
            "output": self.output_field,
            "gs_output": self.gs_output_field,
            "token": self.token_field,
        }
        self._seeded_output = False
        self._seeded_gs_output = False
        self._seeded_gs_frames = False
        self._synced_splat_key = ""
        self.open_choice = None
        self.status = None
        self.error = ""
        self.error_body = ""
        self._version = 0
        self.fold = card_fold.Fold(SESSION["collapsed"])
        self.screen = keep.NOTHING
        self.region_h = 0

    def editor_fields(self):
        return tuple(self._fields.values())

    def drag(self, x, top):
        SESSION["anchor"] = (x, self.region_h - top)

    def undrag(self):
        SESSION["anchor"] = None

    def select_target_tab(self, target_tab):
        tok = str(target_tab or "").strip().upper()
        if tok in ("GAME_READY", "CLEANUP", "VAT_CLEANUP", "VAT_LIVELINK"):
            self.tab = "VAT_CLEANUP"
        elif tok in ("GSPLAT", "GSPLAT_RIG", "SPLATS", "3DGS"):
            self.tab = "GSPLAT"
        elif tok in ("LIVE_LINK", "LINK"):
            self.tab = "LIVE_LINK"
        elif tok in ("BAKE_CAGE", "CAGE", "SKEW_CAGE"):
            self.tab = "BAKE_CAGE"
        elif tok in ("SHADERS", "SHADER_TRANSLATE", "TRANSLATE"):
            self.tab = "SHADERS"
        elif tok in ("BLOCKOUT", "LEVEL_BLOCKOUT", "GREYBOX", "LD"):
            self.tab = "BLOCKOUT"
        elif tok == "ASSETS":
            self.tab = "ASSETS"
        self.open_choice = None
        self._version += 1

    def reveal_control(self, action, value=None):
        """Unfold card and select the tab owning ``action`` for Coach spotlighting."""
        if self.fold.folded:
            self.fold.folded = False
            SESSION["collapsed"] = False
        act = str(action or "")
        if act in ld_sec.BLOCKOUT_ACTIONS or act.startswith("ld_"):
            self.tab = "BLOCKOUT"
        elif act.startswith("shader_"):
            self.tab = "SHADERS"
        elif act.startswith("cage_") and act != "cage_bake":
            self.tab = "BAKE_CAGE"
        elif act.startswith("gs_"):
            self.tab = "GSPLAT"
        elif act in ("vat_bake", "flipbook_pack", "livelink_v2", "ai_mesh_cleanup", "game_ready_run", "game_ready_restore"):
            self.tab = "VAT_CLEANUP"
        elif act in ("export_link", "inspect_link"):
            self.tab = "LIVE_LINK"
        elif act in ("cage_bake", "uv_prep", "lod_chain", "collision_hulls", "preflight"):
            self.tab = "ASSETS"
        self.open_choice = None
        self._version += 1
        return True

    def _sync_defaults(self, snap):
        if not self._seeded_output and not self.output_field.text and snap.default_output_dir:
            self.output_field.text = snap.default_output_dir
            self._seeded_output = True
        gs_def = getattr(snap, "default_gs_output_dir", "") or ""
        if not self._seeded_gs_output and not self.gs_output_field.text and gs_def:
            self.gs_output_field.text = gs_def
            self._seeded_gs_output = True
        if not self._seeded_gs_frames:
            fs = int(getattr(snap, "scene_frame_start", 1) or 1)
            fe = int(getattr(snap, "scene_frame_end", 24) or 24)
            if fe >= fs:
                self.gs_frame_start = fs
                self.gs_frame_end = fe
                self._seeded_gs_frames = True
        splat_key = f"{snap.splat_name}|{snap.splat_bound_mesh}" if snap.splat_name else ""
        if splat_key and splat_key != self._synced_splat_key:
            self._synced_splat_key = splat_key
            self.gs_confirm_remove = False
            if getattr(snap, "splat_has_rig", False):
                if getattr(snap, "splat_scale_mode", ""):
                    self.gs_scale_mode = snap.splat_scale_mode
                self.gs_scale_mult = float(getattr(snap, "splat_scale_mult", 1.0) or 1.0)
                self.gs_opacity_mult = float(getattr(snap, "splat_opacity_mult", 1.0) or 1.0)
        elif not splat_key:
            self._synced_splat_key = ""
            self.gs_confirm_remove = False

    def version(self):
        snap = self.source.snapshot()
        self.screen = snap.keep_clear
        self._sync_defaults(snap)
        return (
            snap.mesh_name, snap.gn_modifier, snap.keep_clear, snap.splat_name, snap.splat_count,
            snap.splat_bound_mesh, snap.splat_has_rig, snap.splat_heatmap_on, snap.splat_topology_ok,
            snap.splat_sh_degree, snap.mesh_has_uv, snap.mesh_tex_count, self.tab,
            self.engine_profile, self.uv_op, self.hull_mode, self.link_engine, self.vat_mode,
            self.gr_engine, self.gr_delight,
            self.gs_sampling, self.gs_scale_mode, self.gs_export_fmt, self.gs_target_splats,
            self.gs_silhouette, self.gs_keep_ratio, self.gs_scale_mult, self.gs_opacity_mult,
            self.gs_attach_rig, self.gs_relight, self.gs_hide_source,
            self.gs_frame_start, self.gs_frame_end, self.gs_overwrite, self.gs_confirm_remove,
            self.cage_offset, self.bake_res, self.lod_levels, self.lod_ratio, self.max_hulls,
            self.vat_frames, self.target_faces,
            self.bake_impostor, self.stream_glb,
            self.modifier_field.text, self.modifier_field.editing,
            self.output_field.text, self.output_field.editing,
            self.gs_output_field.text, self.gs_output_field.editing,
            self.token_field.text, self.token_field.editing, self.token_field.revealed,
            self.open_choice, self.status, self.error, self.error_body, self.fold.folded,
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
        if self.tab == "GSPLAT" and snap.splat_name:
            chip = iface_(gs_sec.CHIP_SPLAT, name=snap.splat_name, count=snap.splat_count)
        elif snap.mesh_name:
            chip = iface_(CHIP_ACTIVE, name=snap.mesh_name)
        else:
            chip = iface_(gs_sec.CHIP_SELECT_HINT) if self.tab == "GSPLAT" else iface_(CHIP_NONE)
        b.heading(join([iface_(TITLE), chip], card_fold.SEPARATOR), 15, width=b.inner - 2 * 28 * b.s - 16 * b.s)
        b.title_handle(self.drag_action, b.y + 6 * b.s, click="expand")
        b.collapse_button("collapse", True)
        b.close_button("done")
        return b

    def _build(self, view, scale, region_w, ui, snap, folded=False):
        b = kit.Builder(view, scale, min(WIDTH * scale, region_w - 40 * scale), ui, padding=16)
        if folded:
            return self._folded(b, snap)
        top = b.y
        b.icon("engine_export", b.pad, b.y, 34)
        text_x = b.pad + 44 * b.s
        b.paragraph(iface_(TITLE), 16.5, kit.TEXT, x=text_x, width=b.width - text_x - b.pad - 56 * b.s, leading=1.25)
        b.header_bottom = max(b.y, top + 34 * b.s)
        b.title_handle(self.drag_action, b.header_bottom, click=None)
        b.y = b.header_bottom + 4 * b.s
        if self.tab == "GSPLAT":
            chips = []
            if snap.splat_name:
                chips.append((CHIP_DONE, iface_(gs_sec.CHIP_SPLAT, name=snap.splat_name, count=snap.splat_count)))
            if snap.mesh_name:
                chips.append((CHIP_DONE, iface_(CHIP_ACTIVE, name=snap.mesh_name)))
            if not chips:
                chips.append((CHIP_WARN, iface_(gs_sec.CHIP_SELECT_HINT)))
        else:
            chips = [(CHIP_DONE if snap.mesh_name else CHIP_WARN,
                      iface_(CHIP_ACTIVE, name=snap.mesh_name) if snap.mesh_name else iface_(CHIP_NONE))]
            if snap.gn_modifier:
                chips.append((CHIP_DONE, iface_(CHIP_GN, name=snap.gn_modifier)))
        b.chips(chips)
        b.gap(4)
        b.paragraph(iface_(SUBTITLE), 11.5, kit.MUTED, leading=1.2)
        b.gap(5)
        b.segmented("tab", [(k, iface_(l)) for k, l in TABS], self.tab, width=b.inner)
        b.gap(5)
        if self.error:
            b.notice(ERROR_KIND, self.error, self.error_body)
            b.gap(5)
        elif self.status:
            kind, title, body = self.status
            b.notice(kind, title, body)
            b.gap(5)
        if self.tab == "ASSETS":
            self._build_assets(b, snap)
        elif self.tab == "VAT_CLEANUP":
            self._build_vat_cleanup(b, snap)
        elif self.tab == "BAKE_CAGE":
            self._build_bake_cage(b, snap)
        elif self.tab == "SHADERS":
            self._build_shaders(b, snap)
        elif self.tab == "BLOCKOUT":
            self._build_blockout(b, snap)
        elif self.tab == "GSPLAT":
            gs_sec.build_gsplat_tab(self, b, snap)
        else:
            self._build_live_link(b, snap)
        b.collapse_button("collapse", False)
        b.close_button("done")
        return b

    def _build_assets(self, b, snap):
        has_mesh = bool(snap.mesh_name)
        b.paragraph(iface_(PROFILE_LABEL), 11.5, kit.MUTED, leading=1.2)
        b.gap(2)
        b.choice("engine_profile", [(k, iface_(l)) for k, l in ENGINE_PROFILES], self.engine_profile, "choice_open",
                 open=lambda: not self.fold.folded and self.tab == "ASSETS" and self.open_choice == "engine_profile",
                 close_action="choice_close")
        b.gap(3)
        b.paragraph(iface_(UV_LABEL), 11.5, kit.MUTED, leading=1.2)
        b.gap(2)
        b.choice("uv_op", [(k, iface_(l)) for k, l in UV_OPS], self.uv_op, "choice_open",
                 open=lambda: not self.fold.folded and self.tab == "ASSETS" and self.open_choice == "uv_op",
                 close_action="choice_close")
        b.gap(3)
        b.paragraph(iface_(HULL_LABEL), 11.5, kit.MUTED, leading=1.2)
        b.gap(2)
        b.choice("hull_mode", [(k, iface_(l)) for k, l in HULL_MODES], self.hull_mode, "choice_open",
                 open=lambda: not self.fold.folded and self.tab == "ASSETS" and self.open_choice == "hull_mode",
                 close_action="choice_close")
        b.gap(4)
        b.slider("slider", "cage_offset", iface_("Cage Extrusion"), self.cage_offset, 0.005, 0.50, unit="m")
        b.gap(2)
        b.slider("slider", "bake_res", iface_("Bake Resolution"), self.bake_res, 128, 2048, unit="px")
        b.gap(2)
        b.slider("slider", "lod_levels", iface_("LOD Levels"), self.lod_levels, 1, 4, unit="")
        b.gap(2)
        b.slider("slider", "lod_ratio", iface_("LOD1 Target Ratio"), self.lod_ratio, 0.15, 0.85, unit="")
        b.gap(2)
        b.slider("slider", "max_hulls", iface_("Max Collision Hulls"), self.max_hulls, 1, 24, unit="")
        b.gap(2)
        b.toggle("toggle_impostor", None, iface_("Bake Octahedral Impostor"), self.bake_impostor)
        b.gap(5)
        b.buttons([
            ("cage_bake", None, iface_("Cage Bake"), "primary", has_mesh),
            ("uv_prep", None, iface_("UV / Trim Prep"), "secondary", has_mesh),
            ("lod_chain", None, iface_("LOD Chain"), "secondary", has_mesh),
        ], align="left", height=28)
        b.gap(4)
        b.buttons([
            ("collision_hulls", None, iface_("Collision Hulls"), "secondary", has_mesh),
            ("preflight", None, iface_("Pre-Export Check"), "secondary", has_mesh),
            ("done", None, iface_(DONE), "secondary", True),
        ], align="left", height=28)

    def _build_live_link(self, b, snap):
        has_mesh = bool(snap.mesh_name)
        b.paragraph(iface_(LINK_ENGINE_LABEL), 11.5, kit.MUTED, leading=1.2)
        b.gap(2)
        b.choice("link_engine", [(k, iface_(l)) for k, l in LINK_ENGINES], self.link_engine, "choice_open",
                 open=lambda: not self.fold.folded and self.tab == "LIVE_LINK" and self.open_choice == "link_engine",
                 close_action="choice_close")
        b.gap(4)
        b.text_field("field", "modifier", self.modifier_field, placeholder=iface_(MODIFIER_PH),
                     label=iface_(MODIFIER_LABEL))
        b.gap(4)
        b.text_field("field", "output", self.output_field, placeholder=iface_(OUTPUT_PH),
                     label=iface_(OUTPUT_LABEL))
        b.gap(4)
        b.text_field("field", "token", self.token_field, placeholder=iface_(TOKEN_PH),
                     label=iface_(TOKEN_LABEL))
        b.gap(4)
        b.toggle("toggle_glb", None, iface_("Stream Live GLB Mesh"), self.stream_glb)
        b.gap(6)
        b.buttons([
            ("export_link", None, iface_("Export & Sync Live"), "primary", has_mesh),
            ("inspect_link", None, iface_("Inspect Params"), "secondary", has_mesh),
            ("done", None, iface_(DONE), "secondary", True),
        ], align="left", height=30)

    def _build_vat_cleanup(self, b, snap):
        has_mesh = bool(snap.mesh_name)
        b.paragraph(iface_(GR_ENGINE_LABEL), 11.5, kit.MUTED, leading=1.2)
        b.gap(2)
        b.choice("gr_engine", [(k, iface_(l)) for k, l in GR_ENGINES], self.gr_engine, "choice_open",
                 open=lambda: not self.fold.folded and self.tab == "VAT_CLEANUP" and self.open_choice == "gr_engine",
                 close_action="choice_close")
        b.gap(3)
        b.slider("slider", "target_faces", iface_("Retopo Target Faces"), self.target_faces, 500, 25000, unit="")
        b.gap(2)
        b.slider("slider", "bake_res", iface_("Bake Resolution"), self.bake_res, 128, 2048, unit="px")
        b.gap(2)
        b.toggle("toggle_gr_delight", None, iface_(GR_DELIGHT_TOGGLE), self.gr_delight)
        b.gap(4)
        b.buttons([
            ("game_ready_run", None, iface_("Run Game-Ready Pipeline"), "primary", has_mesh),
            ("game_ready_restore", None, iface_("Restore Source"), "secondary", has_mesh),
        ], align="left", height=28)
        b.gap(5)
        b.rule()
        b.gap(4)
        b.paragraph(iface_(VAT_MODE_LABEL), 11.5, kit.MUTED, leading=1.2)
        b.gap(2)
        b.choice("vat_mode", [(k, iface_(l)) for k, l in VAT_MODES], self.vat_mode, "choice_open",
                 open=lambda: not self.fold.folded and self.tab == "VAT_CLEANUP" and self.open_choice == "vat_mode",
                 close_action="choice_close")
        b.gap(3)
        b.slider("slider", "vat_frames", iface_("Animation Frames"), self.vat_frames, 8, 240, unit=" f")
        b.gap(3)
        b.text_field("field", "output", self.output_field, placeholder=iface_(OUTPUT_PH),
                     label=iface_(OUTPUT_LABEL))
        b.gap(4)
        b.buttons([
            ("vat_bake", None, iface_("Bake VAT + Shaders"), "secondary", has_mesh),
            ("flipbook_pack", None, iface_("Pack Flipbook"), "secondary", has_mesh),
        ], align="left", height=28)
        b.gap(4)
        b.buttons([
            ("livelink_v2", None, iface_("Live Link v2 Bundle"), "secondary", has_mesh),
            ("ai_mesh_cleanup", None, iface_("Quick Mesh Cleanup"), "secondary", has_mesh),
            ("done", None, iface_(DONE), "secondary", True),
        ], align="left", height=28)

    def _build_bake_cage(self, b, snap):
        has_mesh = bool(snap.mesh_name)
        b.paragraph(iface_(CAGE_HINT), 11.5, kit.MUTED, leading=1.25)
        b.gap(5)
        b.buttons([
            ("cage_match", None, iface_("Match _low / _high"), "secondary", True),
            ("cage_init", None, iface_("Init Paintable Cage"), "primary", has_mesh),
        ], align="left", height=28)
        b.gap(4)
        b.buttons([
            ("cage_auto_unskew", None, iface_("Auto-Unskew Normals"), "secondary", has_mesh),
            ("cage_preview_rays", None, iface_("Preview Miss Rays"), "secondary", has_mesh),
        ], align="left", height=28)
        b.gap(5)
        b.buttons([("done", None, iface_(DONE), "secondary", True)], align="left", height=28)

    def _build_shaders(self, b, snap):
        has_mesh = bool(snap.mesh_name)
        b.paragraph(iface_(SHADERS_HINT), 11.5, kit.MUTED, leading=1.25)
        b.gap(4)
        b.text_field("field", "output", self.output_field, placeholder=iface_(OUTPUT_PH),
                     label=iface_(OUTPUT_LABEL))
        b.gap(4)
        b.buttons([
            ("shader_inspect", None, iface_("Audit Shaders"), "secondary", True),
            ("shader_translate", None, iface_("Translate All Engines"), "primary", has_mesh),
        ], align="left", height=28)
        b.gap(3)
        b.buttons([
            ("shader_bake", None, iface_("Bake Fallbacks"), "secondary", has_mesh),
            ("shader_export", None, iface_("Export Shader Bundle"), "secondary", has_mesh),
            ("done", None, iface_(DONE), "secondary", True),
        ], align="left", height=28)

    def _build_blockout(self, b, snap):
        has_mesh = bool(snap.mesh_name)
        b.paragraph(iface_(ld_sec.BLOCKOUT_HINT), 11.5, kit.MUTED, leading=1.25)
        b.gap(4)
        b.buttons([
            ("ld_spawn_dummy", None, iface_("Scale Dummy"), "secondary", True),
            ("ld_create_shape", None, iface_("Add Ramp / Stairs"), "primary", True),
        ], align="left", height=28)
        b.gap(3)
        b.buttons([
            ("ld_check_traversal", None, iface_("Check Traversal"), "secondary", True),
            ("ld_sync_booleans", None, iface_("Sync Booleans"), "secondary", True),
            ("ld_apply_grid", None, iface_("Triplanar Grid"), "secondary", has_mesh),
        ], align="left", height=28)
        b.gap(3)
        b.buttons([
            ("ld_place_marker", None, iface_("Spawn Marker"), "secondary", True),
            ("ld_toggle_walkability", None, iface_("Walkability Overlay"), "secondary", True),
            ("done", None, iface_(DONE), "secondary", True),
        ], align="left", height=28)

    def _params(self):
        return {
            "engine_profile": self.engine_profile,
            "uv_op": self.uv_op,
            "hull_mode": self.hull_mode,
            "link_engine": self.link_engine,
            "vat_mode": self.vat_mode,
            "gr_engine": self.gr_engine,
            "gr_delight": bool(self.gr_delight),
            "cage_offset": float(self.cage_offset),
            "bake_res": int(self.bake_res),
            "lod_levels": int(self.lod_levels),
            "lod_ratio": float(self.lod_ratio),
            "max_hulls": int(self.max_hulls),
            "vat_frames": int(self.vat_frames),
            "target_faces": int(self.target_faces),
            "bake_impostor": bool(self.bake_impostor),
            "stream_glb": bool(self.stream_glb),
            "gs_sampling": self.gs_sampling,
            "gs_scale_mode": self.gs_scale_mode,
            "gs_export_fmt": self.gs_export_fmt,
            "gs_target_splats": int(self.gs_target_splats),
            "gs_silhouette": float(self.gs_silhouette),
            "gs_keep_ratio": float(self.gs_keep_ratio),
            "gs_scale_mult": float(self.gs_scale_mult),
            "gs_opacity_mult": float(self.gs_opacity_mult),
            "gs_attach_rig": bool(self.gs_attach_rig),
            "gs_relight": bool(self.gs_relight),
            "gs_hide_source": bool(self.gs_hide_source),
            "gs_frame_start": int(self.gs_frame_start),
            "gs_frame_end": int(max(self.gs_frame_start, self.gs_frame_end)),
            "gs_overwrite": bool(self.gs_overwrite),
            "gs_output_dir": self.gs_output_field.text.strip(),
            "modifier_name": self.modifier_field.text.strip(),
            "output_dir": self.output_field.text.strip(),
            "auth_token": self.token_field.text.strip(),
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
        if action != "gs_remove":
            self.gs_confirm_remove = False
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
        elif action == "engine_profile":
            self.engine_profile, self.open_choice = value, None
        elif action == "uv_op":
            self.uv_op, self.open_choice = value, None
        elif action == "hull_mode":
            self.hull_mode, self.open_choice = value, None
        elif action == "link_engine":
            self.link_engine, self.open_choice = value, None
        elif action == "vat_mode":
            self.vat_mode, self.open_choice = value, None
        elif action == "gr_engine":
            self.gr_engine, self.open_choice = value, None
        elif action == "gs_preset":
            try:
                self.gs_target_splats = int(value)
            except (TypeError, ValueError):
                pass
            self.open_choice = None
        elif action == "gs_sampling":
            self.gs_sampling, self.open_choice = value, None
        elif action == "gs_scale_mode":
            self.gs_scale_mode, self.open_choice = value, None
            snap = self.source.snapshot()
            if getattr(snap, "splat_has_rig", False):
                ok, kind, title, body = self.source.apply("gs_update_rig", self._params(), host)
                if ok:
                    self.status, self.error, self.error_body = (kind, title, body), "", ""
        elif action == "gs_export_fmt":
            self.gs_export_fmt, self.open_choice = value, None
        elif action == "toggle_gr_delight":
            self.gr_delight = not self.gr_delight
        elif action == "toggle_gs_rig":
            self.gs_attach_rig = not self.gs_attach_rig
        elif action == "toggle_gs_relight":
            self.gs_relight = not self.gs_relight
        elif action == "toggle_gs_hide_src":
            self.gs_hide_source = not self.gs_hide_source
        elif action == "toggle_gs_overwrite":
            self.gs_overwrite = not self.gs_overwrite
        elif action == "toggle_impostor":
            self.bake_impostor = not self.bake_impostor
        elif action == "toggle_glb":
            self.stream_glb = not self.stream_glb
        elif ctrl.step_slider(self, action, value, SLIDER_SPECS):
            if self.gs_frame_end < self.gs_frame_start:
                self.gs_frame_end = self.gs_frame_start
            slider_key = value[0] if isinstance(value, (tuple, list)) and value else ""
            if slider_key in ("gs_scale_mult", "gs_opacity_mult"):
                snap = self.source.snapshot()
                if getattr(snap, "splat_has_rig", False):
                    ok, kind, title, body = self.source.apply("gs_update_rig", self._params(), host)
                    if ok:
                        self.status, self.error, self.error_body = (kind, title, body), "", ""
        elif action == "gs_remove" and not self.gs_confirm_remove:
            self.open_choice = None
            self.gs_confirm_remove = True
            self.status = ("warn", iface_("Click 'Confirm Remove?' to delete the active 3DGS cloud."), "")
            self.error, self.error_body = "", ""
        elif action in self.scene_actions:
            self.open_choice = None
            self.gs_confirm_remove = False
            ok, kind, title, body = self.source.apply(action, self._params(), host)
            if ok:
                self.status, self.error, self.error_body = (kind, title, body), "", ""
            else:
                self.error, self.error_body, self.status = title, body, None
        self._version += 1
        host.redraw()
