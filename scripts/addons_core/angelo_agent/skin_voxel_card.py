# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Geodesic Voxel Skinning, Weight Layers, Twist Ramp, Correctives & Cached Playback corner card (NO_NUMPY_OK)."""

from dataclasses import dataclass

from . import card_fold, card_keep_clear as keep, card_kit as kit, skin_voxel_transfer_tab as wt_tab, studio_card_controls as ctrl
from .studios.twist_corrective.ramp_math import predicted_radius_retention
from .ui_text import iface_, is_rtl, join, language, n_, plural_

KIND = "skin_voxel"
WIDTH = 420

TITLE = n_("Geodesic Skinning & Playback")
SUBTITLE_BIND = n_("No-bleed voxel heat binding, weight layers & background timeline caching.")
SUBTITLE_TWIST = n_("Coil-spring harmonic twist ramps & game-ready native corrective bones.")
CHIP_NO_RIG = n_("Select Mesh + Armature")
CHIP_BOUND = n_("{mesh} \u2192 {arm}")
CHIP_BOUND_MULTI = n_("{mesh} (+{extra}) \u2192 {arm}")
CHIP_ARM_ONLY = n_("Rig: {arm} (no mesh)")
CHIP_LBS = n_("LBS {pct}% @ {deg}\u00b0")
RES_LABEL = n_("Voxel Grid Resolution")
BIND_MODE_LABEL = n_("Skin Bind Algorithm")
BIND_BTN = n_("Voxel Bind")
INIT_BTN = n_("Init / Bake Layers")
MIRROR_BTN = n_("Mirror X")
CACHE_BTN = n_("Warm Playback Cache")
TAB_BIND = n_("Bind & Cache")
TAB_TWIST = n_("Twist & Corr.")
TABS = (("bind", TAB_BIND), ("weight_transfer", wt_tab.TAB_TRANSFER), ("twist_corrective", TAB_TWIST))

TC_LIMB_LABEL = n_("Target Limbs")
TC_OPTS_SECTION = n_("Twist Options (Mode, Basis, Angle, Naming)")
TC_CORR_SECTION = n_("Corrective Bones")
TC_MODE_LABEL = n_("Twist Mode")
TC_BASIS_LABEL = n_("Ramp Basis")
TC_NAMING_LABEL = n_("Bone Naming")
TC_ADOPT_TOGGLE = n_("Adopt Existing Twist Chains")
TC_RING_SNAP_TOGGLE = n_("Ring Snap (Clean Quad Loops)")
TC_BUILD_BTN = n_("Build / Adopt Twist")
TC_RAMP_BTN = n_("Smooth Ramp")
TC_CORR_BTN = n_("Add Correctives")
TC_INSPECT_BTN = n_("Inspect")
TC_VAL_BTN = n_("Validate LBS")
TC_BAKE_BTN = n_("Bake")
TC_REMOVE_BTN = n_("Remove")
TC_REMOVE_CONFIRM_TITLE = n_("Confirm Removal ({scope})")
TC_REMOVE_CONFIRM_BTN = n_("Confirm Remove")
TC_CANCEL_BTN = n_("Cancel")
TC_REMOVE_CONFIRM_BODY = n_("Removes {summary} across all limbs and restores pre-op deform weights.")
TC_REMOVE_SCOPE_LABEL = n_("Remove Scope")
DONE = n_("Done")

