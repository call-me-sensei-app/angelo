# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""3DGS & Animated Splat Rig tab section for ``GameDevCard`` (NO_NUMPY_OK, no bpy)."""

from ... import card_kit as kit
from ...ui_text import iface_, n_

TAB_GSPLAT = n_("3DGS")
SECTION_TITLE = n_("Animated Mesh-to-3DGS & Splat Rig")
SECTION_HINT = n_("Convert animated meshes to sharp 3DGS or bind captured scans to rigged meshes.")
PRESET_LABEL = n_("Splat Budget Presets")
SAMPLING_LABEL = n_("Density Sampling Mode")
SCALE_MODE_LABEL = n_("Joint Bend / Stretch Mode")
EXPORT_TITLE = n_("4DGS Sequence Export")
EXPORT_FMT_LABEL = n_("Sequence Format")
GS_OUTPUT_LABEL = n_("4DGS Output Folder")
GS_OUTPUT_PH = n_("Project Exports/4DGS folder")
CHIP_SPLAT = n_("3DGS: {name} ({count:,})")
CHIP_RIGGED = n_("Bound -> {mesh}")
CHIP_TOPO_WARN = n_("Topology Mismatch!")
CHIP_HEATMAP_ON = n_("Heatmap ON")
CHIP_UV_TEX = n_("UV ({n} tex)")
CHIP_UV_ONLY = n_("UV Ready")
CHIP_SH_DEG = n_("SH L{deg}")
CHIP_SELECT_HINT = n_("Select a Mesh or 3DGS cloud")

SPLAT_PRESETS = (
    ("12000", "12K"),
    ("35000", "35K"),
    ("65000", "65K"),
    ("120000", "120K"),
)
SAMPLING_CHOICES = (
    ("ADAPTIVE", n_("Adaptive (Texture + Curvature)")),
    ("UNIFORM", n_("Uniform Surface")),
    ("CURVATURE_ONLY", n_("Curvature & Silhouettes")),
    ("TEXTURE_ONLY", n_("Texture Detail Only")),
)
SCALE_MODE_CHOICES = (
    ("ANISOTROPIC", n_("Anisotropic (Elbow-Safe)")),
    ("ISOTROPIC", n_("Isotropic Area")),
    ("RIGID", n_("Rigid Triangle Follow")),
)
EXPORT_FMT_CHOICES = (
    ("SPZ_V2", n_("SPZ v2 (~7x Smaller)")),
    ("PLY", n_("Standard 3DGS PLY")),
)

GSPLAT_SLIDER_SPECS = {
    "gs_target_splats": ("gs_target_splats", 2000, 250000, 2000),
    "gs_silhouette": ("gs_silhouette", 0.0, 1.0, 0.05),
    "gs_keep_ratio": ("gs_keep_ratio", 0.15, 0.90, 0.05),
    "gs_scale_mult": ("gs_scale_mult", 0.25, 2.50, 0.05),
    "gs_opacity_mult": ("gs_opacity_mult", 0.10, 2.00, 0.05),
    "gs_frame_start": ("gs_frame_start", 0, 10000, 1),
    "gs_frame_end": ("gs_frame_end", 1, 10000, 1),
}

CHIP_DONE, CHIP_WARN = "done", "needs_you"  # i18n: status kinds


def _est_sequence_mb(splat_count, n_frames, fmt, sh_deg=0):
    if splat_count <= 0 or n_frames <= 0:
        return 0.0
    sh_b = {0: 0, 1: 3, 2: 8, 3: 15}.get(int(sh_deg or 0), 0)
    if str(fmt).upper() == "SPZ_V2":
        raw_per_pt = 19 + sh_b * 3
        est_bytes = splat_count * raw_per_pt * 0.45 * n_frames
    else:
        raw_per_pt = 56 + sh_b * 12
        est_bytes = splat_count * raw_per_pt * n_frames
    return round(est_bytes / (1024.0 * 1024.0), 1)


