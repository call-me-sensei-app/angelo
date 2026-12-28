# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Tab layout builders & constants for Photo Peel / Paint Model / PBR Atlas tabs in Image to PBR card (NO_NUMPY_OK)."""

from .ui_text import iface_, n_

SURFACE_SWATCHES = (
    ("AUTO", n_("Auto"), (0.34, 0.72, 0.78, 1.0)),
    ("CERAMIC_TILE", n_("Tile"), (0.12, 0.48, 0.46, 1.0)),
    ("BRICK_STONE", n_("Brick"), (0.62, 0.30, 0.22, 1.0)),
    ("WOOD", n_("Wood"), (0.48, 0.30, 0.16, 1.0)),
    ("METAL", n_("Metal"), (0.62, 0.66, 0.70, 1.0)),
)

SURFACE_CHOICES = (
    ("AUTO", n_("Auto Detect")),
    ("CERAMIC_TILE", n_("Ceramic Tile & Glaze")),
    ("BRICK_STONE", n_("Brick, Masonry & Stone")),
    ("WOOD", n_("Wood & Planks")),
    ("FABRIC", n_("Fabric & Weave")),
    ("CONCRETE_PLASTER", n_("Concrete & Plaster")),
    ("METAL", n_("Metal & Patina")),
    ("LEATHER", n_("Leather & Hide")),
    ("ORGANIC", n_("Bark, Soil & Organic")),
)
SURFACE_LABELS = dict(SURFACE_CHOICES)

RES_CHOICES = (
    ("512", n_("512 px")),
    ("1024", n_("1K (1024 px)")),
    ("2048", n_("2K (2048 px)")),
    ("4096", n_("4K (4096 px)")),
    ("0", n_("Native Source")),
)

DISP_CHOICES = (
    ("DISPLACEMENT", n_("Disp")),
    ("POM", n_("POM")),
    ("BUMP_ONLY", n_("Normal")),
)

NORM_FMT_CHOICES = (
    ("OPENGL", n_("OpenGL (+Y)")),
    ("DIRECTX", n_("DirectX (-Y)")),
)

TAB_CHOICES = (
    ("PBR", n_("PBR")),
    ("PEEL", n_("Peel")),
    ("PAINT", n_("Paint")),
    ("ATLAS", n_("Atlas")),
)

SEAMLESS_MODE_CHOICES = (
    ("OFF", n_("Off")),
    ("STITCH", n_("Stitch")),
    ("STAMP", n_("Stamp")),
)

ASPECT_MODE_CHOICES = (
    ("AUTO", n_("Auto")),
    ("SQUARE", n_("Square")),
    ("SOURCE", n_("Source")),
)

PAINT_SCOPE_CHOICES = (
    ("ONE_SURFACE", n_("One Surface")),
    ("WHOLE_PART", n_("Whole Part")),
)

FIT_MODE_CHOICES = (
    ("AUTO", n_("Auto")),
    ("FILL", n_("Fill")),
    ("REPEAT", n_("Repeat")),
    ("MODEL_UV", n_("Model UV")),
)

TURN_CHOICES = (
    ("0", "0°"),
    ("90", "90°"),
    ("180", "180°"),
    ("270", "270°"),
)

ATLAS_RES_CHOICES = (
    ("512", n_("512")),
    ("1024", n_("1K")),
    ("2048", n_("2K")),
    ("4096", n_("4K")),
)

PEEL_SLIDERS = {
    "peel_repeats": ("peel_repeats", 0.1, 16.0, 0.25),
    "peel_world_scale": ("peel_world_scale", 0.1, 20.0, 0.25),
    "peel_crease": ("peel_crease", 5.0, 90.0, 5.0),
    "atlas_padding": ("atlas_padding", 0.0, 32.0, 2.0),
    "seamless_softness": ("seamless_softness", 0.0, 1.0, 0.05),
    "seamless_follow_detail": ("seamless_follow_detail", 0.0, 1.0, 0.05),
    "stamp_density": ("stamp_density", 0.0, 1.0, 0.05),
    "stamp_ragged": ("stamp_ragged", 0.0, 1.0, 0.05),
}