RES_CHOICES = (("16", n_("Fast 16x16x16")), ("24", n_("Balanced 24x24x24")), ("36", n_("Detailed 36x36x36")))
BIND_MODES = (("GEODESIC_VOXEL", n_("Geodesic Voxel")), ("HYBRID_HEAT", n_("Hybrid Heat")))
TC_LIMB_CHOICES = (
    ("FOREARM", n_("Forearms")), ("ALL", n_("All 4 Limbs")),
    ("UPPER_ARM", n_("Upper Arms")), ("THIGH", n_("Thighs")), ("SHIN", n_("Shins")),
)
TC_MODE_CHOICES = (
    ("AUTO", n_("Auto (Anatomical)")), ("DISTAL", n_("Distal (Hand/Foot)")),
    ("PROXIMAL", n_("Proximal Counter-Twist")), ("BOTH", n_("Both Ends")),
)
TC_BASIS_CHOICES = (("LINEAR", n_("Linear Coil (Min Shear)")), ("SMOOTHSTEP", n_("Smoothstep (N <= 2)")))
TC_NAMING_CHOICES = (
    ("AUTO", n_("Auto (Match Rig)")), ("UE5", n_("Unreal 5 (_twist_01_l)")), ("PARENT_STYLE", n_("Parent Style (.L/.R)")),
)
TC_PRESET_CHOICES = (
    ("FULL_BODY", n_("Full Body (All 7 Joints)")), ("HIP_GLUTE", n_("Hips & Glutes")),
    ("HIP_FRONT_CROTCH", n_("Hip Front / Crotch")), ("ELBOW", n_("Elbows (Out + In)")),
    ("KNEE", n_("Knees (Cap + Back)")), ("SHOULDER_DELTOID", n_("Shoulders (Deltoid)")),
    ("SHOULDER_AXILLA", n_("Shoulders (Axilla)")), ("WRIST", n_("Wrists (Palmar + Dorsal)")),
)
TC_REMOVE_SCOPE_CHOICES = (
    ("ALL", n_("All (Twist + Correctives)")), ("TWIST", n_("Twist Chains Only")), ("CORRECTIVES", n_("Corrective Bones Only")),
)
SLIDER_SPECS = {
    "falloff": ("falloff", 1.0, 10.0, 0.5),
    "max_influences": ("max_influences", 0, 8, 1),
    "cache_step": ("cache_step", 1, 4, 1),
    "twist_count": ("twist_count", 2, 6, 1),
    "tc_design_twist": ("tc_design_twist", 30, 150, 5),
    "corr_strength": ("corr_strength", 0.2, 2.0, 0.1),
    **wt_tab.WT_SLIDER_SPECS,
}
CHIP_DONE, CHIP_WARN, CHIP_PREVIEW = "done", "needs_you", "preview"  # i18n: ui_kit_status chip kinds
INFO_KIND, WARN_KIND, ERROR_KIND, SUCCESS_KIND = "info", "warn", "error", "success"  # i18n: ui_kit_status notice kinds
SESSION = {"collapsed": None, "anchor": None}


def place_at(builder, region_w, region_h, anchor):
    s, width, height, margin = builder.s, builder.width, builder.height(), 8 * builder.s
    x = min(max(anchor[0], margin), max(region_w - width - margin, margin))
    top = min(max(region_h - anchor[1], min(height + margin, region_h - 10 * s)), region_h - margin)
    return builder.place(x, top, False, (region_w, region_h))


@dataclass(frozen=True)
class Snapshot:
    mesh_name: str = ""
    armature_name: str = ""
    layer_count: int = 0
    keep_clear: tuple = keep.NOTHING
    cache_fraction: float = 0.0
    twist_bone_count: int = 0
    corrective_bone_count: int = 0
    existing_chain_count: int = 0
    has_action: bool = False
    skinned_mesh_count: int = 0
    wt_source_name: str = ""
    wt_target_name: str = ""
    wt_target_count: int = 0
    wt_target_vgroups: tuple = ()
    wt_native_eigen: bool = True
    wt_source_weighted: bool = True