def build_gsplat_tab(card, b, snap):
    """Render the Animated Mesh-to-3DGS & Triangle-Bound Splat controls inside ``GameDevCard``."""
    has_mesh = bool(snap.mesh_name)
    has_splat = bool(snap.splat_name)
    has_rig = bool(getattr(snap, "splat_has_rig", False) or snap.splat_bound_mesh)
    heatmap_on = bool(getattr(snap, "splat_heatmap_on", False))
    topo_ok = bool(getattr(snap, "splat_topology_ok", True))
    sh_deg = int(getattr(snap, "splat_sh_degree", 0) or 0)

    b.paragraph(iface_(SECTION_TITLE), 12.5, kit.TEXT, leading=1.2)
    b.gap(2)
    b.paragraph(iface_(SECTION_HINT), 11.0, kit.MUTED, leading=1.2)
    b.gap(4)

    chips = []
    if has_rig and snap.splat_bound_mesh:
        chips.append((CHIP_DONE if topo_ok else CHIP_WARN, iface_(CHIP_RIGGED, mesh=snap.splat_bound_mesh)))
    if has_rig and not topo_ok:
        chips.append((CHIP_WARN, iface_(CHIP_TOPO_WARN)))
    if heatmap_on:
        chips.append((CHIP_WARN, iface_(CHIP_HEATMAP_ON)))
    if has_splat and sh_deg > 0:
        chips.append((CHIP_DONE, iface_(CHIP_SH_DEG, deg=sh_deg)))
    if has_mesh and getattr(snap, "mesh_has_uv", False):
        ntex = int(getattr(snap, "mesh_tex_count", 0) or 0)
        chips.append((CHIP_DONE, iface_(CHIP_UV_TEX, n=ntex) if ntex > 0 else iface_(CHIP_UV_ONLY)))
    if chips:
        b.chips(chips)
        b.gap(4)

    # 1. Creation & Adaptive Sampling
    b.paragraph(iface_(PRESET_LABEL), 11.0, kit.MUTED, leading=1.2)
    b.gap(2)
    cur_preset = str(int(card.gs_target_splats)) if str(int(card.gs_target_splats)) in {k for k, _ in SPLAT_PRESETS} else ""
    b.segmented("gs_preset", list(SPLAT_PRESETS), cur_preset, width=b.inner)
    b.gap(3)
    b.paragraph(iface_(SAMPLING_LABEL), 11.0, kit.MUTED, leading=1.2)
    b.gap(2)
    b.choice(
        "gs_sampling",
        [(k, iface_(lbl)) for k, lbl in SAMPLING_CHOICES],
        card.gs_sampling,
        "choice_open",
        open=lambda: not card.fold.folded and card.tab == "GSPLAT" and card.open_choice == "gs_sampling",
        close_action="choice_close",
    )
    b.gap(3)
    b.slider("slider", "gs_target_splats", iface_("Target Splats"), card.gs_target_splats, 2000, 250000, unit="")
    b.gap(2)
    b.slider("slider", "gs_silhouette", iface_("Silhouette Sharpness"), card.gs_silhouette, 0.0, 1.0, unit="")
    b.gap(2)
    b.toggle("toggle_gs_rig", None, iface_("Live Triangle Rig (C++ Zero-Python)"), card.gs_attach_rig)
    b.gap(2)
    b.toggle("toggle_gs_relight", None, iface_("PGSR Principled BSDF Relighting"), card.gs_relight)
    b.gap(2)
    b.toggle("toggle_gs_hide_src", None, iface_("Hide Source Mesh After Convert"), card.gs_hide_source)
    b.gap(4)
    b.buttons([
        ("gs_mesh_to_anim", None, iface_("Mesh -> 3DGS"), "primary", has_mesh),
        ("gs_bind_captured", None, iface_("Bind to Mesh"), "secondary", has_splat and has_mesh),
    ], align="left", height=28)

    # 2. Live Rig Tuning, Heatmap & Detail-Preserving Optimization
    b.gap(5)
    b.rule()
    b.gap(4)
    b.paragraph(iface_(SCALE_MODE_LABEL), 11.0, kit.MUTED, leading=1.2)
    b.gap(2)
    b.choice(
        "gs_scale_mode",
        [(k, iface_(lbl)) for k, lbl in SCALE_MODE_CHOICES],
        card.gs_scale_mode,
        "choice_open",
        open=lambda: not card.fold.folded and card.tab == "GSPLAT" and card.open_choice == "gs_scale_mode",
        close_action="choice_close",
    )
    b.gap(3)
    if has_rig:
        b.slider("slider", "gs_scale_mult", iface_("Live Splat Scale"), card.gs_scale_mult, 0.25, 2.50, unit="x")
        b.gap(2)
        b.slider("slider", "gs_opacity_mult", iface_("Live Opacity"), card.gs_opacity_mult, 0.10, 2.00, unit="x")
        b.gap(2)
    b.slider("slider", "gs_keep_ratio", iface_("Optimize Keep Ratio"), card.gs_keep_ratio, 0.15, 0.90, unit="")
    b.gap(4)
    hm_lbl = iface_("Heatmap: Off") if heatmap_on else iface_("Heatmap: On")
    opt_pct = int(round(float(card.gs_keep_ratio) * 100.0))
    b.buttons([
        ("gs_heatmap", None, hm_lbl, "secondary", has_splat),
        ("gs_optimize", None, iface_("Optimize ({pct}%)", pct=opt_pct), "secondary", has_splat),
    ], align="left", height=28)
    b.gap(4)
    rm_lbl = iface_("Confirm Remove?") if card.gs_confirm_remove else iface_("Remove Cloud")
    rm_style = "primary" if card.gs_confirm_remove else "secondary"
    b.buttons([
        ("gs_unbind", None, iface_("Bake / Unbind"), "secondary", has_rig),
        ("gs_remove", None, rm_lbl, rm_style, has_splat),
    ], align="left", height=28)

    # 3. Dedicated 4DGS Sequence Export
    b.gap(5)
    b.rule()
    b.gap(4)
    nf = max(1, int(card.gs_frame_end) - int(card.gs_frame_start) + 1)
    est_mb = _est_sequence_mb(snap.splat_count, nf, card.gs_export_fmt, sh_deg=sh_deg)
    exp_hdr = (
        iface_("{title} (~{mb} MB / {nf}f)", title=iface_(EXPORT_TITLE), mb=est_mb, nf=nf)
        if has_splat else iface_(EXPORT_TITLE)
    )
    b.paragraph(exp_hdr, 11.5, kit.TEXT, leading=1.2)
    b.gap(2)
    b.paragraph(iface_(EXPORT_FMT_LABEL), 11.0, kit.MUTED, leading=1.2)
    b.gap(2)
    b.choice(
        "gs_export_fmt",
        [(k, iface_(lbl)) for k, lbl in EXPORT_FMT_CHOICES],
        card.gs_export_fmt,
        "choice_open",
        open=lambda: not card.fold.folded and card.tab == "GSPLAT" and card.open_choice == "gs_export_fmt",
        close_action="choice_close",
    )
    b.gap(3)
    b.text_field("field", "gs_output", card.gs_output_field, placeholder=iface_(GS_OUTPUT_PH),
                 label=iface_(GS_OUTPUT_LABEL))
    b.gap(3)
    b.slider("slider", "gs_frame_start", iface_("Start Frame"), card.gs_frame_start, 0, max(250, int(card.gs_frame_end)), unit=" f")
    b.gap(2)
    b.slider("slider", "gs_frame_end", iface_("End Frame"), card.gs_frame_end, max(1, int(card.gs_frame_start)), max(250, int(card.gs_frame_end) + 60), unit=" f")
    b.gap(2)
    b.toggle("toggle_gs_overwrite", None, iface_("Overwrite Existing Sequence"), card.gs_overwrite)
    b.gap(4)
    b.buttons([
        ("gs_export_4dgs", None, iface_("Export 4DGS"), "secondary", has_splat),
        ("done", None, iface_("Done"), "secondary", True),
    ], align="left", height=28)
