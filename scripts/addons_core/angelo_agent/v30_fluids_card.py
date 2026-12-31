# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Sparse Smoke/Steam, Sparse-Tiled APIC & PBF Liquids, Field Particles & Math corner card (NO_NUMPY_OK)."""

from dataclasses import dataclass
import math

from . import (
    card_fold,
    card_keep_clear as keep,
    card_kit as kit,
    studio_card_controls as ctrl,
    studio_command_palette as pal,
)
from .studios.apic_fluid.presets import estimate_apic_vram_mb, resolve_liquid_preset
from .ui_kit_field import FieldState
from .ui_text import iface_, is_rtl, join, language, n_

KIND = "v30_fluids"
WIDTH = 438

TITLE = n_("Fluids, Particles & Expressions")
SUBTITLE = n_("Sparse-Tiled GPU APIC liquids, 3-part surface bubbles, BFECC steam/smoke, particles & math.")
CHIP_NONE = n_("Scene ready")
CHIP_SEL = n_("Target: {name}")
PRESET_LABEL = n_("Smoke, Fire & Steam Preset")
LIQUID_PRESET_LABEL = n_("Liquid Preset, Vessel & Solver")
MATH_LABEL = n_("Math Expression Formula")
MATH_PH = n_("sin(x * 3.0) * 0.25")
OUT_LABEL = n_("Simulation Cache / VDB / USD Folder")
OUT_PH = n_("Project Exports/SimCache folder")
SMOKE_BTN = n_("Simulate Smoke / Steam")
LIQUID_BTN = n_("Simulate Liquid")
WHITEWATER_BTN = n_("Surface Bubbles / Whitewater")
PARTICLE_BTN = n_("Field Particles")
MATH_BTN = n_("Math Expression")
CACHE_INSPECT_BTN = n_("Refresh Cache")
CACHE_BAKE_BTN = n_("Bake Local Cache")
CACHE_CLEAR_BTN = n_("Clear Cache")
CACHE_CLEAR_CONFIRM_BTN = n_("Confirm Clear")
DONE = n_("Done")

TAB_CHOICES = (("SIM", n_("Simulation")), ("CACHE", n_("Sim Cache")), ("SNOW", n_("Winter Snow")))
SIM_MODE_CHOICES = (
    ("LIQUID", n_("Liquid")),
    ("SMOKE", n_("Smoke & Fire")),
    ("PARTICLES", n_("Particles")),
    ("MATH", n_("Math")),
)

FLUID_CHOICES = (
    ("FIRE_EXPLOSION", n_("Fire & Explosion")),
    ("SMOKE", n_("Dense Smoke")),
    ("STEAM_PLUME", n_("Steam Plume (BFECC)")),
)
LIQUID_SOLVER_CHOICES = (
    ("AUTO", n_("Auto (APIC / PBF)")),
    ("APIC_SPARSE", n_("Sparse APIC (Up to 5M)")),
    ("PBF", n_("PBF Fast")),
)
LIQUID_PRESET_CHOICES = (
    ("ESPRESSO_POUR", n_("Espresso Pour & Crema")),
    ("WATER_SPLASH", n_("Clear Water Splash")),
    ("HONEY_DRIP", n_("Viscous Honey Drip")),
    ("MILK_POUR", n_("Creamy Milk Pour")),
    ("CHAMPAGNE_FIZZ", n_("Champagne & Foam Fizz")),
    ("CUSTOM", n_("Custom Liquid")),
)
CONTAINER_CHOICES = (
    ("NONE", n_("No Vessel")),
    ("ESPRESSO_CUP", n_("Espresso Cup")),
    ("TUMBLER_GLASS", n_("Tumbler Glass")),
    ("BOWL", n_("Bowl")),
)
MATH_PRESETS = (
    ("sin(x * 3.0) * 0.25", n_("Wave")),  # i18n: math expression formula
    ("sin(sqrt(x * x + y * y) * 4.0) * 0.2", n_("Ripple")),  # i18n: math expression formula
    ("cos(x * 2.0) * sin(y * 2.0) * 0.3", n_("Grid")),  # i18n: math expression formula
)
# Calibrated tiers: (key, label, grid_res, particles, frames)
QUALITY_PRESETS = (
    ("DRAFT", n_("Draft"), 24, 24000, 24),
    ("PREVIEW", n_("Preview"), 48, 120000, 48),
    ("FINAL", n_("Final"), 96, 480000, 96),
    ("HERO", n_("Hero"), 128, 2400000, 180),
)
SLIDER_SPECS = {
    "grid_res": ("grid_res", 12, 192, 4),
    "particles": ("particles", 64, 5000000, 1024),
    "particle_log": ("particle_log", 0, 100, 5),
    "sim_frames": ("sim_frames", 4, 600, 4),
    "buoyancy": ("buoyancy", 0.5, 10.0, 0.5),
    "viscosity": ("viscosity", 0.0, 0.5, 0.02),
}


