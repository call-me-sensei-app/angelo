# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python corner card for Procedural Fracture & Edge Damage Studio (NO_NUMPY_OK)."""

from dataclasses import dataclass

from . import card_fold, card_keep_clear as keep, card_kit as kit, fracture_damage_spec as fspec, studio_card_controls as ctrl
from .ui_text import iface_, is_rtl, join, language, n_

KIND = "fracture_damage"
WIDTH = 420
SESSION = {"collapsed": None, "anchor": None}

TITLE = n_("Fracture & Edge Damage")
SUBTITLE = n_("Non-destructive cracks, chipped edges, 3D cut gizmo & shard physics.")
CHIP_NO_OBJ = n_("Select Mesh")
CHIP_LIVE_AUTO = n_("Live · Auto")
CHIP_LIVE_MANUAL = n_("Live · Manual")
CHIP_OPEN_MESH = n_("Open Mesh")
CHIP_READY = n_("Closed Mesh")
CHIP_MULTI = n_("{count} Selected")
CHIP_ISLANDS = n_("{count} Pieces")

OPEN_TITLE = n_("Mesh has open edges")
OPEN_BODY = n_("Fracture works best on closed solids. Auto-Solidify wraps thin shells automatically.")
OPEN_FIX_BTN = n_("Auto-Solidify & Apply")
OVERLAYS_TITLE = n_("Viewport overlays hidden")
OVERLAYS_BODY = n_("Enable Viewport Overlays in the 3D header to drag the Manual cut-plane gizmo.")

PRESET_LABEL = n_("Look Preset")
METHOD_LABEL = n_("Fracture Mode")
ENABLE_FRAC_TOGGLE = n_("Enable Fracture")
ITER_LABEL = n_("Split Depth (~{pieces} pcs)")
RES_LABEL = n_("Crack Detail")
NOISE_STR_LABEL = n_("Crack Roughness")
NOISE_SCL_LABEL = n_("Crack Scale")
HAIRLINE_LABEL = n_("Hairline Depth")

MANUAL_HINT = n_("1 cut plane — drag the 3D gizmo in viewport, or pick a quick cut:")
CUT_CTR_BTN, CUT_HORIZ_BTN, CUT_VERT_BTN, CUT_DIAG_BTN = n_("Center"), n_("Horiz"), n_("Vert"), n_("Diag")

EDGE_SEC = n_("Edge Chipping & Ground Mask")
EDGE_TOGGLE = n_("Enable Edge Chipping")
CHIP_DEPTH_LABEL = n_("Chip Depth")
VOXEL_LABEL = n_("Voxel Size (smaller = finer)")
EDGE_NOISE_LABEL = n_("Chip Roughness")
AVOID_INT_TOGGLE = n_("Protect Interior Faces")
MASK_GROUND_TOGGLE = n_("Protect Bottom (Local Z)")

INTERIOR_SEC = n_("Interior Relief & Shading")
INT_DETAIL_TOGGLE = n_("Interior Relief Noise")
DETAIL_STR_LABEL = n_("Relief Strength")
DETAIL_SCL_LABEL = n_("Relief Scale")
HARDEN_TOGGLE = n_("Harden Cut Boundaries")
SOLIDIFY_TOGGLE = n_("Auto-Solidify Open Shells")
NORMALS_TOGGLE = n_("Weighted Normals Finish")

BAKE_SEC = n_("Materials, Preview & Bake")
MAT_STYLE_LABEL = n_("Interior & Chip Material")
EXPLODE_TOGGLE = n_("Live Explode Preview")
EXPLODE_SPREAD_LABEL = n_("Explode Spread")
BAKE_HINT = n_("Creates shard objects in '<Object>_Shards' and hides original.")
BAKE_RB_BTN, APPLY_ALL_BTN, REMOVE_BTN = n_("Bake + Rigid Body"), n_("Apply to All"), n_("Remove")
APPLY_BTN, UPDATE_BTN, SEED_BTN, BAKE_BTN, BAKE_N_BTN, DONE = (
    n_("Apply"), n_("Update"), n_("New Seed"), n_("Bake Shards"), n_("Bake {count}"), n_("Done"),
)