SWATCH_NAME_LABEL = n_("Swatch Name")
SWATCH_NAME_PH = n_("e.g. brick, roof, grass, windows")
PICK_QUAD_BTN = n_("Pick Quad…")
RESET_QUAD_BTN = n_("Full Photo")
EXTRACT_SWATCH_BTN = n_("Extract Swatch")
QUAD_ACTIVE_HINT = n_("Perspective quad active ({bends} edge bends)")
QUAD_NONE_HINT = n_("Full photo — click Pick Quad to mark an angled surface")
SEAMLESS_MODE_LABEL = n_("Seamless Mode")
ASPECT_MODE_LABEL = n_("Aspect Ratio")
PEEL_OPTS_SECTION = n_("Tiling Options")
ALIGN_TOGGLE = n_("Line Up Pattern")
MATCH_SIDES_TOGGLE = n_("Match Opposite Edges")
STAMP_ROTATE_TOGGLE = n_("Rotate Organic Stamps")
SWATCHES_TITLE = n_("Extracted Swatches ({count})")
SWATCHES_EMPTY = n_("No swatches yet. Pick a photo, mark a surface quad, and click Extract Swatch.")
DELETE_SWATCH_BTN = n_("Remove Swatch")
AI_CLEAN_TITLE = n_("Optional AI Clean Surface")
AI_CLEAN_MISSING = n_("Local Peel & PBR is free & offline. Connect an image generator in AI Providers to unlock AI Clean.")
AI_CLEAN_CONNECT_BTN = n_("Connect AI Providers")
AI_CLEAN_RUN_BTN = n_("AI Clean Swatch")
AI_CLEAN_CONFIRM_TITLE = n_("Confirm AI Clean Generation")
AI_CLEAN_CONFIRM_BTN = n_("Confirm & Generate")
AI_CLEAN_CANCEL_BTN = n_("Cancel")
PAINT_SWATCH_LABEL = n_("Active Swatch")
PAINT_SCOPE_LABEL = n_("Paint Scope")
PAINT_FIT_LABEL = n_("UV Projection")
PAINT_TURN_LABEL = n_("Turn Texture")
PAINT_REPEATS_LABEL = n_("Repeats")
PAINT_WORLD_SCALE_LABEL = n_("Tile Size")
PAINT_CREASE_LABEL = n_("Surface Crease Angle")
PAINT_START_BTN = n_("Paint 3D Model")
PAINT_CLEAR_BTN = n_("Clear All Painted")
ATLAS_SIZE_LABEL = n_("Max Atlas Size")
ATLAS_PAD_LABEL = n_("Edge Padding")
ATLAS_POT_TOGGLE = n_("Power of Two")
ATLAS_ROT_TOGGLE = n_("Allow 90° Rotate (Normal-Safe)")
ATLAS_BAKE_TOGGLE = n_("Bake Consolidated Material onto Active Mesh")
ATLAS_PACK_BTN = n_("Pack & Export PBR Atlas")


def _resolved_active_swatch(card, snap):
    names = [s[0] for s in snap.peel_swatches]
    if card.active_swatch in names:
        return card.active_swatch
    if snap.active_swatch in names:
        return snap.active_swatch
    return names[0] if names else ""