def _particles_to_log(count):
    c = max(256.0, min(5000000.0, float(count)))
    return int(round(100.0 * math.log(c / 256.0) / math.log(5000000.0 / 256.0)))


def _log_to_particles(level):
    u = max(0.0, min(100.0, float(level))) / 100.0
    raw = 256.0 * ((5000000.0 / 256.0) ** u)
    if raw < 2000.0:
        return int(round(raw / 64.0) * 64)
    if raw < 20000.0:
        return int(round(raw / 1000.0) * 1000)
    if raw < 200000.0:
        return int(round(raw / 4000.0) * 4000)
    if raw < 1000000.0:
        return int(round(raw / 20000.0) * 20000)
    return min(5000000, int(round(raw / 100000.0) * 100000))


def format_particles(count):
    c = int(max(0, count))
    if c >= 1000000:
        return f"{c / 1000000.0:.1f}M"
    if c >= 1000:
        return f"{c // 1000}K" if c % 1000 == 0 else f"{c / 1000.0:.1f}K"
    return str(c)


def estimate_memory_mb(grid_res, particles, *, sim_mode="LIQUID", liquid_preset="CUSTOM"):
    """Deterministic working-set estimate (MB) for active Fluid sub-mode."""
    if sim_mode == "LIQUID":
        pspec = resolve_liquid_preset(liquid_preset)
        bounds = pspec.get("default_domain_bounds") or [-0.6, -0.6, 0.0, 0.6, 0.6, 1.2]
        dx = float(pspec.get("default_cell_size_m") or 0.015)
        return max(1.0, float(estimate_apic_vram_mb(bounds, dx, int(particles)).get("est_mb", 4.0)))
    smoke_bytes = (int(grid_res) ** 3) * 8 * 4  # u,v,w,div,p,dens,temp,fuel float32
    part_bytes = int(min(particles, 131072)) * 64
    return max(1.0, round((smoke_bytes + part_bytes) / (1024.0 * 1024.0), 1))


CHIP_DONE, CHIP_WARN, WARN_KIND, ERROR_KIND = "done", "needs_you", "warn", "error"  # i18n: status kinds
SESSION = {"collapsed": None, "anchor": None}


def place_at(builder, region_w, region_h, anchor):
    s, width, height, margin = builder.s, builder.width, builder.height(), 8 * builder.s
    x = min(max(anchor[0], margin), max(region_w - width - margin, margin))
    top = min(max(region_h - anchor[1], min(height + margin, region_h - 10 * s)), region_h - margin)
    return builder.place(x, top, False, (region_w, region_h))


@dataclass(frozen=True)
class Snapshot:
    mesh_name: str = ""
    keep_clear: tuple = keep.NOTHING
    default_output_dir: str = ""
    cache_summary: str = ""
    cache_stale_count: int = 0
    backend_label: str = ""
    active_liquid_name: str = ""
    cache_dir_scanned: str = ""


