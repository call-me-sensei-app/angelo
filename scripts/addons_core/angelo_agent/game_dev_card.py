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

KIND = "game_dev"
WIDTH = 440

TITLE = n_("Game Dev Studio")
SUBTITLE = n_("Cage PBR baking, UV/trim prep, LOD chains, collision hulls, preflight & live engine link.")
CHIP_ACTIVE = n_("Target: {name}")
CHIP_NONE = n_("Select a mesh object")
CHIP_GN = n_("GeoNodes: {name}")
TAB_ASSETS = n_("Assets & Bake")
TAB_LINK = n_("Live Engine Link")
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

TABS = (("ASSETS", TAB_ASSETS), ("LIVE_LINK", TAB_LINK))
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


class GameDevCard(kit.BaseCard):
    kind, modal, priority, cancel_action, outside_dismisses = KIND, False, 30, "done", False
    drag_action = "move"
    scene_actions = frozenset({"cage_bake", "uv_prep", "lod_chain", "collision_hulls", "preflight", "inspect_link", "export_link"})

    def __init__(self, source):
        self.source = source
        self.tab = "ASSETS"
        self.engine_profile = "UE5_HUMANOID"
        self.uv_op = "LIGHTMAP_UV2"
        self.hull_mode = "CONVEX_DECOMPOSITION"
        self.link_engine = "ALL"
        self.cage_offset = 0.05
        self.bake_res = 512
        self.lod_levels = 3
        self.lod_ratio = 0.50
        self.max_hulls = 8
        self.bake_impostor = False
        self.stream_glb = True
        self.modifier_field = FieldState()
        self.output_field = FieldState()
        self.token_field = FieldState(secret=True)
        self._fields = {"modifier": self.modifier_field, "output": self.output_field, "token": self.token_field}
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

    def drag(self, x, top):
        SESSION["anchor"] = (x, self.region_h - top)

    def undrag(self):
        SESSION["anchor"] = None

    def _sync_defaults(self, snap):
        if not self._seeded_output and not self.output_field.text and snap.default_output_dir:
            self.output_field.text = snap.default_output_dir
            self._seeded_output = True

    def version(self):
        snap = self.source.snapshot()
        self.screen = snap.keep_clear
        self._sync_defaults(snap)
        return (
            snap.mesh_name, snap.gn_modifier, snap.keep_clear, self.tab,
            self.engine_profile, self.uv_op, self.hull_mode, self.link_engine,
            self.cage_offset, self.bake_res, self.lod_levels, self.lod_ratio, self.max_hulls,
            self.bake_impostor, self.stream_glb,
            self.modifier_field.text, self.modifier_field.editing,
            self.output_field.text, self.output_field.editing,
            self.token_field.text, self.token_field.editing, self.token_field.revealed,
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
        chip = iface_(CHIP_ACTIVE, name=snap.mesh_name) if snap.mesh_name else iface_(CHIP_NONE)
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
            b.notice(ERROR_KIND, self.error)
            b.gap(5)
        elif self.status:
            kind, title, body = self.status
            b.notice(kind, title, body)
            b.gap(5)
        if self.tab == "ASSETS":
            self._build_assets(b, snap)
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

    def _params(self):
        return {
            "engine_profile": self.engine_profile,
            "uv_op": self.uv_op,
            "hull_mode": self.hull_mode,
            "link_engine": self.link_engine,
            "cage_offset": float(self.cage_offset),
            "bake_res": int(self.bake_res),
            "lod_levels": int(self.lod_levels),
            "lod_ratio": float(self.lod_ratio),
            "max_hulls": int(self.max_hulls),
            "bake_impostor": bool(self.bake_impostor),
            "stream_glb": bool(self.stream_glb),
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
        elif action == "toggle_impostor":
            self.bake_impostor = not self.bake_impostor
        elif action == "toggle_glb":
            self.stream_glb = not self.stream_glb
        elif ctrl.step_slider(self, action, value, SLIDER_SPECS):
            pass
        elif action in self.scene_actions:
            self.open_choice = None
            ok, kind, title, body = self.source.apply(action, self._params(), host)
            if ok:
                self.status, self.error = (kind, title, body), ""
            else:
                self.error, self.status = title, None
        self._version += 1
        host.redraw()