PRESET_CHOICES = (
    ("CONCRETE_BLOCK", n_("Concrete Block")), ("STONE_RUINS", n_("Stone Ruins")),
    ("SHATTERED_PILLAR", n_("Shattered Pillar")), ("SUBTLE_EDGE_WEAR", n_("Subtle Edge Wear")),
    ("MANUAL_SLICE", n_("Manual Slice (3D Gizmo)")), ("MOLTEN_CRACK", n_("Molten Cracks")),
    ("CUSTOM", n_("Custom")),
)
PRESET_SWATCHES = (
    ("CONCRETE_BLOCK", n_("Concrete"), (0.55, 0.54, 0.51)), ("STONE_RUINS", n_("Ruins"), (0.42, 0.39, 0.34)),
    ("SHATTERED_PILLAR", n_("Pillar"), (0.48, 0.49, 0.52)), ("SUBTLE_EDGE_WEAR", n_("Wear"), (0.64, 0.63, 0.60)),
    ("MANUAL_SLICE", n_("Slice"), (0.34, 0.52, 0.68)), ("MOLTEN_CRACK", n_("Molten"), (0.88, 0.32, 0.08)),
)
METHOD_CHOICES = (("AUTO", n_("Auto (Procedural)")), ("MANUAL", n_("Manual (3D Gizmo)")))
MAT_STYLE_CHOICES = (
    ("CONCRETE_CHIP", n_("Concrete Chip")), ("STONE_INTERIOR", n_("Rough Stone")),
    ("MOLTEN_GLOW", n_("Molten Glow")), ("KEEP_EXISTING", n_("Keep Existing Slots")),
)
SLIDER_SPECS = {
    "iterations": ("iterations", 1, 8, 1), "resolution": ("resolution", 8, 96, 4),
    "noise_strength": ("noise_strength", 0.0, 1.5, 0.05), "noise_scale": ("noise_scale", 0.1, 8.0, 0.1),
    "hairline_strength": ("hairline_strength", 0.0, 0.03, 0.002), "chip_depth": ("chip_depth", 0.0, 0.15, 0.005),
    "voxel_size": ("voxel_size", 0.014, 0.12, 0.004), "edge_noise_strength": ("edge_noise_strength", 0.0, 1.2, 0.05),
    "detail_noise_strength": ("detail_noise_strength", 0.0, 0.6, 0.02),
    "detail_noise_scale": ("detail_noise_scale", 0.02, 2.0, 0.02),
    "debug_split_geometry": ("debug_split_geometry", 0.0, 0.6, 0.02),
}

CHIP_DONE, CHIP_WARN, CHIP_LIVE, INFO_KIND, ERROR_KIND = (
    "done", "needs_you", "working", "info", "error",  # i18n: status kinds
)


def place_at(builder, region_w, region_h, anchor):
    s, width, height, margin = builder.s, builder.width, builder.height(), 8 * builder.s
    x = min(max(anchor[0], margin), max(region_w - width - margin, margin))
    top = min(max(region_h - anchor[1], min(height + margin, region_h - 10 * s)), region_h - margin)
    return builder.place(x, top, False, (region_w, region_h))


@dataclass(frozen=True)
class Snapshot:
    object_name: str = ""
    has_modifier: bool = False
    is_manifold: bool = True
    boundary_edges: int = 0
    method: str = "AUTO"
    island_count: int = 0
    selected_mesh_count: int = 0
    overlays_hidden: bool = False
    state_sig: str = ""
    state_items: tuple = ()
    keep_clear: tuple = keep.NOTHING


FractureDamageSnapshot = Snapshot


