# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Sparse Smoke/Fire, PBF Liquid, Field Particles & Math/Attr Visualizer corner card (NO_NUMPY_OK)."""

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

KIND = "v30_fluids"
WIDTH = 432

TITLE = n_("Fluids, Particles & Expressions")
SUBTITLE = n_("Sparse 3D smoke & fire, PBF liquid meshing, field particles & inline math nodes.")
CHIP_NONE = n_("Scene ready")
CHIP_SEL = n_("Target: {name}")
PRESET_LABEL = n_("Smoke & Fire Preset")
MATH_LABEL = n_("Math Expression Formula")
MATH_PH = n_("sin(x * 3.0) * 0.25")
OUT_LABEL = n_("Simulation Cache / VDB Folder")
OUT_PH = n_("Project Exports/SimCache folder")
SMOKE_BTN = n_("Smoke / Fire Sim")
LIQUID_BTN = n_("Liquid Sim")
WHITEWATER_BTN = n_("Liquid Whitewater")
PARTICLE_BTN = n_("Field Particles")
MATH_BTN = n_("Math Expression")
CACHE_INSPECT_BTN = n_("Refresh Cache")
CACHE_BAKE_BTN = n_("Bake Local Cache")
CACHE_CLEAR_BTN = n_("Clear Cache")
CACHE_CLEAR_CONFIRM_BTN = n_("Confirm Clear")
DONE = n_("Done")
TAB_CHOICES = (("SIM", n_("Simulation")), ("CACHE", n_("Sim Cache")))

FLUID_CHOICES = (
    ("FIRE_EXPLOSION", n_("Fire & Explosion")),
    ("SMOKE", n_("Dense Smoke")),
    ("STEAM_PLUME", n_("Steam Plume")),
)
MATH_PRESETS = (
    ("sin(x * 3.0) * 0.25", n_("Wave")),  # i18n: math expression formula
    ("sin(sqrt(x * x + y * y) * 4.0) * 0.2", n_("Ripple")),  # i18n: math expression formula
    ("cos(x * 2.0) * sin(y * 2.0) * 0.3", n_("Grid")),  # i18n: math expression formula
)
QUALITY_PRESETS = (
    ("PREVIEW", n_("Preview"), 24, 256, 16),
    ("GOOD", n_("Good"), 64, 4096, 60),
    ("FINAL", n_("Final"), 128, 32768, 120),
)
SLIDER_SPECS = {
    "grid_res": ("grid_res", 12, 128, 4),
    "particles": ("particles", 64, 131072, 64),
    "sim_frames": ("sim_frames", 4, 240, 4),
    "buoyancy": ("buoyancy", 0.5, 10.0, 0.5),
    "viscosity": ("viscosity", 0.0, 0.5, 0.02),
}


def estimate_memory_mb(grid_res, particles):
    """Deterministic working-set estimate (MB) for smoke grids + PBF particles."""
    smoke_bytes = (int(grid_res) ** 3) * 8 * 4  # u,v,w,div,p,dens,temp,fuel float32
    part_bytes = int(particles) * 64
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