def build_peel_tab(card, b, snap, kit):
    """Render the compact (< 640 px) Photo Peel perspective extraction, Stitch/Stamp & AI Clean tab."""
    b.text_field("field", "photo", card.photo_field, placeholder=iface_(n_("Pick or paste a photo path (.png, .jpg, .webp, .exr)")), label=iface_(n_("Source Surface Photo")))
    b.gap(2)
    b.buttons([
        ("pick_photo", None, iface_(n_("Pick Photo…")), "secondary", True),
        ("pick_quad", None, iface_(PICK_QUAD_BTN), "primary" if not card.peel_quad else "secondary", bool(card.photo_field.text.strip())),
        ("reset_quad", None, iface_(RESET_QUAD_BTN), "secondary", bool(card.peel_quad)),
    ], align="left", height=24)
    b.gap(2)
    if card.peel_quad:
        n_bends = sum(len(v) for v in (card.peel_edge_bends or {}).values()) if isinstance(card.peel_edge_bends, dict) else 0
        b.paragraph(iface_(QUAD_ACTIVE_HINT, bends=n_bends), 11.0, kit.TEXT, leading=1.15)
    else:
        b.paragraph(iface_(QUAD_NONE_HINT), 11.0, kit.MUTED, leading=1.15)
    b.gap(2)

    b.text_field("field", "swatch", card.swatch_field, placeholder=iface_(SWATCH_NAME_PH), label=iface_(SWATCH_NAME_LABEL))
    b.gap(2)
    b.paragraph(iface_(ASPECT_MODE_LABEL), 11.0, kit.MUTED, leading=1.15)
    b.segmented("peel_aspect", [(k, iface_(l)) for k, l in ASPECT_MODE_CHOICES], card.peel_aspect, width=b.inner)
    b.gap(2)
    b.paragraph(iface_(SEAMLESS_MODE_LABEL), 11.0, kit.MUTED, leading=1.15)
    b.segmented("seamless_mode", [(k, iface_(l)) for k, l in SEAMLESS_MODE_CHOICES], card.seamless_mode, width=b.inner)
    b.gap(2)
    if card.seamless_mode != "OFF":
        b.disclosure("toggle_peel_opts", iface_(PEEL_OPTS_SECTION), card.peel_opts_open)
        if card.peel_opts_open:
            b.gap(2)
            if card.seamless_mode == "STITCH":
                b.toggle("toggle_align", None, iface_(ALIGN_TOGGLE), card.seamless_align)
                b.gap(2)
                b.toggle("toggle_match_sides", None, iface_(MATCH_SIDES_TOGGLE), card.seamless_match_sides)
                b.gap(2)
                b.slider("slider", "seamless_softness", iface_(n_("Seam Softness")), card.seamless_softness, 0.0, 1.0, unit="")
            elif card.seamless_mode == "STAMP":
                b.toggle("toggle_stamp_rotate", None, iface_(STAMP_ROTATE_TOGGLE), card.stamp_rotate)
                b.gap(2)
                b.slider("slider", "stamp_density", iface_(n_("Stamp Density")), card.stamp_density, 0.0, 1.0, unit="")
                b.gap(2)
                b.slider("slider", "stamp_ragged", iface_(n_("Ragged Edge")), card.stamp_ragged, 0.0, 1.0, unit="")
        b.gap(3)

    can_extract = bool(card.photo_field.text.strip())
    b.buttons([
        ("extract_swatch", None, iface_(EXTRACT_SWATCH_BTN), "primary", can_extract),
        ("done", None, iface_(n_("Done")), "secondary", True),
    ], align="left", height=26)
    b.gap(3)

    active_sw = _resolved_active_swatch(card, snap)
    b.paragraph(iface_(SWATCHES_TITLE, count=len(snap.peel_swatches)), 11.0, kit.MUTED, leading=1.15)
    if not snap.peel_swatches:
        b.paragraph(iface_(SWATCHES_EMPTY), 11.0, kit.MUTED, leading=1.15)
    else:
        # Compact dropdown shows ALL extracted swatches (never capped at 5 & keeps Peel tab < 640px!)
        b.choice(
            "select_swatch",
            [(nm, f"{nm} · {info}") for nm, info in snap.peel_swatches],
            active_sw, "choice_open",
            open=lambda: not card.fold.folded and card.open_choice == "select_swatch",
            close_action="choice_close",
        )
        b.gap(2)
        b.buttons([
            ("tab_select", "PAINT", iface_(PAINT_START_BTN), "secondary", True),
            ("delete_swatch", active_sw, iface_(DELETE_SWATCH_BTN), "secondary", bool(active_sw)),
        ], align="left", height=24)
    b.gap(3)

    if not snap.ai_image_gen_ready:
        b.notice("info", iface_(AI_CLEAN_TITLE), iface_(AI_CLEAN_MISSING),
                 actions=[("open_ai_providers", None, iface_(AI_CLEAN_CONNECT_BTN), "secondary")])
    elif card.ai_clean_pending:
        pend = card.ai_clean_pending
        b.notice("warn", iface_(AI_CLEAN_CONFIRM_TITLE), pend["message"], actions=[
            ("ai_clean_confirm", None, iface_(AI_CLEAN_CONFIRM_BTN), "primary"),
            ("ai_clean_cancel", None, iface_(AI_CLEAN_CANCEL_BTN), "secondary"),
        ])
    else:
        actions = [("ai_clean_swatch", None, iface_(AI_CLEAN_RUN_BTN), "primary")] if active_sw else []
        b.notice("info", iface_(AI_CLEAN_TITLE), snap.ai_image_gen_label, actions=actions)