class SkinVoxelCard(kit.BaseCard):
    kind, modal, priority, cancel_action, outside_dismisses = KIND, False, 30, "done", False
    drag_action = "move"
    scene_actions = frozenset({
        "voxel_bind", "init_bake", "mirror_x", "warm_cache",
        "wt_transfer", "wt_paint_mask", "wt_inspect_wp",
        "tc_diagnose", "tc_build_twist", "tc_smooth_ramp", "tc_build_correctives",
        "tc_validate", "tc_bake", "tc_remove", "tc_remove_confirm",
    })

    def __init__(self, source):
        self.source = source
        self.active_tab = "bind"
        self.voxel_res = "24"
        self.bind_mode = "GEODESIC_VOXEL"
        self.falloff = 4.0
        self.max_influences = 4
        self.cache_step = 1
        self.bg_cache = True
        # Twist & Correctives controls
        self.tc_limb = "FOREARM"
        self.tc_mode = "AUTO"
        self.tc_basis = "LINEAR"
        self.tc_naming = "AUTO"
        self.tc_adopt_existing = True
        self.tc_ring_snap = False
        self.tc_preset = "FULL_BODY"
        self.tc_remove_scope = "ALL"
        self.tc_design_twist = 80
        self.tc_opts_open = False
        self.tc_corr_open = True
        self.confirm_remove = False
        self.twist_count = 3
        self.corr_strength = 1.0
        wt_tab.init_transfer_state(self)
        self.open_choice = None
        self.status = None
        self.error = ""
        self._version = 0
        self.fold = card_fold.Fold(SESSION["collapsed"])
        self.screen = keep.NOTHING
        self.region_h = 0

    def select_target_tab(self, target_tab):
        tok = str(target_tab or "").strip().lower()
        if tok in ("twist_corrective", "twist", "correctives"):
            self.active_tab = "twist_corrective"
        elif tok in ("weight_transfer", "transfer", "weights", "inpaint"):
            self.active_tab = "weight_transfer"
        else:
            self.active_tab = "bind"
        self.open_choice = None
        self.confirm_remove = False
        self._version += 1

    def drag(self, x, top):
        SESSION["anchor"] = (x, self.region_h - top)

    def undrag(self):
        SESSION["anchor"] = None

    def version(self):
        snap = self.source.snapshot()
        self.screen = snap.keep_clear
        return (
            snap.mesh_name, snap.armature_name, snap.layer_count, snap.twist_bone_count,
            snap.corrective_bone_count, snap.existing_chain_count, snap.has_action,
            snap.skinned_mesh_count, snap.keep_clear, self.active_tab,
            self.voxel_res, self.bind_mode, self.falloff, self.max_influences, self.cache_step,
            self.bg_cache, self.tc_limb, self.tc_mode, self.tc_basis, self.tc_naming,
            self.tc_adopt_existing, self.tc_ring_snap, self.tc_preset, self.tc_remove_scope,
            self.tc_design_twist, self.tc_opts_open, self.tc_corr_open,
            self.confirm_remove, self.twist_count, self.corr_strength,
            wt_tab.transfer_version_tuple(self, snap),
            self.open_choice, self.status, self.error,
            self.fold.folded, SESSION["anchor"], self._version, language(),
        )

    def layout(self, view, region_w, region_h, scale, ui):
        snap = self.source.snapshot()
        self.screen = snap.keep_clear
        self.region_h = region_h
        anchor = SESSION["anchor"]
        return card_fold.layout(
            self.fold,
            lambda size, folded: self._build(view, size, region_w, ui, snap, folded),
            region_w, region_h, scale, self.screen, is_rtl(),
            anchored=(lambda b: place_at(b, region_w, region_h, anchor)) if anchor else None,
        )

    def _folded(self, b, snap):
        b.heading(join([iface_(TITLE), snap.mesh_name or snap.armature_name or iface_(CHIP_NO_RIG)], card_fold.SEPARATOR),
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
        b.icon("skin_voxel", b.pad, b.y, 32)
        text_x = b.pad + 42 * b.s
        b.paragraph(iface_(TITLE), 16.0, kit.TEXT, x=text_x, width=b.width - text_x - b.pad - 56 * b.s, leading=1.2)
        b.header_bottom = max(b.y, top + 32 * b.s)
        b.title_handle(self.drag_action, b.header_bottom, click=None)
        b.y = b.header_bottom + 4 * b.s
        has_both = bool(snap.mesh_name and snap.armature_name)
        has_arm = bool(snap.armature_name)
        if self.active_tab == "weight_transfer":
            chips = wt_tab.build_transfer_chips(snap, CHIP_DONE, CHIP_WARN, CHIP_PREVIEW)
        else:
            chips = []
            if has_both:
                extra = max(0, int(snap.skinned_mesh_count) - 1)
                lbl = (
                    iface_(CHIP_BOUND_MULTI, mesh=snap.mesh_name, extra=extra, arm=snap.armature_name)
                    if extra > 0
                    else iface_(CHIP_BOUND, mesh=snap.mesh_name, arm=snap.armature_name)
                )
                chips.append((CHIP_DONE, lbl))
            elif has_arm and self.active_tab == "twist_corrective":
                chips.append((CHIP_PREVIEW, iface_(CHIP_ARM_ONLY, arm=snap.armature_name)))
            else:
                chips.append((CHIP_WARN, iface_(CHIP_NO_RIG)))
            if self.active_tab == "twist_corrective":
                deg = int(round(self.tc_design_twist))
                pred_pct = predicted_radius_retention(float(deg), int(self.twist_count)) * 100.0
                chips.append((CHIP_DONE if pred_pct >= 96.5 else CHIP_WARN, iface_(CHIP_LBS, pct=f"{pred_pct:.1f}", deg=deg)))
                tc_parts = []
                if snap.twist_bone_count > 0:
                    tc_parts.append(plural_(snap.twist_bone_count, "{count} twist", "{count} twists"))
                if snap.corrective_bone_count > 0:
                    tc_parts.append(plural_(snap.corrective_bone_count, "{count} corr", "{count} corr"))
                if tc_parts:
                    chips.append((CHIP_DONE, join(tc_parts, " \u00b7 ")))
            else:
                chips.append((CHIP_DONE, plural_(snap.layer_count, "{count} weight layer", "{count} weight layers")))
        b.chips(chips, gap=6)
        b.gap(4)
        b.segmented("tab", [(k, iface_(l)) for k, l in TABS], self.active_tab, width=b.inner)
        b.gap(4)
        sub_txt = (
            SUBTITLE_TWIST if self.active_tab == "twist_corrective"
            else (wt_tab.SUBTITLE_TRANSFER if self.active_tab == "weight_transfer" else SUBTITLE_BIND)
        )
        b.paragraph(iface_(sub_txt), 11.5, kit.MUTED, leading=1.2)
        b.gap(4)
        if self.error:
            b.notice(ERROR_KIND, self.error)
            b.gap(4)
        elif self.status:
            kind, title, body = self.status
            b.notice(kind, title, body)
            b.gap(4)

        if self.active_tab == "twist_corrective":
            self._build_twist_corrective(b, snap, has_arm, has_both)
        elif self.active_tab == "weight_transfer":
            wt_tab.build_transfer_tab(self, b, snap)
        else:
            self._build_bind_tab(b, snap, has_both)

        b.gap(4)
        b.rule()
        b.gap(4)
        b.buttons([("done", None, iface_(DONE), "secondary", True)], align="right", size=12.5, height=26)
        b.collapse_button("collapse", False)
        b.close_button("done")
        return b

    def _choice(self, b, key, choices, current):
        b.choice(key, [(k, iface_(l)) for k, l in choices], current, "choice_open",
                 open=lambda k=key: not self.fold.folded and self.open_choice == k, close_action="choice_close")

    def _build_bind_tab(self, b, snap, has_both):
        b.paragraph(iface_(RES_LABEL), 11.5, kit.MUTED, leading=1.2)
        b.gap(2)
        self._choice(b, "voxel_res", RES_CHOICES, self.voxel_res)
        b.gap(3)
        b.paragraph(iface_(BIND_MODE_LABEL), 11.5, kit.MUTED, leading=1.2)
        b.gap(2)
        self._choice(b, "bind_mode", BIND_MODES, self.bind_mode)
        b.gap(3)
        b.slider("slider", "falloff", iface_("Heat Diffusion Falloff"), self.falloff, 1.0, 10.0, unit="")
        b.gap(2)
        b.slider("slider", "max_influences", iface_("Max Bone Influences"), self.max_influences, 1, 8, unit="")
        b.gap(2)
        b.slider("slider", "cache_step", iface_("Cache Frame Step"), self.cache_step, 1, 4, unit=" f")
        b.gap(2)
        b.toggle("toggle_bg_cache", None, iface_("Background Timeline Caching"), self.bg_cache)
        b.gap(4)
        b.progress_bar(iface_("Playback Cache Warmup"), snap.cache_fraction)
        b.gap(5)
        b.buttons([
            ("voxel_bind", None, iface_(BIND_BTN), "primary", has_both),
            ("init_bake", None, iface_(INIT_BTN), "secondary", bool(snap.mesh_name)),
        ], align="left", size=12.5, height=27)
        b.gap(4)
        b.buttons([
            ("mirror_x", None, iface_(MIRROR_BTN), "secondary", bool(snap.mesh_name)),
            ("warm_cache", None, iface_(CACHE_BTN), "secondary", True),
        ], align="left", size=12.5, height=27)

    def _remove_summary(self, snap):
        if self.tc_remove_scope == "TWIST":
            return plural_(snap.twist_bone_count, "{count} twist bone", "{count} twist bones")
        if self.tc_remove_scope == "CORRECTIVES":
            return plural_(snap.corrective_bone_count, "{count} corrective bone", "{count} corrective bones")
        parts = []
        if snap.twist_bone_count > 0:
            parts.append(plural_(snap.twist_bone_count, "{count} twist bone", "{count} twist bones"))
        if snap.corrective_bone_count > 0:
            parts.append(plural_(snap.corrective_bone_count, "{count} corrective bone", "{count} corrective bones"))
        return join(parts, ", ") if parts else iface_("all tagged bones")

    def _build_twist_corrective(self, b, snap, has_arm, has_both):
        has_tc = (snap.twist_bone_count > 0) or (snap.corrective_bone_count > 0)
        can_ramp = has_both and (snap.twist_bone_count > 0 or snap.existing_chain_count > 0)
        can_bake = has_arm and (snap.has_action or has_tc)

        # Section 1: Twist Chains
        b.rule(); b.gap(4)
        b.paragraph(iface_(TC_LIMB_LABEL), 11.5, kit.MUTED, leading=1.2); b.gap(2)
        self._choice(b, "tc_limb", TC_LIMB_CHOICES, self.tc_limb)
        b.gap(3)
        b.slider("slider", "twist_count", iface_("Twist Segments (N)"), self.twist_count, 2, 6, unit="")
        b.gap(4)
        b.buttons([
            ("tc_build_twist", None, iface_(TC_BUILD_BTN), "primary", has_arm),
            ("tc_smooth_ramp", None, iface_(TC_RAMP_BTN), "secondary", can_ramp),
        ], align="left", size=12.5, height=26)
        b.gap(3)
        b.disclosure("toggle_tc_opts", iface_(TC_OPTS_SECTION), self.tc_opts_open, size=12.0)
        if self.tc_opts_open:
            b.gap(3)
            b.paragraph(iface_(TC_MODE_LABEL), 11.0, kit.MUTED, leading=1.2); b.gap(1)
            self._choice(b, "tc_mode", TC_MODE_CHOICES, self.tc_mode)
            b.gap(2)
            b.paragraph(iface_(TC_BASIS_LABEL), 11.0, kit.MUTED, leading=1.2); b.gap(1)
            self._choice(b, "tc_basis", TC_BASIS_CHOICES, self.tc_basis)
            b.gap(2)
            b.paragraph(iface_(TC_NAMING_LABEL), 11.0, kit.MUTED, leading=1.2); b.gap(1)
            self._choice(b, "tc_naming", TC_NAMING_CHOICES, self.tc_naming)
            b.gap(2)
            b.slider("slider", "tc_design_twist", iface_("Design Twist Angle"), self.tc_design_twist, 30, 150, unit="\u00b0")
            b.gap(2)
            b.slider("slider", "max_influences", iface_("Max Bone Influences"), self.max_influences, 1, 8, unit="")
            b.gap(2)
            b.toggle("toggle_tc_adopt", None, iface_(TC_ADOPT_TOGGLE), self.tc_adopt_existing)
            b.toggle("toggle_tc_ring_snap", None, iface_(TC_RING_SNAP_TOGGLE), self.tc_ring_snap)

        # Section 2: Corrective Bones (tucked while Remove confirmation is armed so confirm stays visible without scrolling)
        b.gap(4); b.rule(); b.gap(3)
        b.disclosure("toggle_tc_corr", iface_(TC_CORR_SECTION), self.tc_corr_open and not self.confirm_remove, size=12.0)
        if self.tc_corr_open and not self.confirm_remove:
            b.gap(3)
            self._choice(b, "tc_preset", TC_PRESET_CHOICES, self.tc_preset)
            b.gap(3)
            b.slider("slider", "corr_strength", iface_("Corrective Strength"), self.corr_strength, 0.2, 2.0, unit="")
            b.gap(4)
            b.buttons([("tc_build_correctives", None, iface_(TC_CORR_BTN), "primary", has_arm)],
                      align="left", size=12.5, height=26)

        # Section 3: Verify, Bake & Teardown
        b.gap(4); b.rule(); b.gap(4)
        util_row = [
            ("tc_diagnose", None, iface_(TC_INSPECT_BTN), "secondary", has_arm),
            ("tc_validate", None, iface_(TC_VAL_BTN), "secondary", has_both),
            ("tc_bake", None, iface_(TC_BAKE_BTN), "secondary", can_bake),
        ]
        if has_tc:
            util_row.append(("tc_remove", None, iface_(TC_REMOVE_BTN), "ghost", True))
        b.buttons(util_row, align="left", size=12.0, height=26)

        if self.confirm_remove and has_tc:
            b.gap(4)
            b.paragraph(iface_(TC_REMOVE_SCOPE_LABEL), 11.0, kit.MUTED, leading=1.2); b.gap(1)
            self._choice(b, "tc_remove_scope", TC_REMOVE_SCOPE_CHOICES, self.tc_remove_scope)
            b.gap(3)
            scope_lbl = iface_(dict(TC_REMOVE_SCOPE_CHOICES).get(self.tc_remove_scope, self.tc_remove_scope))
            b.notice(
                WARN_KIND,
                iface_(TC_REMOVE_CONFIRM_TITLE, scope=scope_lbl),
                iface_(TC_REMOVE_CONFIRM_BODY, summary=self._remove_summary(snap)),
                actions=[
                    ("tc_remove_confirm", None, iface_(TC_REMOVE_CONFIRM_BTN), "destructive"),
                    ("tc_remove_cancel", None, iface_(TC_CANCEL_BTN), "secondary"),
                ],
            )

    def _collect_params(self):
        return {
            "falloff": float(self.falloff),
            "bind_mode": self.bind_mode,
            "max_influences": int(self.max_influences),
            "cache_step": int(self.cache_step),
            "bg_cache": self.bg_cache,
            "tc_limb": self.tc_limb,
            "tc_mode": self.tc_mode,
            "tc_basis": self.tc_basis,
            "tc_naming": self.tc_naming,
            "tc_adopt_existing": self.tc_adopt_existing,
            "tc_ring_snap": self.tc_ring_snap,
            "tc_design_twist": int(self.tc_design_twist),
            "tc_preset": self.tc_preset,
            "tc_remove_scope": self.tc_remove_scope,
            "twist_count": int(self.twist_count),
            "corr_strength": float(self.corr_strength),
            **wt_tab.collect_transfer_params(self),
        }

    def act(self, action, value, host):
        if action in ("collapse", "expand"):
            self.open_choice = None
            self.confirm_remove = False
            self.fold.toggle()
            SESSION["collapsed"] = self.fold.folded
        elif action == "tab":
            if value in ("bind", "weight_transfer", "twist_corrective"):
                self.active_tab = value
            self.open_choice, self.confirm_remove = None, False
        elif action == "tab_bind":
            self.active_tab, self.open_choice, self.confirm_remove = "bind", None, False
        elif action == "tab_twist":
            self.active_tab, self.open_choice, self.confirm_remove = "twist_corrective", None, False
        elif action == "choice_open":
            self.open_choice = None if self.open_choice == value else value
        elif action == "choice_close":
            self.open_choice = None
        elif self.open_choice is not None and action in ("done", "close", "dismiss"):
            self.open_choice = None
        elif action == "tc_remove_cancel":
            self.confirm_remove = False
            self.open_choice = None
        elif action in ("done", "close", "dismiss"):
            self.confirm_remove = False
            host.close("done")
            return
        elif action == "toggle_tc_opts":
            self.tc_opts_open = not self.tc_opts_open
            self.open_choice, self.confirm_remove = None, False
        elif action == "toggle_tc_corr":
            self.tc_corr_open = not self.tc_corr_open
            self.open_choice, self.confirm_remove = None, False
        elif action in ("voxel_res", "bind_mode", "tc_limb", "tc_mode", "tc_basis", "tc_naming", "tc_preset"):
            setattr(self, action, value)
            self.open_choice, self.confirm_remove = None, False
        elif action == "tc_remove_scope":
            # Changing remove scope inside the armed confirm panel keeps confirmation open with updated live counts!
            self.tc_remove_scope, self.open_choice = value, None
        elif action in ("toggle_bg_cache", "toggle_tc_adopt", "toggle_tc_ring_snap"):
            attr = {"toggle_bg_cache": "bg_cache", "toggle_tc_adopt": "tc_adopt_existing",
                    "toggle_tc_ring_snap": "tc_ring_snap"}[action]
            setattr(self, attr, not getattr(self, attr))
            self.confirm_remove = False
        elif wt_tab.handle_transfer_action(self, action, value):
            pass
        elif ctrl.step_slider(self, action, value, SLIDER_SPECS):
            self.confirm_remove = False
        elif action in self.scene_actions:
            self.open_choice = None
            if action == "tc_remove" and not self.confirm_remove:
                self.confirm_remove = True
                self.error = ""
                self._version += 1
                host.redraw()
                return
            self.confirm_remove = False
            run_action = "tc_remove" if action == "tc_remove_confirm" else action
            ok, kind, title, body = self.source.apply(
                run_action, int(self.voxel_res), host, params=self._collect_params(),
            )
            if ok:
                self.status, self.error = ((kind, title, body), "")
            else:
                self.error, self.status = title, None
        self._version += 1
        host.redraw()
