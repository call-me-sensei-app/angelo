# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Anime & Stylized card (``card_host``): non-modal corner card over the 3D view.

Provides one-click access to Angelo's Wave 2.5 anime & stylized toolkit plus v4.0.0 2.5D Layered
Puppets, Hybrid 2.5D-Head-on-3D-Body mounting, and full-360° camera-driven 2D-Look Cheats.
Every action runs an Undoable operator through ``source`` (``anime_ui.Live``); this module imports
no Blender so its layout and state machine stay host-tested in LTR and RTL.
"""

from dataclasses import dataclass

from . import card_fold, card_keep_clear as keep, card_kit as kit, studio_command_palette as pal
from .studios.painterly import card_section as paint_sec
from .studios.painterly_foliage import card_section as pf_sec
from .studios.puppet_25d import card_section as p25_sec
from .ui_kit_field import FieldState
from .ui_text import iface_, is_rtl, join, list_join, language, n_

ALL_TAB_CHOICES = (*p25_sec.TAB_CHOICES, ("PAINTERLY_FOLIAGE", pf_sec.TAB_PAINTERLY))

KIND = "anime_toolkit"
WIDTH = 408
SHOWN_NAMES = 3
SESSION = {"anchor": None}

TITLE = n_("Anime & Stylized")
NO_MESH = n_("Select a mesh in the 3D view")
CEL_SECTION = n_("Cel Shader")
BANDS_LABEL = n_("Bands")
APPLY_CEL = n_("Apply Cel Shader")
OUTLINE_SECTION = n_("Outline & Normals")
OUTLINE_LABEL = n_("Inverted-Hull Outline")
APPLY_OUTLINE = n_("Apply Outline")
NORMALS_LABEL = n_("Ellipsoidal Face Normals")
APPLY_NORMALS = n_("Apply Normals")
EXTRAS_SECTION = n_("Line Art, Hair & Lighting")
ADD_LINEART = n_("GPv3 Line Art")
ADD_HAIR = n_("Stylized Hair Strand")
APPLY_HAIR_HIGHLIGHT = n_("Hair Highlight")
OPEN_HAIR_TOOLKIT = n_("Stylized Hair Toolkit…")
ADD_LIGHTING = n_("3-Point Anime Lighting")
CONFIRM_REMOVE_HINT = n_("Click Confirm? again to remove (Undo supported).")
DONE = n_("Done")

CYCLES_WARN = n_("EEVEE Cel and NPR Light use EEVEE-only shader nodes. Switch to Cycles Toon or change the render engine to EEVEE.")

STYLES = (
    ("NPR_LIGHT", n_("NPR Light")),
    ("EEVEE_CEL", n_("EEVEE Cel")),
    ("CYCLES_TOON", n_("Cycles Toon")),
)
BANDS = ((2, "2"), (3, "3"), (4, "4"))
OUTLINE_PRESETS = (
    ("thin", n_("Thin"), 0.003),
    ("medium", n_("Medium"), 0.008),
    ("bold", n_("Bold"), 0.016),
)
NORMALS_MODES = (
    ("modifier", n_("Modifier")),
    ("bake", n_("Bake Apply")),
)
ENGINE_LABELS = {
    "BLENDER_EEVEE": "EEVEE",
    "BLENDER_EEVEE_NEXT": "EEVEE",
    "CYCLES": "Cycles",
    "BLENDER_WORKBENCH": "Workbench",
}
WARN_KIND, ERROR_KIND, SUCCESS_KIND, INFO_KIND = "warn", "error", "success", "info"   # i18n: ui_kit_status notice kinds


def engine_label(engine_id):
    return ENGINE_LABELS.get(engine_id, engine_id or "EEVEE")


def is_cycles(engine_id):
    return engine_id == "CYCLES"


def outline_thickness(preset):
    return next((value for key, _label, value in OUTLINE_PRESETS if key == preset), 0.008)


def target_summary(names):
    if not names:
        return iface_(NO_MESH)
    shown = list(names[:SHOWN_NAMES]) + (["…"] if len(names) > SHOWN_NAMES else [])
    return list_join(shown)


def place_at(builder, region_w, region_h, anchor):
    """Place the card where dragged: ``anchor`` is ``(left_x, dist_from_top)`` in region pixels."""
    s, width, height, margin = builder.s, builder.width, builder.height(), 8 * builder.s
    x = min(max(anchor[0], margin), max(region_w - width - margin, margin))
    top = min(max(region_h - anchor[1], min(height + margin, region_h - 10 * s)), region_h - margin)
    return builder.place(x, top, False, (region_w, region_h))


@dataclass(frozen=True)
class Snapshot:
    """Live scene state shown by the Anime & Stylized card."""

    names: tuple = ()
    engine: str = "BLENDER_EEVEE"
    keep_clear: tuple = keep.NOTHING   # card_keep_clear.view_screen: rects to keep clear, never a bpy Screen
    character_only: bool = False
    active_name: str = ""
    has_armature: bool = False
    puppet_name: str = ""
    puppet_layers: int = 0
    cheat_name: str = ""
    cheat_style: str = ""
    cheat_strength: float = 1.0
    cheat_flatten: float = 0.12
    has_camera: bool = True
    pf_name: str = ""
    pf_can_bake: bool = False
    pf_cards: int = 0
    pf_bounces_low: bool = False
    pf_cur_bounces: int = 8
    pf_rec_bounces: int = 32
    pf_brush: str = ""
    pf_palette: str = ""
    pf_density: str = ""
    pf_card_mode: str = ""
    pf_wind: str = ""
    pf_normal_blend: str = ""
    pf_shadow_source: str = ""
    pf_seed: int = 7
    painterly_strokes: int = 0
    painterly_style: str = "GOUACHE"
    painterly_paper: bool = False
    painterly_waters: int = 0
    painterly_tod: float = 0.0

    @property
    def has_meshes(self):
        return bool(self.names)

    @property
    def has_hair_meshes(self):
        return bool(self.names) and not self.character_only


class AnimeCard(kit.BaseCard):
    kind, modal, priority, cancel_action, outside_dismisses = KIND, False, 30, "done", False
    drag_action = "move"
    scene_actions = frozenset({
        "apply_cel", "apply_outline", "apply_normals", "add_lineart", "add_hair",
        "apply_hair_highlight", "open_hair_toolkit", "add_lighting",
        "puppet_decompose", "puppet_build", "puppet_attach_body", "puppet_bake_sway",
        "puppet_export_psd", "puppet_remove",
        "cheat_apply", "cheat_tune", "cheat_reset", "cheat_bake_orbit",
        "cheat_export_scripts", "cheat_remove",
        "pf_create_tree", "pf_dress_proxy", "pf_restyle_mesh",
        "pf_tune", "pf_reroll_seed", "pf_bake_game_ready", "pf_fix_bounces", "pf_remove",
        "painterly_apply", "painterly_water", "painterly_relight", "painterly_animate_tod",
        "painterly_toggle_paper", "painterly_export_glb", "painterly_remove",
    })

    def __init__(self, source):
        self.source = source
        self.active_tab = "SHADING"
        self.style = "NPR_LIGHT"
        self.bands = 3
        self.outline = "medium"
        self.normals_mode = "modifier"
        self.puppet_preset = "ANIME_PORTRAIT"
        self.puppet_shading = "CEL_LIT"
        self.puppet_coupling = "HEAD_TURN_DRIVER"
        self.puppet_source_field = FieldState()
        self._fields = {"puppet_source": self.puppet_source_field}
        self.cheat_style = "ANIME_2D"
        self.cheat_strength = "1.0"
        self.cheat_flatten = "0.12"
        pf_sec.init_state(self)
        self.painterly_style = "GOUACHE"
        self.painterly_lighting = "PAINTED"
        self.painterly_flow = "AUTO"
        self.painterly_tod = "0.0"
        # P1-33: Seed Painterly controls from the current scene snapshot so existing setups are never clobbered
        try:
            init_snap = source.snapshot()
            if getattr(init_snap, "painterly_strokes", 0) > 0 or getattr(init_snap, "painterly_paper", False):
                if getattr(init_snap, "painterly_style", None):
                    self.painterly_style = str(init_snap.painterly_style).upper()
                tod_v = float(getattr(init_snap, "painterly_tod", 0.0))
                self.painterly_tod = min(("0.0", "0.35", "0.7", "1.0"), key=lambda k: abs(float(k) - tod_v))
        except Exception:
            pass
        self.confirm_remove = None
        self.open_choice = None
        self.status = None   # (notice kind, title, body): the card kit's status contract
        self.error = ""
        self._version = 0
        self.fold = card_fold.Fold()
        self.region_h = 0
        self.screen = keep.NOTHING

    def editor_fields(self):
        return tuple(self._fields.values())

    def set_picked_source(self, filepath):
        self.puppet_source_field.text = str(filepath or "").strip()
        self.puppet_source_field.editing = False
        self.confirm_remove = None
        self._version += 1

    def select_target_tab(self, target_tab):
        tok = str(target_tab or "").strip().upper()
        if tok in ("PUPPET_25D", "PUPPET", "25D", "LIVE2D"):
            self.active_tab = "PUPPET_25D"
        elif tok in ("VIEW_CHEAT", "CHEAT", "2D_LOOK", "LOOK_2D"):
            self.active_tab = "VIEW_CHEAT"
        elif tok in ("PAINTERLY_FOLIAGE", "TREE", "CANOPY"):
            self.active_tab = "PAINTERLY_FOLIAGE"
        elif tok in ("PAINTERLY", "PAINTERLY_STUDIO", "WATERCOLOR", "GOUACHE", "BRUSHSTROKE", "OIL"):
            self.active_tab = "PAINTERLY"
        elif tok in ("SHADING", "CEL", "HAIR"):
            self.active_tab = "SHADING"
        self.open_choice = None
        self.confirm_remove = None
        self.status = None
        self.error = ""
        self._version += 1

    def _puppet_options(self):
        return {
            "puppet_preset": self.puppet_preset,
            "puppet_shading": self.puppet_shading,
            "puppet_coupling": self.puppet_coupling,
            "puppet_source_path": self.puppet_source_field.text.strip(),
            "cheat_style": self.cheat_style,
            "cheat_strength": float(self.cheat_strength),
            "cheat_flatten": float(self.cheat_flatten),
        }

    def _pf_options(self, state=None):
        return pf_sec.options(self, state)

    def _painterly_options(self):
        return {
            "painterly_style": self.painterly_style,
            "painterly_lighting": self.painterly_lighting,
            "painterly_flow": self.painterly_flow,
            "painterly_tod": float(self.painterly_tod),
        }

    def version(self):
        state = self.source.snapshot()
        self.screen = state.keep_clear
        return (state.names, state.engine, state.character_only, state.keep_clear,
                state.active_name, state.has_armature, state.puppet_name, state.puppet_layers,
                state.cheat_name, state.cheat_style, state.cheat_strength, state.cheat_flatten, state.has_camera,
                pf_sec.version_key(self, state),
                state.painterly_strokes, state.painterly_style, state.painterly_paper,
                state.painterly_waters, state.painterly_tod,
                self.active_tab, self.style, self.bands, self.outline, self.normals_mode,
                self.puppet_preset, self.puppet_shading, self.puppet_coupling,
                self.puppet_source_field.text, self.puppet_source_field.editing,
                self.cheat_style, self.cheat_strength, self.cheat_flatten,
                self.painterly_style, self.painterly_lighting, self.painterly_flow, self.painterly_tod,
                self.confirm_remove,
                self.open_choice, self.status, self.error, self.fold.folded,
                SESSION["anchor"], self._version, language())

    def drag(self, x, top):
        """Dragged by its title bar: remember position relative to top-left for this session."""
        SESSION["anchor"] = (x, self.region_h - top)

    def undrag(self):
        """Return to automatic corner placement when moved to a different viewport area."""
        SESSION["anchor"] = None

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
        parts = [iface_(TITLE), engine_label(state.engine)]
        if state.names:
            parts.append(state.names[0])
        elif state.pf_name:
            parts.append(state.pf_name)
        elif state.puppet_name:
            parts.append(state.puppet_name)
        b.heading(join(parts, card_fold.SEPARATOR), 15, width=b.inner - 2 * 28 * b.s - 16 * b.s)
        b.title_handle(self.drag_action, b.y + 6 * b.s, click="expand")
        b.collapse_button("collapse", True)
        b.close_button("done")
        return b

    def _build(self, view, scale, region_w, ui, state, folded=False):
        b = kit.Builder(view, scale, min(WIDTH * scale, region_w - 40 * scale), ui, padding=20)
        if folded:
            return self._folded(b, state)
        top = b.y
        b.icon("anime_style", b.pad, b.y, 40)
        text_x = b.pad + 52 * b.s
        room = b.width - text_x - b.pad - 2 * 28 * b.s
        b.paragraph(iface_(TITLE), 17, kit.TEXT, x=text_x, width=room, leading=1.3)
        b.header_bottom = max(b.y, top + 40 * b.s)
        b.title_handle(self.drag_action, b.header_bottom, click=None)
        subtitle_target = (
            target_summary(state.names) if state.names
            else (state.pf_name or state.puppet_name or target_summary(state.names))
        )
        subtitle = join([subtitle_target, engine_label(state.engine)], card_fold.SEPARATOR)
        b.paragraph(subtitle, 12.5, kit.MUTED, x=text_x, width=room)
        b.y = max(b.y, top + 40 * b.s) + 10 * b.s
        b.choice("tab_select", [(k, iface_(lbl)) for k, lbl in ALL_TAB_CHOICES], self.active_tab,
                 "choice_open", open=lambda: not self.fold.folded and self.open_choice == "tab_select",
                 close_action="choice_close")
        b.gap(8)
        if self.active_tab == "SHADING" and self.style in ("EEVEE_CEL", "NPR_LIGHT") and is_cycles(state.engine):
            b.notice(WARN_KIND, iface_(CYCLES_WARN))
            b.gap(10)
        if self.error:
            b.notice(ERROR_KIND, self.error)
            b.gap(10)
        elif self.status:
            kind, title, body = self.status   # Named parts: the translation scanner reads each one.
            b.notice(kind, title, body)
            b.gap(10)
        if self.active_tab == "PUPPET_25D":
            p25_sec.build_puppet_25d_tab(self, b, state)
        elif self.active_tab == "VIEW_CHEAT":
            p25_sec.build_view_cheat_tab(self, b, state)
        elif self.active_tab == "PAINTERLY_FOLIAGE":
            pf_sec.build_painterly_foliage_tab(self, b, state)
        elif self.active_tab == "PAINTERLY":
            paint_sec.build_painterly_tab(self, b, state)
        else:
            _section_label(b, CEL_SECTION)
            b.choice("style", [(key, iface_(lbl)) for key, lbl in STYLES], self.style,
                     "choice_open", open=lambda: not self.fold.folded and self.open_choice == "style",
                     close_action="choice_close")
            b.gap(8)
            _label(b, BANDS_LABEL)
            b.segmented("bands", BANDS, self.bands, width=b.inner)
            b.gap(8)
            b.buttons([("apply_cel", None, iface_(APPLY_CEL), "primary", state.has_meshes)], align="left")
            b.gap(12)
            b.rule()
            b.gap(10)
            _section_label(b, OUTLINE_SECTION)
            _label(b, OUTLINE_LABEL)
            b.choice("outline", [(key, iface_(lbl)) for key, lbl, _t in OUTLINE_PRESETS], self.outline,
                     "choice_open", open=lambda: not self.fold.folded and self.open_choice == "outline",
                     close_action="choice_close")
            b.gap(8)
            b.buttons([("apply_outline", None, iface_(APPLY_OUTLINE), "secondary", state.has_meshes)], align="left")
            b.gap(10)
            _label(b, NORMALS_LABEL)
            b.choice("normals_mode", [(key, iface_(lbl)) for key, lbl in NORMALS_MODES], self.normals_mode,
                     "choice_open", open=lambda: not self.fold.folded and self.open_choice == "normals_mode",
                     close_action="choice_close")
            b.gap(8)
            b.buttons([("apply_normals", None, iface_(APPLY_NORMALS), "secondary", state.has_meshes)], align="left")
            b.gap(12)
            b.rule()
            b.gap(10)
            _section_label(b, EXTRAS_SECTION)
            b.buttons([
                ("add_lineart", None, iface_(ADD_LINEART), "secondary", True),
                ("add_hair", None, iface_(ADD_HAIR), "secondary", True),
                ("apply_hair_highlight", None, iface_(APPLY_HAIR_HIGHLIGHT), "secondary", state.has_hair_meshes),
                ("open_hair_toolkit", None, iface_(OPEN_HAIR_TOOLKIT), "secondary", True),
                ("add_lighting", None, iface_(ADD_LIGHTING), "secondary", True),
            ], align="left")
        b.gap(14)
        b.buttons([("done", None, iface_(DONE), "primary", True)])
        b.collapse_button("collapse", False)
        b.close_button("done")
        return b

    def key_event(self, event, host):
        if pal.card_field_key(self._fields, event):
            self._version += 1
            host.redraw()
            return True
        return False

    def _run_scene_action(self, action, options, host):
        self.open_choice = None
        self.error = ""
        ok, message = self.source.apply(action, options, host)
        if ok and action == "open_hair_toolkit":
            self.status = None
            host.close("open_hair_toolkit")
            return True
        if ok:
            self.status, self.error = ((SUCCESS_KIND, message, "") if message else None), ""
        else:
            self.error, self.status = message, None
        return False

    def act(self, action, value, host):
        if pal.card_field_act(self._fields, action, value):
            self.open_choice = None
            self.confirm_remove = None
            self._version += 1
            host.redraw()
            return
        pal.card_field_blur(self._fields)
        if action not in ("puppet_remove", "cheat_remove", "pf_remove", "painterly_remove"):
            self.confirm_remove = None
        if action in ("collapse", "expand"):
            self.open_choice = None
            self.fold.toggle()
            self._version += 1
            host.redraw()
            return
        if action == "choice_open":
            self.open_choice = None if self.open_choice == value else value
            self._version += 1
            host.redraw()
            return
        if action == "choice_close":
            if value is None or self.open_choice == value:
                self.open_choice = None
            self._version += 1
            host.redraw()
            return
        if self.open_choice is not None and action in ("done", "close", "dismiss"):
            self.open_choice = None
            self._version += 1
            host.redraw()
            return
        if action in ("done", "close", "dismiss"):
            host.close("done")
            return
        if action == "tab_select":
            self.select_target_tab(value)
            host.redraw()
            return
        if action == "puppet_browse":
            self.open_choice = None
            browse = getattr(self.source, "browse_source", None)
            if callable(browse):
                ok, message = browse(host)
                if ok:
                    self.status, self.error = ((INFO_KIND, message, "") if message else None), ""
                else:
                    self.error, self.status = message, None
            self._version += 1
            host.redraw()
            return
        if action == "style":
            self.style, self.open_choice = value, None
        elif action == "bands":
            self.bands = int(value)
        elif action == "outline":
            self.outline, self.open_choice = value, None
        elif action == "normals_mode":
            self.normals_mode, self.open_choice = value, None
        elif action == "puppet_preset":
            self.puppet_preset, self.open_choice = value, None
        elif action == "puppet_shading":
            self.puppet_shading, self.open_choice = value, None
        elif action == "puppet_coupling":
            self.puppet_coupling, self.open_choice = value, None
        elif action in ("cheat_style", "cheat_strength", "cheat_flatten"):
            if action == "cheat_style":
                self.cheat_style, self.open_choice = value, None
            elif action == "cheat_strength":
                self.cheat_strength = str(value)
            else:
                self.cheat_flatten = str(value)
            # Live real-time tuning when a 2D-Look rig is already active on the selected head!
            state = self.source.snapshot()
            if state.cheat_name:
                self._run_scene_action("cheat_tune", self._puppet_options(), host)
        elif pf_sec.handle_action(self, action, value, host):
            pass
        elif action == "painterly_style":
            self.painterly_style, self.open_choice = value, None
        elif action == "painterly_lighting":
            self.painterly_lighting, self.open_choice = value, None
        elif action == "painterly_flow":
            self.painterly_flow, self.open_choice = value, None
        elif action == "painterly_tod":
            self.painterly_tod = str(value)
            state = self.source.snapshot()
            if state.painterly_strokes > 0 or state.painterly_paper or state.painterly_waters > 0:
                self._run_scene_action("painterly_relight", self._painterly_options(), host)
        elif action == "painterly_remove":
            if self.confirm_remove != "painterly":
                self.confirm_remove = "painterly"
                self.status = (INFO_KIND, iface_(CONFIRM_REMOVE_HINT), "")
                self.error = ""
            else:
                self.confirm_remove = None
                self._run_scene_action("painterly_remove", self._painterly_options(), host)
        elif action in ("puppet_remove", "cheat_remove", "pf_remove"):
            if self.confirm_remove != action:
                self.confirm_remove = action
                self.status = (INFO_KIND, iface_(CONFIRM_REMOVE_HINT), "")
                self.error = ""
            else:
                self.confirm_remove = None
                opts = self._pf_options(self.source.snapshot()) if action == "pf_remove" else self._puppet_options()
                self._run_scene_action(action, opts, host)
        elif action == "cheat_reset":
            self.cheat_style, self.cheat_strength, self.cheat_flatten = "ANIME_2D", "1.0", "0.12"
            self._run_scene_action("cheat_tune", self._puppet_options(), host)
        elif action in self.scene_actions:
            if action.startswith("pf_"):
                options = self._pf_options(self.source.snapshot())
            elif action.startswith("painterly_"):
                options = self._painterly_options()
            elif action.startswith(("puppet_", "cheat_")):
                options = self._puppet_options()
            else:
                options = {
                    "style": self.style, "bands": self.bands,
                    "thickness": outline_thickness(self.outline),
                    "apply_bake": self.normals_mode == "bake",
                }
            if self._run_scene_action(action, options, host):
                return
        self._version += 1
        host.redraw()


def _section_label(b, label):
    b.paragraph(iface_(label), 13.5, kit.TEXT, x=b.pad)
    b.gap(6)


def _label(b, label):
    b.paragraph(iface_(label), 12.5, kit.MUTED, x=b.pad + 2 * b.s)
    b.gap(4)