def build_paint_tab(card, b, snap, kit):
    """Render the 3D Model Surface/Part Painting tab."""
    sw_names = [s[0] for s in snap.peel_swatches]
    active_sw = _resolved_active_swatch(card, snap)
    if sw_names:
        b.paragraph(iface_(PAINT_SWATCH_LABEL), 11.5, kit.MUTED, leading=1.2)
        b.choice("select_swatch", [(nm, nm) for nm in sw_names], active_sw, "choice_open",
                 open=lambda: not card.fold.folded and card.open_choice == "select_swatch", close_action="choice_close")
        b.gap(3)
    else:
        b.paragraph(iface_(SWATCHES_EMPTY), 11.5, kit.MUTED, leading=1.2)
        b.gap(3)

    b.paragraph(iface_(PAINT_SCOPE_LABEL), 11.5, kit.MUTED, leading=1.2)
    b.segmented("paint_scope", [(k, iface_(l)) for k, l in PAINT_SCOPE_CHOICES], card.paint_scope, width=b.inner)
    b.gap(3)
    b.paragraph(iface_(PAINT_FIT_LABEL), 11.5, kit.MUTED, leading=1.2)
    b.segmented("paint_fit", [(k, iface_(l)) for k, l in FIT_MODE_CHOICES], card.paint_fit, width=b.inner)
    b.gap(3)
    b.paragraph(iface_(PAINT_TURN_LABEL), 11.5, kit.MUTED, leading=1.2)
    b.segmented("paint_turn", [(k, iface_(l)) for k, l in TURN_CHOICES], str(card.paint_turn), width=b.inner)
    b.gap(3)
    b.slider("slider", "peel_repeats", iface_(PAINT_REPEATS_LABEL), card.peel_repeats, 0.1, 16.0, unit="x")
    b.gap(2)
    b.slider("slider", "peel_world_scale", iface_(PAINT_WORLD_SCALE_LABEL), card.peel_world_scale, 0.1, 20.0, unit="m")
    b.gap(2)
    b.slider("slider", "peel_crease", iface_(PAINT_CREASE_LABEL), card.peel_crease, 5.0, 90.0, unit="°")
    b.gap(4)
    b.buttons([
        ("start_paint_model", None, iface_(PAINT_START_BTN), "primary", bool(sw_names)),
        ("clear_surface", None, iface_(PAINT_CLEAR_BTN), "secondary", bool(snap.object_name)),
        ("done", None, iface_(n_("Done")), "secondary", True),
    ], align="left", height=28)


def build_atlas_tab(card, b, snap, kit):
    """Render the Multi-Swatch PBR Atlas packing & consolidated mesh baking tab."""
    b.paragraph(iface_(SWATCHES_TITLE, count=len(snap.peel_swatches)), 11.5, kit.MUTED, leading=1.2)
    if not snap.peel_swatches:
        b.paragraph(iface_(SWATCHES_EMPTY), 11.0, kit.MUTED, leading=1.2)
    b.gap(3)
    b.paragraph(iface_(ATLAS_SIZE_LABEL), 11.5, kit.MUTED, leading=1.2)
    b.segmented("atlas_res", [(k, iface_(l)) for k, l in ATLAS_RES_CHOICES], card.atlas_res, width=b.inner)
    b.gap(3)
    b.slider("slider", "atlas_padding", iface_(ATLAS_PAD_LABEL), card.atlas_padding, 0.0, 32.0, unit="px")
    b.gap(2)
    b.toggle("toggle_atlas_pot", None, iface_(ATLAS_POT_TOGGLE), card.atlas_pot)
    b.gap(2)
    b.toggle("toggle_atlas_rot", None, iface_(ATLAS_ROT_TOGGLE), card.atlas_rotate)
    b.gap(2)
    b.toggle("toggle_atlas_bake", None, iface_(ATLAS_BAKE_TOGGLE), card.atlas_bake_to_mesh)
    b.gap(3)
    b.text_field("field", "atlas_output", card.atlas_output_field, placeholder=iface_(n_("Exports/PBR/Atlas (default)")), label=iface_(n_("Atlas Export Folder")))
    b.gap(5)
    b.buttons([
        ("build_atlas", None, iface_(ATLAS_PACK_BTN), "primary", bool(snap.peel_swatches)),
        ("done", None, iface_(n_("Done")), "secondary", True),
    ], align="left", height=28)