class V30FluidsCard(kit.BaseCard):
    kind, modal, priority, cancel_action, outside_dismisses = KIND, False, 30, "done", False
    drag_action = "move"
    scene_actions = frozenset({"smoke_sim", "liquid_sim", "whitewater_sim", "particles", "math_expr", "cache_inspect", "cache_queue_bake", "cache_clear"})

    def __init__(self, source):
        self.source = source
        self.active_tab = "SIM"
        self.preset = "FIRE_EXPLOSION"
        self.grid_res = 24
        self.particles = 256
        self.sim_frames = 10
        self.buoyancy = 3.2
        self.viscosity = 0.04
        self.export_vdb = True
        self.vdb_sequence = False
        self.confirm_clear = False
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

    def _sync_defaults(self, snap):
        if not self._seeded_output and not self.output_field.text and snap.default_output_dir:
            self.output_field.text = snap.default_output_dir
            self._seeded_output = True

    def version(self):
        snap = self.source.snapshot()
        self.screen = snap.keep_clear
        self._sync_defaults(snap)
        return (
            snap.mesh_name, snap.keep_clear, snap.cache_summary, snap.cache_stale_count,
            self.active_tab, self.preset, self.grid_res, self.particles,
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
        est_mb = estimate_memory_mb(self.grid_res, self.particles)
        b.chips([
            (CHIP_DONE, iface_(CHIP_SEL, name=snap.mesh_name) if has_mesh else iface_(CHIP_NONE)),
            (CHIP_WARN if est_mb >= 64.0 else CHIP_DONE, iface_("Est. ~{mb} MB", mb=est_mb)),
        ])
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
        b.paragraph(iface_(PRESET_LABEL), 11.5, kit.MUTED, leading=1.2)
        b.gap(2)
        b.choice("preset", [(k, iface_(l)) for k, l in FLUID_CHOICES], self.preset, "choice_open",
                 open=lambda: not self.fold.folded and self.open_choice == "preset", close_action="choice_close")
        b.gap(3)
        b.buttons([
            ("quality_preset", key, iface_(lbl),
             "primary" if (self.grid_res == gres and self.particles == pcnt and self.sim_frames == frms) else "secondary", True)
            for key, lbl, gres, pcnt, frms in QUALITY_PRESETS
        ], align="left", height=24)
        b.gap(3)
        b.slider("slider", "grid_res", iface_("Sparse Grid Resolution"), self.grid_res, 12, 128, unit="")
        b.gap(2)
        b.slider("slider", "particles", iface_("Liquid Particles"), self.particles, 64, 131072, unit="")
        b.gap(2)
        b.slider("slider", "sim_frames", iface_("Simulation Frames"), self.sim_frames, 4, 240, unit=" f")
        b.gap(2)
        b.slider("slider", "buoyancy", iface_("Smoke Buoyancy"), self.buoyancy, 0.5, 10.0, unit="")
        b.gap(2)
        b.slider("slider", "viscosity", iface_("Liquid Viscosity"), self.viscosity, 0.0, 0.5, unit="")
        b.gap(3)
        b.text_field("field", "expr", self.expr_field, placeholder=iface_(MATH_PH), label=iface_(MATH_LABEL))
        b.gap(2)
        b.buttons([
            ("math_preset", formula, iface_(lbl), "primary" if self.expr_field.text.strip() == formula else "secondary", True)
            for formula, lbl in MATH_PRESETS
        ], align="left", height=24)
        b.gap(3)
        b.text_field("field", "output", self.output_field, placeholder=iface_(OUT_PH), label=iface_(OUT_LABEL))
        b.gap(2)
        b.toggle("toggle_vdb", None, iface_("Sparse OpenVDB & Two-Way Coupling"), self.export_vdb)
        b.gap(2)
        b.toggle("toggle_vdb_seq", None, iface_("Animated Per-Frame OpenVDB Sequence"), self.vdb_sequence)
        b.gap(2)
        b.toggle("toggle_server", None, iface_("Send Fluid Sim to angelo-server"), getattr(self, "send_to_server", False))
        b.gap(5)
        b.buttons([
            ("smoke_sim", None, iface_(SMOKE_BTN), "primary", True),
            ("liquid_sim", None, iface_(LIQUID_BTN), "secondary", True),
            ("whitewater_sim", None, iface_(WHITEWATER_BTN), "secondary", True),
        ], align="left", height=28)
        b.gap(4)
        b.buttons([
            ("particles", None, iface_(PARTICLE_BTN), "secondary", True),
            ("math_expr", None, iface_(MATH_BTN), "secondary", has_mesh),
            ("done", None, iface_(DONE), "secondary", True),
        ], align="left", height=28)
        b.collapse_button("collapse", False)
        b.close_button("done")
        return b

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
        elif action == "preset":
            self.preset, self.open_choice = value, None
        elif action == "quality_preset":
            for key, _lbl, gres, pcnt, frms in QUALITY_PRESETS:
                if key == value:
                    self.grid_res, self.particles, self.sim_frames = gres, pcnt, frms
                    break
        elif action == "math_preset":
            self.expr_field.text = str(value or "")
        elif action == "tab_select":
            self.active_tab = value if value in ("SIM", "CACHE") else "SIM"
            self.confirm_clear = False
        elif action == "toggle_vdb":
            self.export_vdb = not self.export_vdb
        elif action == "toggle_vdb_seq":
            self.vdb_sequence = not self.vdb_sequence
        elif action == "toggle_server":
            self.send_to_server = not getattr(self, "send_to_server", False)
        elif ctrl.step_slider(self, action, value, SLIDER_SPECS):
            pass
        elif action in self.scene_actions:
            self.open_choice = None
            if action == "cache_clear" and not self.confirm_clear:
                self.confirm_clear = True
                self.status = (WARN_KIND, iface_("Click Confirm Clear to delete managed caches."), "")
                self.error = ""
                self._version += 1
                host.redraw()
                return
            self.confirm_clear = False
            params = {
                "grid_res": int(self.grid_res),
                "particles": int(self.particles),
                "sim_frames": int(self.sim_frames),
                "buoyancy": float(self.buoyancy),
                "viscosity": float(self.viscosity),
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
                grant_guard.clicked(bpy.ops.angelo).server_offload_run(
                    "EXEC_DEFAULT",
                    job_kind=jkind, output_dir=params["output_dir"],
                    params_json=json.dumps({
                        "sim_mode": self.preset, "grid_res": params["grid_res"],
                        "particle_count": params["particles"], "frames": params["sim_frames"],
                        "buoyancy": params["buoyancy"], "viscosity": params["viscosity"],
                        "export_vdb": params["export_vdb"],
                    }),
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
