# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Profile-Free Clothing Refit corner card (``card_host``): non-modal card over the 3D view.

Auto-detects the target avatar body mesh, garment mesh, and armature from live selection, exposes
profile-free alignment + XPBD cloth collision controls, 1-click original-shape restore, multi-pose
movement-clipping scan & repair (with selectable pose battery & weight transfer mode inside Refit
Options), and Shape Key / avatar toggle export. Imports NO ``bpy`` and NO ``numpy``.
"""

from dataclasses import dataclass

from . import card_fold, card_keep_clear as keep, card_kit as kit
from .cloth_fabric_library import FABRIC_UI_CHOICES
from .cloth_refit_spec import FIT_PRESET_CLEARANCE_MM
from .ui_text import iface_, is_rtl, join, language, n_

KIND = "cloth_refit"
WIDTH = 420

TITLE = n_("Clothing Refit")
SELECT_HINT = n_("Select an avatar body mesh and a garment mesh in the 3D view.")
SELECT_SECOND = n_("Selected: {name} — Shift-select the second mesh (body or garment).")
BODY_LABEL = n_("Body: {name}")
GARMENT_LABEL = n_("Garment: {name}")
RIG_LABEL = n_("Rig: {name}")
UNRIGGED_NOTE = n_("No armature on {body} — rest-pose fit and static clipping check only")
MULTI_SELECTED_NOTE = n_("Refit Garment fits {garment}; Fit Stacked Layers drapes all {count} selected garments.")
SWAP_ROLES = n_("Swap Body / Garment")
RESTORE_ORIG = n_("Restore Original")

PLACEMENT_LABEL = n_("Placement")
FIT_LABEL = n_("Fit Clearance")
FIT_CAPTION = n_("Clearance: {mm:.1f} mm")
FABRIC_LABEL = n_("Fabric Material")
WEIGHT_MODE_LABEL = n_("Weight Transfer")
INPAINT_MODE_LABEL = n_("Inpaint Mode")
ANATOMY_GUARD_LABEL = n_("Anatomy Guard")
POSE_BATTERY_LABEL = n_("Pose Battery")
REFIT_OPTIONS = n_("Refit Options")
MATCH_POSE_LABEL = n_("Match A/T rest pose")
TRANSFER_WEIGHTS_LABEL = n_("Transfer skin weights (4-bone)")
REQUIRES_ARMATURE = n_("Requires an armature on the body")
RIGID_TRIM_LABEL = n_("Keep buttons & trim rigid")
SPRING_HEM_LABEL = n_("Tag loose hems for spring physics")
REFIT_GARMENT = n_("Refit Garment")
TRANSFER_WEIGHTS_ONLY = n_("Transfer Weights")
REFIT_MULTILAYER = n_("Fit Stacked Layers ({count})")

CLIPPING_SECTION = n_("Movement Clipping")
REPAIR_METHOD_LABEL = n_("Repair Method")
SCAN_POSES = n_("Scan Poses")
CHECK_REST = n_("Check Rest Clipping")
REPAIR_CLIPPING = n_("Repair Clipping")

EXPORT_SECTION = n_("Export & Avatar Toggle")
EXPORT_FORMAT_LABEL = n_("Export Format")
SYNC_KEYS_LABEL = n_("Sync body shape keys")
MASK_BODY_LABEL = n_("Mask covered body skin")
CREATE_EXPORT = n_("Create Export Setup")
DONE = n_("Done")

ALIGN_CHOICES = (
    ("AUTO", n_("Auto-Fit")),
    ("NONE", n_("Keep Placement")),
)
FIT_CHOICES = (
    ("SNUG", n_("Snug")),
    ("STANDARD", n_("Standard")),
    ("LOOSE", n_("Loose")),
)
FABRIC_CHOICES = (("AUTO", n_("Auto (Saved Fabric or Fit)")),) + FABRIC_UI_CHOICES
WEIGHT_MODE_CHOICES = (
    ("ROBUST_INPAINT", n_("Robust Inpaint (Recommended)")),
    ("GEODESIC", n_("Geodesic (Anti-Leak)")),
    ("SURFACE", n_("Surface Proximity")),
)
INPAINT_MODE_CHOICES = (
    ("POINT", n_("Cross-Shell / Double-Wall")),
    ("SURFACE", n_("Surface Only")),
)
ANATOMY_GUARD_CHOICES = (
    ("AUTO", n_("Auto (Humanoid)")),
    ("ON", n_("On (Strict)")),
    ("OFF", n_("Off (All Meshes)")),
)
POSE_CHOICES = (
    ("STANDARD", n_("Standard (5 Poses)")),
    ("UPPER_BODY", n_("Upper Body")),
    ("LOWER_BODY", n_("Lower Body")),
    ("FULL", n_("Full (7 Poses)")),
    ("EXTENDED", n_("Extended (11 Poses)")),
)
FIX_CHOICES = (
    ("HYBRID", n_("Hybrid (Push + Corrective)")),
    ("REST_PUSH", n_("Push Cloth Outward")),
    ("CORRECTIVE_KEYS", n_("Corrective Shape Keys")),
    ("BODY_MASK", n_("Body Mask Only")),
)
EXPORT_CHOICES = (
    ("BOTH", n_("Shape Key + Avatar Toggle")),
    ("SHAPE_KEY", n_("Refit Shape Key")),
    ("ORIGINAL_KEY", n_("Apply to Base + Original Key")),
    ("TOGGLE", n_("Avatar Toggle Only")),
)

INFO_KIND, WARN_KIND, ERROR_KIND, SUCCESS_KIND = "info", "warn", "error", "success"  # i18n: ui_kit_status notice kinds

SESSION = {"collapsed": None, "anchor": None}


def place_at(builder, region_w, region_h, anchor):
    """Place the card where dragged, clamped inside the viewport if the region resizes."""
    s, width, height, margin = builder.s, builder.width, builder.height(), 8 * builder.s
    x = min(max(anchor[0], margin), max(region_w - width - margin, margin))
    top = min(max(region_h - anchor[1], min(height + margin, region_h - 10 * s)), region_h - margin)
    return builder.place(x, top, False, (region_w, region_h))


@dataclass(frozen=True)
class Snapshot:
    """Live selection & armature state displayed by the Clothing Refit corner card."""

    body_name: str = ""
    garment_name: str = ""
    armature_name: str = ""
    garment_verts: int = 0
    selected_count: int = 0
    single_name: str = ""
    clipping_summary: str = ""
    keep_clear: tuple = keep.NOTHING
    has_original: bool = False

    @property
    def ready(self):
        return bool(self.body_name and self.garment_name and self.body_name != self.garment_name)


class ClothRefitCard(kit.BaseCard):
    kind, modal, priority, cancel_action, outside_dismisses = KIND, False, 30, "done", False
    drag_action = "move"
    scene_actions = frozenset({
        "refit", "refit_multilayer", "transfer_weights_only", "restore_original",
        "fix_clipping", "export", "fabric_physics",
    })

    def __init__(self, source):
        self.source = source
        self.align_mode = "AUTO"
        self.fit_preset = "STANDARD"
        self.fabric_preset = "AUTO"
        self.weight_transfer_mode = "ROBUST_INPAINT"
        self.inpaint_mode = "POINT"
        self.anatomy_guard = "AUTO"
        self.pose_profile = "STANDARD"
        self.match_rest_pose = True
        self.transfer_weights = True
        self.preserve_rigid_islands = True
        self.tag_spring_chains = False
        self.fix_mode = "HYBRID"
        self.export_mode = "BOTH"
        self.sync_body_shape_keys = True
        self.mask_covered_body = True
        self.refit_opts_open = False
        self.export_open = False
        self.open_choice = None
        self.status = None
        self.error = ""
        self._version = 0
        self.fold = card_fold.Fold(SESSION["collapsed"])
        self.screen = keep.NOTHING
        self.region_h = 0

    def drag(self, x, top):
        """Record dragged top-left anchor in region pixels (distance from top) for this session."""
        SESSION["anchor"] = (x, self.region_h - top)

    def undrag(self):
        """Return card to automatic corner placement when moved to another viewport area."""
        SESSION["anchor"] = None

    def version(self):
        state = self.source.snapshot()
        self.screen = state.keep_clear
        return (
            state.body_name, state.garment_name, state.armature_name, state.garment_verts,
            state.selected_count, state.single_name, state.clipping_summary, state.keep_clear, state.has_original,
            self.align_mode, self.fit_preset, self.fabric_preset, self.weight_transfer_mode,
            self.inpaint_mode, self.anatomy_guard, self.pose_profile,
            self.match_rest_pose, self.transfer_weights, self.preserve_rigid_islands, self.tag_spring_chains,
            self.fix_mode, self.export_mode, self.sync_body_shape_keys, self.mask_covered_body,
            self.refit_opts_open, self.export_open, self.open_choice,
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
        if state.ready:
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

    def _build_targets(self, b, state, rigged):
        if not state.ready:
            if state.single_name:
                b.notice(INFO_KIND, iface_(SELECT_SECOND, name=state.single_name))
            else:
                b.notice(INFO_KIND, iface_(SELECT_HINT))
            return
        body_parts = [iface_(BODY_LABEL, name=state.body_name)]
        if rigged:
            body_parts.append(iface_(RIG_LABEL, name=state.armature_name))
        b.paragraph(join(body_parts, card_fold.SEPARATOR), 12.5, kit.TEXT, leading=1.35)
        b.paragraph(iface_(GARMENT_LABEL, name=state.garment_name), 12.5, kit.TEXT, leading=1.35)
        if not rigged:
            b.paragraph(iface_(UNRIGGED_NOTE, body=state.body_name), 11.5, kit.MUTED, leading=1.35)
        if state.selected_count > 2:
            b.paragraph(
                iface_(MULTI_SELECTED_NOTE, garment=state.garment_name, count=state.selected_count - 1),
                11.5, kit.MUTED, leading=1.3,
            )
        b.gap(3)
        row_btns = [("swap_roles", None, iface_(SWAP_ROLES), "secondary", True)]
        if state.has_original:
            row_btns.append(("restore_original", None, iface_(RESTORE_ORIG), "secondary", True))
        b.buttons(row_btns, align="left", size=12.0, height=28)

    def _build(self, view, scale, region_w, ui, state, folded=False):
        b = kit.Builder(view, scale, min(WIDTH * scale, region_w - 40 * scale), ui, padding=16)
        if folded:
            return self._folded(b, state)

        rigged = bool(state.armature_name)
        top = b.y
        b.icon("cloth_refit", b.pad, b.y, 34)
        text_x = b.pad + 44 * b.s
        room = b.width - text_x - b.pad - 2 * 28 * b.s
        b.paragraph(iface_(TITLE), 16.5, kit.TEXT, x=text_x, width=room, leading=1.25)
        b.header_bottom = max(b.y, top + 34 * b.s)
        b.title_handle(self.drag_action, b.header_bottom, click=None)
        b.y = b.header_bottom + 5 * b.s

        if self.error:
            b.notice(ERROR_KIND, self.error)
            b.gap(5)
        elif self.status:
            kind, title, body = self.status
            b.notice(kind, title, body)
            b.gap(5)

        self._build_targets(b, state, rigged)
        b.gap(4)
        b.rule()
        b.gap(4)

        _picker_label(b, PLACEMENT_LABEL)
        self._choice(b, "align_mode", ALIGN_CHOICES, self.align_mode)
        b.gap(4)
        _picker_label(b, FIT_LABEL)
        self._choice(b, "fit_preset", FIT_CHOICES, self.fit_preset)
        b.gap(2)
        b.paragraph(
            iface_(FIT_CAPTION, mm=float(FIT_PRESET_CLEARANCE_MM.get(self.fit_preset, 3.5))),
            11.5, kit.MUTED, leading=1.2,
        )
        b.gap(2)
        b.disclosure("toggle_refit_opts", iface_(REFIT_OPTIONS), self.refit_opts_open, size=12.5)
        if self.refit_opts_open:
            b.gap(4)
            _picker_label(b, FABRIC_LABEL)
            self._choice(b, "fabric_preset", FABRIC_CHOICES, self.fabric_preset)
            b.buttons([("fabric_physics", None, iface_("Fabric Physics"), "secondary", state.ready)], height=28)
            b.gap(4)
            _picker_label(b, WEIGHT_MODE_LABEL)
            self._choice(b, "weight_transfer_mode", WEIGHT_MODE_CHOICES, self.weight_transfer_mode, enabled=rigged)
            if rigged and self.weight_transfer_mode == "ROBUST_INPAINT":
                b.gap(3)
                _picker_label(b, INPAINT_MODE_LABEL)
                self._choice(b, "inpaint_mode", INPAINT_MODE_CHOICES, self.inpaint_mode)
                b.gap(3)
                _picker_label(b, ANATOMY_GUARD_LABEL)
                self._choice(b, "anatomy_guard", ANATOMY_GUARD_CHOICES, self.anatomy_guard)
            if rigged:
                b.gap(4)
                _picker_label(b, POSE_BATTERY_LABEL)
                self._choice(b, "pose_profile", POSE_CHOICES, self.pose_profile)
            b.gap(4)
            b.toggle("match_rest_pose", None, iface_(MATCH_POSE_LABEL), self.match_rest_pose)
            b.gap(3)
            b.toggle(
                "transfer_weights", None, iface_(TRANSFER_WEIGHTS_LABEL),
                self.transfer_weights and rigged,
                caption="" if rigged else iface_(REQUIRES_ARMATURE),
                enabled=rigged,
            )
            b.gap(3)
            b.toggle("preserve_rigid_islands", None, iface_(RIGID_TRIM_LABEL), self.preserve_rigid_islands)
            b.gap(3)
            b.toggle("tag_spring_chains", None, iface_(SPRING_HEM_LABEL), self.tag_spring_chains)
            if state.selected_count >= 3 and rigged:
                b.gap(4)
                b.buttons([("transfer_weights_only", None, iface_(TRANSFER_WEIGHTS_ONLY), "secondary", state.ready)], height=28)
        b.gap(4)
        fit_btns = [("refit", None, iface_(REFIT_GARMENT), "primary", state.ready)]
        if state.selected_count >= 3:
            fit_btns.append((
                "refit_multilayer", None, iface_(REFIT_MULTILAYER, count=state.selected_count - 1),
                "secondary", state.ready,
            ))
        elif rigged:
            fit_btns.append(("transfer_weights_only", None, iface_(TRANSFER_WEIGHTS_ONLY), "secondary", state.ready))
        b.buttons(fit_btns, align="left", height=32)
        b.gap(4)
        b.rule()
        b.gap(4)

        _picker_label(b, REPAIR_METHOD_LABEL)
        fix_choices = FIX_CHOICES if rigged else tuple(c for c in FIX_CHOICES if c[0] != "CORRECTIVE_KEYS")
        eff_fix = self.fix_mode if (rigged or self.fix_mode != "CORRECTIVE_KEYS") else "REST_PUSH"
        self._choice(b, "fix_mode", fix_choices, eff_fix)
        b.gap(4)
        b.buttons([
            ("scan_clipping", None, iface_(SCAN_POSES if rigged else CHECK_REST), "secondary", state.ready),
            ("fix_clipping", None, iface_(REPAIR_CLIPPING), "secondary", state.ready),
        ], align="left", height=30)
        if state.clipping_summary:
            b.gap(3)
            b.paragraph(state.clipping_summary, 11.5, kit.MUTED, leading=1.25)
        b.gap(4)
        b.rule()
        b.gap(4)

        b.disclosure("toggle_export", iface_(EXPORT_SECTION), self.export_open, size=12.5)
        if self.export_open:
            b.gap(5)
            _picker_label(b, EXPORT_FORMAT_LABEL)
            self._choice(b, "export_mode", EXPORT_CHOICES, self.export_mode)
            b.gap(4)
            b.toggle("sync_body_shape_keys", None, iface_(SYNC_KEYS_LABEL), self.sync_body_shape_keys)
            b.gap(3)
            b.toggle("mask_covered_body", None, iface_(MASK_BODY_LABEL), self.mask_covered_body)
            b.gap(5)
            b.buttons([("export", None, iface_(CREATE_EXPORT), "secondary", state.ready)], align="left", height=32)

        b.gap(5)
        b.buttons([("done", None, iface_(DONE), "secondary", True)], height=30)
        b.collapse_button("collapse", False)
        b.close_button("done")
        return b

    def _options(self):
        return {
            "align_mode": self.align_mode,
            "fit_preset": self.fit_preset,
            "fabric_preset": self.fabric_preset,
            "weight_transfer_mode": self.weight_transfer_mode,
            "inpaint_mode": self.inpaint_mode,
            "anatomy_guard": self.anatomy_guard,
            "pose_profile": self.pose_profile,
            "match_rest_pose": self.match_rest_pose,
            "transfer_weights": self.transfer_weights,
            "preserve_rigid_islands": self.preserve_rigid_islands,
            "tag_spring_chains": self.tag_spring_chains,
            "fix_mode": self.fix_mode,
            "export_mode": self.export_mode,
            "sync_body_shape_keys": self.sync_body_shape_keys,
            "mask_covered_body": self.mask_covered_body,
        }

    def act(self, action, value, host):
        if action in ("collapse", "expand"):
            self.open_choice = None
            self.fold.toggle()
            SESSION["collapsed"] = self.fold.folded
            self._version += 1
            host.redraw()
            return
        if action == "toggle_refit_opts":
            self.refit_opts_open, self.open_choice = not self.refit_opts_open, None
            self._version += 1
            host.redraw()
            return
        if action == "toggle_export":
            self.export_open, self.open_choice = not self.export_open, None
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

        if action == "align_mode":
            self.align_mode, self.open_choice = value, None
        elif action == "fit_preset":
            self.fit_preset, self.open_choice = value, None
        elif action == "fabric_preset":
            self.fabric_preset, self.open_choice = value, None
        elif action == "weight_transfer_mode":
            self.weight_transfer_mode, self.open_choice = value, None
        elif action == "inpaint_mode":
            self.inpaint_mode, self.open_choice = value, None
        elif action == "anatomy_guard":
            self.anatomy_guard, self.open_choice = value, None
        elif action == "pose_profile":
            self.pose_profile, self.open_choice = value, None
        elif action == "fix_mode":
            self.fix_mode, self.open_choice = value, None
        elif action == "export_mode":
            self.export_mode, self.open_choice = value, None
        elif action == "match_rest_pose":
            self.match_rest_pose = not self.match_rest_pose
        elif action == "transfer_weights":
            self.transfer_weights = not self.transfer_weights
        elif action == "preserve_rigid_islands":
            self.preserve_rigid_islands = not self.preserve_rigid_islands
        elif action == "tag_spring_chains":
            self.tag_spring_chains = not self.tag_spring_chains
        elif action == "sync_body_shape_keys":
            self.sync_body_shape_keys = not self.sync_body_shape_keys
        elif action == "mask_covered_body":
            self.mask_covered_body = not self.mask_covered_body
        elif action == "swap_roles":
            self.open_choice = None
            self.error = ""
            if hasattr(self.source, "swap"):
                self.source.swap()
        elif action in self.scene_actions or action == "scan_clipping":
            self.open_choice = None
            self.error = ""
            reply = self.source.apply(action, self._options(), host)
            if len(reply) >= 4:
                ok, kind, title, body = reply[0], reply[1], reply[2], reply[3]
            elif len(reply) == 3:
                ok, kind, title, body = reply[0], reply[1], reply[2], ""
            else:
                ok, title = reply
                kind = INFO_KIND if action == "scan_clipping" else SUCCESS_KIND
                body = ""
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