def init_peel_state(card):
    """Initialize Photo Peel, Paint Model & Atlas tab state on ``card``."""
    card.active_tab = "PBR"
    card.seamless_mode, card.seamless_align, card.seamless_match_sides = "STITCH", True, True
    card.seamless_softness, card.seamless_follow_detail = 0.35, 0.65
    card.stamp_density, card.stamp_ragged, card.stamp_rotate = 0.60, 0.55, True
    card.peel_opts_open = False
    card.peel_quad = card.peel_edge_bends = None
    card.peel_aspect = "AUTO"
    card.active_swatch, card.paint_scope, card.paint_fit = "", "ONE_SURFACE", "AUTO"
    card.peel_repeats, card.peel_world_scale, card.paint_turn, card.peel_crease = 1.0, 1.0, 0, 25.0
    card.atlas_res, card.atlas_padding = "2048", 8.0
    card.atlas_pot, card.atlas_rotate, card.atlas_bake_to_mesh = True, True, False
    card.ai_clean_pending = None
    card.last_painted_surface = None


def peel_version_tuple(card, snap):
    """Hashable version slice for Photo Peel tab redraws."""
    return (
        snap.peel_swatches, snap.active_swatch, snap.ai_image_gen_ready,
        card.active_tab, card.peel_opts_open, card.seamless_mode, card.seamless_align, card.seamless_match_sides,
        card.peel_aspect, card.active_swatch, card.paint_scope, card.paint_fit, card.paint_turn, card.peel_repeats,
        card.peel_world_scale, card.peel_crease, card.atlas_res, card.atlas_padding, card.atlas_pot, card.atlas_rotate,
        card.atlas_bake_to_mesh, card.swatch_field.text, card.swatch_field.editing,
        card.atlas_output_field.text, card.atlas_output_field.editing,
        bool(card.ai_clean_pending),
    )


def _build_action_params(card, action, value):
    if action == "extract_swatch":
        out = {
            "filepath": card.photo_field.text.strip(),
            "swatch_name": card.swatch_field.text.strip(),
            "quad_corners": card.peel_quad,
            "edge_bends": card.peel_edge_bends,
            "aspect_mode": card.peel_aspect,
            "resolution": int(card.resolution),
            "surface_type": card.surface_type,
            "seamless_mode": card.seamless_mode,
            "seamless_align": card.seamless_align,
            "seamless_match_sides": card.seamless_match_sides,
            "seamless_softness": float(card.seamless_softness),
            "seamless_follow_detail": float(card.seamless_follow_detail),
            "stamp_density": float(card.stamp_density),
            "stamp_ragged": float(card.stamp_ragged),
            "stamp_rotate": card.stamp_rotate,
            "delight_strength": float(card.delight_strength),
            "shadow_removal": float(card.shadow_removal),
            "specular_removal": float(card.specular_removal),
            "normal_strength": float(card.normal_strength),
            "normal_format": card.normal_format,
            "displacement_mode": card.displacement_mode,
            "displacement_scale": float(card.displacement_scale),
            "ao_strength": float(card.ao_strength),
            "invert_height": bool(card.invert_height),
            "generate_metallic": bool(card.generate_metallic),
        }
        if getattr(card, "_roughness_base_touched", False):
            out["roughness_base"] = float(card.roughness_base)
        return out
    if action == "delete_swatch":
        return {"swatch_name": str(value or card.active_swatch)}
    if action == "start_paint_model":
        return {
            "swatch_name": card.active_swatch,
            "paint_scope": card.paint_scope,
            "fit_mode": card.paint_fit,
            "repeats": float(card.peel_repeats),
            "world_scale": float(card.peel_world_scale),
            "turn_degrees": int(card.paint_turn),
            "crease_degrees": float(card.peel_crease),
        }
    if action == "clear_surface":
        return {"clear_all": True}
    if action == "build_atlas":
        return {
            "atlas_resolution": int(card.atlas_res),
            "padding": int(card.atlas_padding),
            "power_of_two": card.atlas_pot,
            "allow_rotate": card.atlas_rotate,
            "bake_to_mesh": card.atlas_bake_to_mesh,
            "output_dir": card.atlas_output_field.text.strip(),
        }
    if action == "ai_clean_swatch":
        return {"swatch_name": card.active_swatch, "confirm_billing": False}
    if action == "ai_clean_confirm":
        pend = card.ai_clean_pending or {}
        return {
            "swatch_name": pend.get("swatch_name") or card.active_swatch,
            "connection_id": pend.get("connection_id") or "",
            "model_id": pend.get("model_id") or "",
            "confirm_billing": True,
            "_ui_confirmed": True,
            "_binding_scope": pend.get("_binding_scope"),
        }
    return {}