class V30FluidsCard(kit.BaseCard):
    kind, modal, priority, cancel_action, outside_dismisses = KIND, False, 30, "done", False
    drag_action = "move"
    scene_actions = frozenset({
        "smoke_sim", "liquid_sim", "whitewater_sim", "particles", "math_expr",
        "cache_inspect", "cache_queue_bake", "cache_clear",
    })

    def __init__(self, source):
        self.source = source
        self.active_tab = "SIM"
        self.sim_mode = "LIQUID"
        self.preset = "FIRE_EXPLOSION"
        self.liquid_solver = "AUTO"
        self.liquid_preset = "ESPRESSO_POUR"
        self.container_profile = "ESPRESSO_CUP"
        self.quality_tier = "DRAFT"
        self.pour_stream = True
        self.surface_bubbles = True
        self.chain_steam = True
        self.use_extra_collider = False
        self.couple_liquid = True
        self.grid_res = 24
        self.particles = 24000
        self.particle_log = _particles_to_log(self.particles)
        self.sim_frames = 24
        self.buoyancy = 3.2
        self.viscosity = 0.04
        self.export_vdb = True
        self.vdb_sequence = False
        self.confirm_clear = False
        self._confirm_clear_target = None
        self.expr_field = FieldState(text="sin(x * 3.0) * 0.25")
        self.output_field = FieldState()
        self._fields = {"expr": self.expr_field, "output": self.output_field}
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

    def reveal_control(self, action, value=None):
        """Unfold card and select the tab + sub-mode owning ``action`` for Coach spotlighting."""
        if self.fold.folded:
            self.fold.folded = False
            SESSION["collapsed"] = False
        act = str(action or "")
        if act.startswith("snow_"):
            self.active_tab = "SNOW"
        elif act.startswith("cache_"):
            self.active_tab = "CACHE"
        else:
            self.active_tab = "SIM"
            if act in {"smoke_sim", "preset", "toggle_vdb", "toggle_couple_liquid"}:
                self.sim_mode = "SMOKE"
            elif act in {"particles"}:
                self.sim_mode = "PARTICLES"
            elif act in {"math_expr", "math_preset"}:
                self.sim_mode = "MATH"
            elif act in {
                "liquid_sim", "whitewater_sim", "liquid_preset", "liquid_solver",
                "container_profile", "toggle_pour", "toggle_bubbles", "toggle_chain_steam",
                "toggle_extra_collider", "quality_preset",
            }:
                self.sim_mode = "LIQUID"
        self.open_choice = None
        self._version += 1
        return True

    def _sync_defaults(self, snap):
        if not self._seeded_output and not self.output_field.text and snap.default_output_dir:
            self.output_field.text = snap.default_output_dir
            self._seeded_output = True
        # Reset pending clear confirmation if output directory or active selection changed.
        if self.confirm_clear and self._confirm_clear_target is not None:
            cur_target = (self.output_field.text.strip(), snap.mesh_name)
            if cur_target != self._confirm_clear_target:
                self.confirm_clear = False
                self._confirm_clear_target = None

    def _apply_liquid_preset_defaults(self, preset_key):
        key = str(preset_key or "CUSTOM").upper()
        pspec = resolve_liquid_preset(key)
        self.liquid_preset = key
        self.pour_stream = str(pspec.get("default_emitter_mode", "BLOCK")).upper() == "POUR_STREAM"
        self.container_profile = str(pspec.get("default_container_profile", "NONE")).upper()
        self.surface_bubbles = bool(pspec.get("default_bubbles", False))
        self.chain_steam = bool(pspec.get("default_steam", False))
        if key == "HONEY_DRIP":
            self.viscosity = 0.35
        elif key == "WATER_SPLASH":
            self.viscosity = 0.01
        else:
            self.viscosity = 0.04

    def version(self):
        snap = self.source.snapshot()
        self.screen = snap.keep_clear
        self._sync_defaults(snap)
        return (
            snap.mesh_name, snap.keep_clear, snap.cache_summary, snap.cache_stale_count,
            snap.backend_label, snap.active_liquid_name, snap.cache_dir_scanned,
            self.active_tab, self.sim_mode, self.preset, self.liquid_solver, self.liquid_preset,
            self.container_profile, self.quality_tier, self.pour_stream, self.surface_bubbles,
            self.chain_steam, self.use_extra_collider, self.couple_liquid,
            self.grid_res, self.particles, self.particle_log,
            self.sim_frames, self.buoyancy, self.viscosity, self.export_vdb, self.vdb_sequence, self.confirm_clear,
            self.expr_field.text, self.expr_field.editing,
            self.output_field.text, self.output_field.editing,
            self.open_choice, self.status, self.error, self.fold.folded, SESSION["anchor"], self._version, language(),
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
        b.heading(join([iface_(TITLE), snap.mesh_name or iface_(CHIP_NONE)], card_fold.SEPARATOR),
                  15, width=b.inner - 2 * 28 * b.s - 16 * b.s)
        b.title_handle(self.drag_action, b.y + 6 * b.s, click="expand")
        b.collapse_button("collapse", True)
        b.close_button("done")
        return b

    def _build(self, view, scale, region_w, ui, snap, folded=False):
        b = kit.Builder(view, scale, min(WIDTH * scale, region_w - 40 * scale), ui, padding=16)
        if folded:
            return self._folded(b, snap)
        top = b.y
        b.icon("v30_fluids", b.pad, b.y, 34)
        text_x = b.pad + 44 * b.s
        b.paragraph(iface_(TITLE), 16.5, kit.TEXT, x=text_x, width=b.width - text_x - b.pad - 56 * b.s, leading=1.25)
        b.header_bottom = max(b.y, top + 34 * b.s)
        b.title_handle(self.drag_action, b.header_bottom, click=None)
        b.y = b.header_bottom + 4 * b.s
        has_mesh = bool(snap.mesh_name)
        est_mb = estimate_memory_mb(
            self.grid_res, self.particles, sim_mode=self.sim_mode, liquid_preset=self.liquid_preset,
        )
        chips = [
            (CHIP_DONE, iface_(CHIP_SEL, name=snap.mesh_name) if has_mesh else iface_(CHIP_NONE)),
            (CHIP_WARN if est_mb >= 256.0 else CHIP_DONE, iface_("Est. ~{mb} MB", mb=est_mb)),
        ]
        if snap.backend_label:
            chips.append((CHIP_DONE, snap.backend_label))
        b.chips(chips)
        b.gap(4)
        b.buttons([
            ("tab_select", k, iface_(l), "primary" if self.active_tab == k else "secondary", True)
            for k, l in TAB_CHOICES
        ], align="left", height=24)
        b.gap(4)
        b.paragraph(iface_(SUBTITLE), 11.5, kit.MUTED, leading=1.2)
        b.gap(5)
        if self.error:
            b.notice(ERROR_KIND, self.error)
            b.gap(5)
        elif self.status:
            kind, title, body = self.status
            b.notice(kind, title, body)
            b.gap(5)
        if self.active_tab == "SNOW":
            from .studios.snow_env.card_section import build_snow_tab
            return build_snow_tab(self, b, kit, has_mesh)
        if self.active_tab == "CACHE":
            b.paragraph(snap.cache_summary or iface_("No cached simulations found yet."), 11.5, kit.TEXT, leading=1.25)
            b.gap(3)
            b.text_field("field", "output", self.output_field, placeholder=iface_(OUT_PH), label=iface_(OUT_LABEL))
            b.gap(2)
            b.toggle("toggle_server", None, iface_("Offload Bake Queue to angelo-server"), getattr(self, "send_to_server", False))
            b.gap(5)
            b.buttons([
                ("cache_inspect", None, iface_(CACHE_INSPECT_BTN), "primary", True),
                ("cache_queue_bake", None, iface_(CACHE_BAKE_BTN), "secondary", True),
                ("cache_clear", None, iface_(CACHE_CLEAR_CONFIRM_BTN if self.confirm_clear else CACHE_CLEAR_BTN),
                 "primary" if self.confirm_clear else "secondary", True),
                ("done", None, iface_(DONE), "secondary", True),
            ], align="left", height=28)
            b.collapse_button("collapse", False)
            b.close_button("done")
            return b

        # 4-way sub-mode bar inside Simulation tab for clean progressive disclosure.
        b.buttons([
            ("sim_mode_select", k, iface_(l), "primary" if self.sim_mode == k else "secondary", True)
            for k, l in SIM_MODE_CHOICES
        ], align="left", height=22)
        b.gap(4)

        if self.sim_mode == "LIQUID":
            b.paragraph(iface_(LIQUID_PRESET_LABEL), 11.5, kit.MUTED, leading=1.2)
            b.gap(2)
            b.choice("liquid_preset", [(k, iface_(l)) for k, l in LIQUID_PRESET_CHOICES], self.liquid_preset, "choice_open",
                     open=lambda: not self.fold.folded and self.open_choice == "liquid_preset", close_action="choice_close")
            b.gap(2)
            b.choice("container_profile", [(k, iface_(l)) for k, l in CONTAINER_CHOICES], self.container_profile, "choice_open",
                     open=lambda: not self.fold.folded and self.open_choice == "container_profile", close_action="choice_close")
            b.gap(2)
            b.choice("liquid_solver", [(k, iface_(l)) for k, l in LIQUID_SOLVER_CHOICES], self.liquid_solver, "choice_open",
                     open=lambda: not self.fold.folded and self.open_choice == "liquid_solver", close_action="choice_close")
            b.gap(3)
            b.buttons([
                ("quality_preset", key, iface_(lbl),
                 "primary" if self.quality_tier == key else "secondary", True)
                for key, lbl, _gres, _pcnt, _frms in QUALITY_PRESETS
            ], align="left", height=24)
            b.gap(3)
            b.slider("slider", "particle_log", iface_("Particles ({cnt})", cnt=format_particles(self.particles)),
                     self.particle_log, 0, 100, unit="%")
            b.gap(2)
            b.slider("slider", "sim_frames", iface_("Simulation Frames"), self.sim_frames, 4, 600, unit=" f")
            b.gap(2)
            b.slider("slider", "viscosity", iface_("Liquid Viscosity"), self.viscosity, 0.0, 0.5, unit="")
            b.gap(3)
            b.toggle("toggle_pour", None, iface_("Pour Stream Inflow"), self.pour_stream)
            b.gap(2)
            b.toggle("toggle_extra_collider", None, iface_("Use Selected Mesh as Extra Collider"), self.use_extra_collider)
            b.gap(2)
            b.toggle("toggle_vdb_seq", None, iface_("Animated USD Sequence Cache (.usdc)"), self.vdb_sequence)
            b.gap(2)
            b.toggle("toggle_bubbles", None, iface_("Include 3-Part Surface Bubbles"), self.surface_bubbles)
            b.gap(2)
            b.toggle("toggle_chain_steam", None, iface_("Include Rising Steam (BFECC)"), self.chain_steam)
            b.gap(2)
            b.text_field("field", "output", self.output_field, placeholder=iface_(OUT_PH), label=iface_(OUT_LABEL))
            b.gap(2)
            b.toggle("toggle_server", None, iface_("Send Fluid Sim to angelo-server"), getattr(self, "send_to_server", False))
            b.gap(5)
            b.buttons([
                ("liquid_sim", None, iface_(LIQUID_BTN), "primary", True),
                ("whitewater_sim", None, iface_(WHITEWATER_BTN), "secondary", True),
                ("done", None, iface_(DONE), "secondary", True),
            ], align="left", height=28)
        elif self.sim_mode == "SMOKE":
            b.paragraph(iface_(PRESET_LABEL), 11.5, kit.MUTED, leading=1.2)
            b.gap(2)
            b.choice("preset", [(k, iface_(l)) for k, l in FLUID_CHOICES], self.preset, "choice_open",
                     open=lambda: not self.fold.folded and self.open_choice == "preset", close_action="choice_close")
            b.gap(3)
            b.buttons([
                ("quality_preset", key, iface_(lbl),
                 "primary" if self.quality_tier == key else "secondary", True)
                for key, lbl, _gres, _pcnt, _frms in QUALITY_PRESETS
            ], align="left", height=24)
            b.gap(3)
            b.slider("slider", "grid_res", iface_("Grid Resolution"), self.grid_res, 12, 192, unit="")
            b.gap(2)
            b.slider("slider", "sim_frames", iface_("Simulation Frames"), self.sim_frames, 4, 600, unit=" f")
            b.gap(2)
            b.slider("slider", "buoyancy", iface_("Smoke Buoyancy"), self.buoyancy, 0.5, 10.0, unit="")
            b.gap(3)
            b.toggle("toggle_couple_liquid", None,
                     iface_("Couple to Active Liquid ({name})", name=snap.active_liquid_name or "Auto"),
                     self.couple_liquid)
            b.gap(2)
            b.toggle("toggle_vdb", None, iface_("Sparse OpenVDB Export"), self.export_vdb)
            b.gap(2)
            b.toggle("toggle_vdb_seq", None, iface_("Animated OpenVDB Sequence (.vdb)"), self.vdb_sequence)
            b.gap(2)
            b.text_field("field", "output", self.output_field, placeholder=iface_(OUT_PH), label=iface_(OUT_LABEL))
            b.gap(2)
            b.toggle("toggle_server", None, iface_("Send Fluid Sim to angelo-server"), getattr(self, "send_to_server", False))
            b.gap(5)
            b.buttons([
                ("smoke_sim", None, iface_(SMOKE_BTN), "primary", True),
                ("done", None, iface_(DONE), "secondary", True),
            ], align="left", height=28)
        elif self.sim_mode == "PARTICLES":
            b.slider("slider", "particle_log", iface_("Particles ({cnt})", cnt=format_particles(self.particles)),
                     self.particle_log, 0, 100, unit="%")
            b.gap(2)
            b.slider("slider", "sim_frames", iface_("Simulation Frames"), self.sim_frames, 4, 600, unit=" f")
            b.gap(5)
            b.buttons([
                ("particles", None, iface_(PARTICLE_BTN), "primary", True),
                ("done", None, iface_(DONE), "secondary", True),
            ], align="left", height=28)
        else:  # MATH
            b.text_field("field", "expr", self.expr_field, placeholder=iface_(MATH_PH), label=iface_(MATH_LABEL))
            b.gap(2)
            b.buttons([
                ("math_preset", formula, iface_(lbl), "primary" if self.expr_field.text.strip() == formula else "secondary", True)
                for formula, lbl in MATH_PRESETS
            ], align="left", height=24)
            b.gap(5)
            b.buttons([
                ("math_expr", None, iface_(MATH_BTN), "primary", has_mesh),
                ("done", None, iface_(DONE), "secondary", True),
            ], align="left", height=28)

        b.collapse_button("collapse", False)
        b.close_button("done")
        return b

    def key_event(self, event, host):
        if pal.card_field_key(self._fields, event):
            self.confirm_clear = False
            self._confirm_clear_target = None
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
        elif action == "sim_mode_select":
            self.sim_mode = value if value in ("LIQUID", "SMOKE", "PARTICLES", "MATH") else "LIQUID"
            self.open_choice = None
        elif action == "preset":
            self.preset, self.open_choice = value, None
            if value == "STEAM_PLUME":
                self.vdb_sequence = True
                self.couple_liquid = True
        elif action == "liquid_solver":
            self.liquid_solver, self.open_choice = value, None
        elif action == "container_profile":
            self.container_profile, self.open_choice = value, None
        elif action == "liquid_preset":
            self._apply_liquid_preset_defaults(value)
            self.open_choice = None
        elif action == "toggle_pour":
            self.pour_stream = not self.pour_stream
        elif action == "toggle_bubbles":
            self.surface_bubbles = not self.surface_bubbles
        elif action == "toggle_chain_steam":
            self.chain_steam = not self.chain_steam
        elif action == "toggle_extra_collider":
            self.use_extra_collider = not self.use_extra_collider
        elif action == "toggle_couple_liquid":
            self.couple_liquid = not self.couple_liquid
        elif action == "quality_preset":
            for key, _lbl, gres, pcnt, frms in QUALITY_PRESETS:
                if key == value:
                    self.quality_tier = key
                    self.grid_res, self.particles, self.sim_frames = gres, pcnt, frms
                    self.particle_log = _particles_to_log(pcnt)
                    break
        elif action == "math_preset":
            self.expr_field.text = str(value or "")
        elif action == "tab_select":
            self.active_tab = value if value in ("SIM", "CACHE", "SNOW") else "SIM"
            self.confirm_clear = False
            self._confirm_clear_target = None
        elif action.startswith("snow_"):
            from .studios.snow_env.card_section import handle_snow_action
            handle_snow_action(self, action, value)
        elif action == "toggle_vdb":
            self.export_vdb = not self.export_vdb
        elif action == "toggle_vdb_seq":
            self.vdb_sequence = not self.vdb_sequence
        elif action == "toggle_server":
            self.send_to_server = not getattr(self, "send_to_server", False)
        elif ctrl.step_slider(self, action, value, SLIDER_SPECS):
            skey = value[0] if isinstance(value, tuple) and value else value
            if skey == "particle_log":
                self.particles = _log_to_particles(self.particle_log)
                self.quality_tier = "CUSTOM"
            elif skey in {"particles", "grid_res", "sim_frames"}:
                if skey == "particles":
                    self.particle_log = _particles_to_log(self.particles)
                self.quality_tier = "CUSTOM"
        elif action in self.scene_actions:
            self.open_choice = None
            snap = self.source.snapshot()
            if action == "cache_clear" and not self.confirm_clear:
                self.confirm_clear = True
                self._confirm_clear_target = (self.output_field.text.strip(), snap.mesh_name)
                target_lbl = snap.mesh_name or (self.output_field.text.strip() or "SimCache")
                self.status = (WARN_KIND, iface_("Click Confirm Clear to delete managed caches ({target}).", target=target_lbl), "")
                self.error = ""
                self._version += 1
                host.redraw()
                return
            self.confirm_clear = False
            self._confirm_clear_target = None
            params = {
                "grid_res": int(self.grid_res),
                "particles": int(self.particles),
                "sim_frames": int(self.sim_frames),
                "buoyancy": float(self.buoyancy),
                "viscosity": float(self.viscosity),
                "liquid_solver": str(self.liquid_solver),
                "liquid_preset": str(self.liquid_preset),
                "container_profile": str(self.container_profile),
                "quality_tier": str(self.quality_tier),
                "pour_stream": bool(self.pour_stream),
                "surface_bubbles": bool(self.surface_bubbles),
                "chain_steam": bool(self.chain_steam),
                "use_extra_collider": bool(self.use_extra_collider),
                "couple_liquid": bool(self.couple_liquid),
                "expression": self.expr_field.text.strip() or "sin(x * 3.0) * 0.25",
                "output_dir": self.output_field.text.strip(),
                "export_vdb": self.export_vdb,
                "vdb_sequence": self.vdb_sequence,
                "offload_server": bool(getattr(self, "send_to_server", False)),
            }
            if getattr(self, "send_to_server", False) and action in {"smoke_sim", "liquid_sim"}:
                import bpy, json  # noqa: E401
                from . import grant_guard
                jkind = "FLUID_SMOKE" if action == "smoke_sim" else "FLUID_LIQUID"
                if action == "smoke_sim":
                    payload = {
                        "sim_mode": self.preset,
                        "advection_mode": "BFECC",
                        "grid_res": params["grid_res"],
                        "frames": params["sim_frames"],
                        "buoyancy": params["buoyancy"],
                        "material_blackbody": self.preset == "FIRE_EXPLOSION",
                        "export_vdb": params["export_vdb"],
                        "vdb_sequence": params["vdb_sequence"],
                        "couple_liquid": params["couple_liquid"],
                    }
                else:
                    payload = {
                        "solver_mode": params["liquid_solver"],
                        "preset": params["liquid_preset"],
                        "quality_tier": params["quality_tier"],
                        "emitter_mode": "POUR_STREAM" if params["pour_stream"] else "BLOCK",
                        "container_profile": params["container_profile"],
                        "spawn_container": params["container_profile"] != "NONE",
                        "particle_count": params["particles"],
                        "frames": params["sim_frames"],
                        "viscosity": params["viscosity"],
                        "cache_sequence": params["vdb_sequence"],
                        "surface_bubbles": params["surface_bubbles"],
                        "chain_steam": params["chain_steam"],
                        "use_extra_collider": params["use_extra_collider"],
                    }
                grant_guard.clicked(bpy.ops.angelo).server_offload_run(
                    "EXEC_DEFAULT",
                    job_kind=jkind, output_dir=params["output_dir"],
                    params_json=json.dumps(payload),
                )
                self.status, self.error = ((CHIP_DONE, iface_("Sent fluid sim to angelo-server."), ""), "")
            else:
                ok, kind, title, body = self.source.apply(action, self.preset, host, params=params)
                if ok:
                    self.status, self.error = ((kind, title, body), "")
                else:
                    self.error, self.status = title, None
        self._version += 1
        host.redraw()