class FractureDamageCard(kit.BaseCard):
    kind, modal, priority, cancel_action, outside_dismisses = KIND, False, 30, "done", False
    drag_action = "move"
    scene_actions = frozenset({
        "preset", "apply", "apply_all", "auto_solidify_apply", "reseed", "remove",
        "method", "cut_center", "cut_horiz", "cut_vert", "cut_diag",
        "bake_shards", "bake_rigid_body",
    })

    def __init__(self, source):
        self.source = source
        self.screen, self.region_h = keep.NOTHING, 0
        self.fold = card_fold.Fold(SESSION["collapsed"])
        self.open_choice, self.status, self.error, self._version = None, None, "", 0
        self._hydrated_sig, self._hydrated_obj = None, None
        self._dirty = set()
        self.preset = "CONCRETE_BLOCK"
        self._apply_dict_to_fields(fspec.resolve_fracture_params({"preset": "CONCRETE_BLOCK"}))
        self.edge_open = self.interior_open = self.bake_open = False
        self._sync_initial()

    def _apply_dict_to_fields(self, st):
        self.enable_fracture = bool(st.get("enable_fracture", True))
        self.method = str(st.get("method", "AUTO")).upper()
        self.iterations = int(round(float(st.get("iterations", 3))))
        self.resolution = int(round(float(st.get("resolution", 32))))
        self.noise_scale = round(float(st.get("noise_scale", 1.2)), 3)
        self.noise_strength = round(float(st.get("noise_strength", 0.38)), 3)
        self.hairline_strength = round(float(st.get("hairline_strength", 0.006)), 4)
        self.interior_detail = bool(st.get("interior_detail", True))
        self.detail_noise_scale = round(float(st.get("detail_noise_scale", 6.0)), 3)
        self.detail_noise_strength = round(float(st.get("detail_noise_strength", 0.03)), 4)
        self.harden_boundary = bool(st.get("harden_boundary", True))
        self.edge_damage = bool(st.get("edge_damage", True))
        self.voxel_size = round(float(st.get("voxel_size", 0.032)), 4)
        self.chip_depth = round(max(0.0, -float(st.get("damage_depth", -0.025))), 4)
        self.edge_noise_strength = round(float(st.get("edge_noise_strength", 0.42)), 3)
        self.avoid_interior = bool(st.get("avoid_interior", True))
        self.mask_min_z = bool(st.get("mask_min_z", False))
        self.debug_explode = bool(st.get("debug_explode", False))
        self.debug_split_geometry = round(float(st.get("debug_split_geometry", 0.0)), 3)
        ms = str(st.get("material_style", "CONCRETE_CHIP")).upper()
        self.material_style = ms if ms in fspec.MATERIAL_STYLE_SPECS else "CONCRETE_CHIP"
        self.auto_solidify = bool(st.get("auto_solidify", False))
        self.finish_normals = bool(st.get("finish_normals", True))

    def _sync_initial(self):
        try:
            init = self.source.initial_state()
        except Exception:
            init = None
        if isinstance(init, dict) and init:
            self._apply_dict_to_fields(init)
            self._dirty.clear()

    def _hydrate_from_snapshot(self, snap):
        if snap.object_name != self._hydrated_obj:
            self._hydrated_obj = snap.object_name
            self.status, self.error = None, ""
            self._dirty.clear()
        sig = f"{snap.object_name}|{snap.has_modifier}|{snap.state_sig}"
        if sig == self._hydrated_sig:
            return
        self._hydrated_sig = sig
        if snap.has_modifier and snap.state_items:
            self._apply_dict_to_fields(dict(snap.state_items))
            self._dirty.clear()

    def drag(self, x, top):
        SESSION["anchor"] = (x, self.region_h - top)

    def undrag(self):
        SESSION["anchor"] = None

    def version(self):
        snap = self.source.snapshot()
        self.screen = snap.keep_clear
        self._hydrate_from_snapshot(snap)
        return (
            snap.object_name, snap.has_modifier, snap.is_manifold, snap.boundary_edges, snap.method,
            snap.island_count, snap.selected_mesh_count, snap.overlays_hidden, snap.state_sig, snap.keep_clear,
            self.preset, self.enable_fracture, self.method, self.iterations, self.resolution,
            self.noise_scale, self.noise_strength, self.hairline_strength, self.interior_detail,
            self.detail_noise_scale, self.detail_noise_strength, self.harden_boundary, self.edge_damage,
            self.voxel_size, self.chip_depth, self.edge_noise_strength, self.avoid_interior,
            self.mask_min_z, self.debug_explode, self.debug_split_geometry, self.material_style,
            self.auto_solidify, self.finish_normals, self.edge_open, self.interior_open, self.bake_open,
            self.open_choice, self.status, self.error, self.fold.folded, SESSION["anchor"], self._version, language(),
        )

    def layout(self, view, region_w, region_h, scale, ui):
        snap = self.source.snapshot()
        self.screen, self.region_h = snap.keep_clear, region_h
        self._hydrate_from_snapshot(snap)
        anchor = SESSION["anchor"]
        return card_fold.layout(
            self.fold, lambda size, folded: self._build(view, size, region_w, ui, snap, folded),
            region_w, region_h, scale, self.screen, is_rtl(),
            anchored=(lambda b: place_at(b, region_w, region_h, anchor)) if anchor else None,
        )

    def _folded(self, b, snap):
        b.heading(join([iface_(TITLE), snap.object_name or iface_(CHIP_NO_OBJ)], card_fold.SEPARATOR),
                  15, width=b.inner - 2 * 28 * b.s - 16 * b.s)
        b.title_handle(self.drag_action, b.y + 6 * b.s, click="expand")
        b.collapse_button("collapse", True)
        b.close_button("done")
        return b

    def _build(self, view, scale, region_w, ui, snap, folded=False):
        b = kit.Builder(view, scale, min(WIDTH * scale, region_w - 40 * scale), ui, padding=14)
        if folded:
            return self._folded(b, snap)
        top = b.y
        b.icon("fracture_damage", b.pad, b.y, 32)
        tx = b.pad + 42 * b.s
        b.paragraph(iface_(TITLE), 16, kit.TEXT, x=tx, width=b.width - tx - b.pad - 56 * b.s, leading=1.2)
        b.header_bottom = max(b.y, top + 32 * b.s)
        b.title_handle(self.drag_action, b.header_bottom, click=None)
        b.y = b.header_bottom + 4 * b.s

        if not snap.object_name:
            chips = [(CHIP_WARN, iface_(CHIP_NO_OBJ))]
        else:
            chips = [(CHIP_DONE, snap.object_name)]
            if snap.has_modifier:
                chips.append((CHIP_LIVE, iface_(CHIP_LIVE_MANUAL if snap.method == "MANUAL" else CHIP_LIVE_AUTO)))
                if snap.island_count > 0:
                    chips.append((CHIP_DONE, iface_(CHIP_ISLANDS, count=snap.island_count)))
            else:
                chips.append((CHIP_DONE if snap.is_manifold else CHIP_WARN, iface_(CHIP_READY if snap.is_manifold else CHIP_OPEN_MESH)))
            if snap.selected_mesh_count > 1:
                chips.append((CHIP_LIVE, iface_(CHIP_MULTI, count=snap.selected_mesh_count)))
        b.chips(chips)
        b.gap(3)
        b.paragraph(iface_(SUBTITLE), 11.5, kit.MUTED, leading=1.2)
        b.gap(4)

        if self.error:
            b.notice(ERROR_KIND, self.error)
            b.gap(4)
        elif self.status:
            kind, title, body = self.status
            b.notice(kind, title, body)
            b.gap(4)
        elif snap.object_name and not snap.is_manifold and not snap.has_modifier:
            b.notice(INFO_KIND, iface_(OPEN_TITLE), iface_(OPEN_BODY),
                     actions=[("auto_solidify_apply", None, iface_(OPEN_FIX_BTN))])
            b.gap(4)
        elif snap.has_modifier and snap.method == "MANUAL" and snap.overlays_hidden:
            b.notice(INFO_KIND, iface_(OVERLAYS_TITLE), iface_(OVERLAYS_BODY))
            b.gap(4)

        b.paragraph(iface_(PRESET_LABEL), 11.5, kit.MUTED, leading=1.2)
        b.gap(2)
        b.swatch_strip("preset", [(k, iface_(lbl), c) for k, lbl, c in PRESET_SWATCHES], self.preset)
        b.gap(3)
        b.choice("preset", [(k, iface_(lbl)) for k, lbl in PRESET_CHOICES], self.preset, "choice_open",
                 open=lambda: not self.fold.folded and self.open_choice == "preset", close_action="choice_close")
        b.gap(4)

        b.toggle("toggle_enable_frac", None, iface_(ENABLE_FRAC_TOGGLE), self.enable_fracture)
        b.gap(2)
        if self.enable_fracture:
            b.paragraph(iface_(METHOD_LABEL), 11.5, kit.MUTED, leading=1.2)
            b.choice("method", [(k, iface_(lbl)) for k, lbl in METHOD_CHOICES], self.method, "choice_open",
                     open=lambda: not self.fold.folded and self.open_choice == "method", close_action="choice_close")
            b.gap(3)
            if self.method == "AUTO":
                approx = min(128, 1 << max(1, min(7, int(self.iterations))))
                b.slider("slider", "iterations", iface_(ITER_LABEL, pieces=approx), self.iterations, 1, 8, unit="")
                b.gap(2)
            else:
                b.paragraph(iface_(MANUAL_HINT), 11.0, kit.MUTED, leading=1.2)
                b.gap(2)
                ho = bool(snap.object_name)
                b.buttons([("cut_center", None, iface_(CUT_CTR_BTN), "secondary", ho),
                           ("cut_horiz", None, iface_(CUT_HORIZ_BTN), "secondary", ho),
                           ("cut_vert", None, iface_(CUT_VERT_BTN), "secondary", ho),
                           ("cut_diag", None, iface_(CUT_DIAG_BTN), "secondary", ho)], align="left", height=25)
                b.gap(3)
            for k, lbl, lo, hi, u in (("resolution", RES_LABEL, 8, 96, ""),
                                      ("noise_strength", NOISE_STR_LABEL, 0.0, 1.5, ""),
                                      ("hairline_strength", HAIRLINE_LABEL, 0.0, 0.03, "m")):
                b.slider("slider", k, iface_(lbl), getattr(self, k), lo, hi, unit=u)
                b.gap(2)

        b.disclosure("toggle_edge_sec", iface_(EDGE_SEC), self.edge_open)
        if self.edge_open:
            b.gap(3)
            b.toggle("toggle_edge_dmg", None, iface_(EDGE_TOGGLE), self.edge_damage)
            b.gap(2)
            if self.edge_damage:
                for k, lbl, lo, hi, u in (("chip_depth", CHIP_DEPTH_LABEL, 0.0, 0.15, "m"),
                                          ("voxel_size", VOXEL_LABEL, 0.014, 0.12, ""),
                                          ("edge_noise_strength", EDGE_NOISE_LABEL, 0.0, 1.2, "")):
                    b.slider("slider", k, iface_(lbl), getattr(self, k), lo, hi, unit=u)
                    b.gap(2)
                b.toggle("toggle_avoid_int", None, iface_(AVOID_INT_TOGGLE), self.avoid_interior)
                b.gap(2)
            b.toggle("toggle_mask_z", None, iface_(MASK_GROUND_TOGGLE), self.mask_min_z)
        b.gap(3)

        b.disclosure("toggle_int_sec", iface_(INTERIOR_SEC), self.interior_open)
        if self.interior_open:
            b.gap(3)
            b.toggle("toggle_int_detail", None, iface_(INT_DETAIL_TOGGLE), self.interior_detail)
            b.gap(2)
            if self.interior_detail:
                b.slider("slider", "detail_noise_strength", iface_(DETAIL_STR_LABEL), self.detail_noise_strength, 0.0, 0.6, unit="m")
                b.gap(2)
                b.slider("slider", "detail_noise_scale", iface_(DETAIL_SCL_LABEL), self.detail_noise_scale, 0.02, 2.0, unit="")
                b.gap(2)
            b.slider("slider", "noise_scale", iface_(NOISE_SCL_LABEL), self.noise_scale, 0.1, 8.0, unit="")
            b.gap(2)
            b.toggle("toggle_harden", None, iface_(HARDEN_TOGGLE), self.harden_boundary)
            b.gap(2)
            b.toggle("toggle_solidify", None, iface_(SOLIDIFY_TOGGLE), self.auto_solidify)
            b.gap(2)
            b.toggle("toggle_normals", None, iface_(NORMALS_TOGGLE), self.finish_normals)
        b.gap(3)

        b.disclosure("toggle_bake_sec", iface_(BAKE_SEC), self.bake_open)
        if self.bake_open:
            b.gap(3)
            b.paragraph(iface_(MAT_STYLE_LABEL), 11.5, kit.MUTED, leading=1.2)
            b.choice("material_style", [(k, iface_(lbl)) for k, lbl in MAT_STYLE_CHOICES], self.material_style,
                     "choice_open", open=lambda: not self.fold.folded and self.open_choice == "material_style",
                     close_action="choice_close")
            b.gap(3)
            b.toggle("toggle_explode", None, iface_(EXPLODE_TOGGLE), self.debug_explode)
            if self.debug_explode:
                b.gap(2)
                b.slider("slider", "debug_split_geometry", iface_(EXPLODE_SPREAD_LABEL), self.debug_split_geometry, 0.0, 0.6, unit="")
            b.gap(3)
            b.paragraph(iface_(BAKE_HINT), 11.0, kit.MUTED, leading=1.2)
            b.gap(2)
            hm = bool(snap.object_name and snap.has_modifier)
            b.buttons([("bake_rigid_body", None, iface_(BAKE_RB_BTN), "secondary", hm),
                       ("remove", None, iface_(REMOVE_BTN), "secondary", hm)], align="left", height=26)
        b.gap(5)

        ho, hm = bool(snap.object_name), bool(snap.object_name and snap.has_modifier)
        bake_lbl = iface_(BAKE_N_BTN, count=snap.island_count) if (hm and snap.island_count > 1) else iface_(BAKE_BTN)
        b.buttons([("apply", None, iface_(UPDATE_BTN if hm else APPLY_BTN), "primary", ho),
                   ("reseed", None, iface_(SEED_BTN), "secondary", hm),
                   ("bake_shards", None, bake_lbl, "secondary", hm),
                   ("done", None, iface_(DONE), "secondary", True)], align="left", height=30)
        if snap.selected_mesh_count > 1:
            b.gap(3)
            b.buttons([("apply_all", None, iface_(APPLY_ALL_BTN), "secondary", True)], align="left", height=26)
        b.collapse_button("collapse", False)
        b.close_button("done")
        return b

    def _collect_params(self, *, only_dirty=False, has_modifier=False):
        full = {
            "enable_fracture": bool(self.enable_fracture), "method": self.method,
            "iterations": int(round(self.iterations)), "resolution": int(round(self.resolution)),
            "noise_scale": float(self.noise_scale), "noise_strength": float(self.noise_strength),
            "hairline_strength": float(self.hairline_strength), "interior_detail": bool(self.interior_detail),
            "detail_noise_scale": float(self.detail_noise_scale), "detail_noise_strength": float(self.detail_noise_strength),
            "harden_boundary": bool(self.harden_boundary), "edge_harden_boundary": bool(self.harden_boundary),
            "edge_damage": bool(self.edge_damage), "voxel_size": float(self.voxel_size),
            "chip_depth": float(self.chip_depth), "edge_noise_strength": float(self.edge_noise_strength),
            "avoid_interior": bool(self.avoid_interior), "mask_min_z": bool(self.mask_min_z),
            "debug_explode": bool(self.debug_explode), "debug_split_geometry": float(self.debug_split_geometry),
            "material_style": self.material_style, "auto_solidify": bool(self.auto_solidify),
            "finish_normals": bool(self.finish_normals),
        }
        if has_modifier and only_dirty:
            out = {"operation": "UPDATE", "preset": "CUSTOM"}
            keys = set(self._dirty)
            if "harden_boundary" in keys:
                keys.add("edge_harden_boundary")
            for k in keys:
                if k in full:
                    out[k] = full[k]
            return out
        return {"operation": "APPLY", "preset": self.preset if not self._dirty else "CUSTOM", **full}

    def _run(self, action, params=None):
        self.error = ""
        try:
            res = self.source.apply(action, params or {})
        except Exception as exc:
            self.error = str(exc)
            return None
        if isinstance(res, dict) and res.get("error"):
            self.error = str(res["error"])
        elif isinstance(res, dict) and res.get("status"):
            self.status = (INFO_KIND, str(res["status"]), str(res.get("detail") or ""))
        return res

    def act(self, action, value, host):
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
        elif action in ("toggle_edge_sec", "toggle_int_sec", "toggle_bake_sec"):
            attr = {"toggle_edge_sec": "edge_open", "toggle_int_sec": "interior_open", "toggle_bake_sec": "bake_open"}[action]
            self.open_choice = None
            setattr(self, attr, not getattr(self, attr))
        elif ctrl.step_slider(self, action, value, SLIDER_SPECS):
            skey = value[0] if (action == "slider_set" and isinstance(value, tuple)) else value
            if skey in ("iterations", "resolution"):
                setattr(self, skey, int(round(float(getattr(self, skey)))))
            self._dirty.add(str(skey))
            self.preset = "CUSTOM"
        elif action == "slider" and isinstance(value, tuple) and len(value) == 2:
            key, num = value
            setattr(self, key, int(round(float(num))) if key in ("iterations", "resolution") else round(float(num), 4))
            self._dirty.add(key)
            self.preset = "CUSTOM"
        elif action in {
            "toggle_enable_frac", "toggle_edge_dmg", "toggle_avoid_int", "toggle_mask_z",
            "toggle_int_detail", "toggle_harden", "toggle_solidify", "toggle_normals", "toggle_explode",
        }:
            attr = {
                "toggle_enable_frac": "enable_fracture", "toggle_edge_dmg": "edge_damage",
                "toggle_avoid_int": "avoid_interior", "toggle_mask_z": "mask_min_z",
                "toggle_int_detail": "interior_detail", "toggle_harden": "harden_boundary",
                "toggle_solidify": "auto_solidify", "toggle_normals": "finish_normals", "toggle_explode": "debug_explode",
            }[action]
            setattr(self, attr, not getattr(self, attr))
            self._dirty.add(attr)
            self.preset = "CUSTOM"
        elif action == "preset" and value in fspec.PRESET_NAMES:
            self.preset, self.open_choice = str(value), None
            if self.preset in fspec.PRESETS:
                self._apply_dict_to_fields(fspec.resolve_fracture_params({"preset": self.preset}))
                self._dirty.clear()
                self._run("apply_preset", {"operation": "APPLY", "preset": self.preset, "reset": True})
        elif action == "method" and value in ("AUTO", "MANUAL"):
            self.method, self.open_choice = str(value), None
            self._dirty.add("method")
            snap = self.source.snapshot()
            if self.method == "MANUAL" and snap.object_name:
                p = {"operation": "UPDATE", "preset": "CUSTOM", "method": "MANUAL", "enable_fracture": True} if snap.has_modifier else self._collect_params(only_dirty=False, has_modifier=False)
                self._run("apply", p)
                self._dirty.clear()
        elif action == "material_style" and value in fspec.MATERIAL_STYLE_NAMES:
            self.material_style, self.open_choice = str(value), None
            self._dirty.add("material_style")
        elif action == "auto_solidify_apply":
            self.auto_solidify = True
            p = self._collect_params(only_dirty=False, has_modifier=False)
            p["auto_solidify"] = True
            self._run("apply", p)
            self._dirty.clear()
        elif action == "apply":
            snap = self.source.snapshot()
            self._run("apply", self._collect_params(only_dirty=True, has_modifier=snap.has_modifier))
            self._dirty.clear()
        elif action == "apply_all":
            self._run("apply_all", self._collect_params(only_dirty=False, has_modifier=False))
            self._dirty.clear()
        elif action in ("reseed", "remove", "cut_center", "cut_horiz", "cut_vert", "cut_diag"):
            self._run(action, {})
        elif action in ("bake_shards", "bake_rigid_body"):
            self._run(action, {"add_rigid_body": (action == "bake_rigid_body"),
                               "explode": float(self.debug_split_geometry) if self.debug_explode else 0.0})
        self._version += 1
        host.redraw()