def handle_peel_action(card, action, value, host):
    """Handle Peel/Paint/Atlas/AI Clean card actions. Returns True if consumed."""
    if action == "tab_select":
        card.ai_clean_pending = None
        card.select_target_tab(value)
        return True
    if action == "toggle_peel_opts":
        card.open_choice, card.peel_opts_open = None, not card.peel_opts_open
        return True
    if action in ("seamless_mode", "peel_aspect", "paint_scope", "paint_fit", "atlas_res"):
        setattr(card, action, str(value))
        if action == "seamless_mode":
            card.make_seamless = str(value) != "OFF"
        card.open_choice = None
        return True
    if action == "paint_turn":
        card.paint_turn = int(value)
        return True
    if action == "select_swatch":
        card.active_swatch = str(value)
        card.open_choice = None
        card.ai_clean_pending = None
        card.source.apply("select_swatch", host, params={"swatch_name": card.active_swatch})
        return True
    if action == "reset_quad":
        card.peel_quad = card.peel_edge_bends = None
        return True
    if action == "ai_clean_cancel":
        card.ai_clean_pending = None
        card.status = None
        return True
    toggle_map = {
        "toggle_align": "seamless_align", "toggle_match_sides": "seamless_match_sides",
        "toggle_stamp_rotate": "stamp_rotate", "toggle_atlas_pot": "atlas_pot",
        "toggle_atlas_rot": "atlas_rotate", "toggle_atlas_bake": "atlas_bake_to_mesh",
    }
    if action in toggle_map:
        attr = toggle_map[action]
        setattr(card, attr, not getattr(card, attr))
        return True
    if action in ("pick_quad", "open_ai_providers"):
        card.open_choice = None
        card.source.apply(action, host, params={"filepath": card.photo_field.text.strip()})
        return True
    if action in ("extract_swatch", "delete_swatch", "start_paint_model", "clear_surface", "build_atlas", "ai_clean_swatch", "ai_clean_confirm"):
        card.open_choice = None
        p_extra = _build_action_params(card, action, value)
        res = card.source.apply(action, host, params=p_extra)
        ok, kind, title, body = res[:4]
        meta = res[4] if len(res) > 4 and isinstance(res[4], dict) else {}
        if action == "extract_swatch" and ok and meta.get("swatch_name"):
            card.active_swatch = str(meta["swatch_name"])
            card.swatch_field.text = ""
        elif action == "delete_swatch" and ok:
            card.active_swatch = str(meta.get("active_swatch") or "")
            card.ai_clean_pending = None
        elif action == "ai_clean_swatch" and ok and meta.get("pending_plan"):
            card.ai_clean_pending = meta["pending_plan"]
            card.error = ""
            card.status = None
            return True
        elif action == "ai_clean_confirm":
            card.ai_clean_pending = None
        card.error = "" if ok else title
        card.status = (kind, title, body) if (ok and title) else None
        return True
    return False
