# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Standardized 6-layer stylized-hair reference sheet prompts & explicit provider fallback (pure Python).

Default image-generation preference for 6-layer concentric-shell hair guides:
1. OpenAI Images (``openai_images_api`` / ``openai_images_team``) -> ``gpt-image-2.5-sunburst``
   (highest face/eye/hairline consistency across 24-cell grids), falling back to ``gpt-image-2.5-flare``.
2. fal (``fal_api`` / ``fal_team``) -> any connected Sunburst model if offered on the user's fal account.
3. Google Gemini Images (``gemini_images_api`` / ``gemini_images_team``) -> ``gemini-3-pro-image``
   (Nano Banana Pro) -> ``gemini-nano-banana-2.1`` -> ``gemini-3.1-flash-image``.
4. fal / BytePlus Seedream fallback -> ``seedream-5.5`` / ``dola-seedream-5-5-261028`` -> ``seedream-5.0-pro``.

Never switches billing silently: returns the exact ``(connection_id, mode, model, reason)`` for explicit approval.
"""

from .provider_registry import service_mode

STANDARD_HAIR_REF_MODEL = "gpt-image-2.5-sunburst"
STANDARD_HAIR_REF_ASPECT = "3:4"
STANDARD_HAIR_REF_RESOLUTION = "2K"
STANDARD_HAIR_REF_QUALITY = "high"

# Ordered (service_mode, candidate_models_or_predicate, rationale) tiers.
_PRIORITY_TIERS = (
    (
        "openai_images_api",
        ("gpt-image-2.5-sunburst",),
        "Standardized primary: GPT Image 2.5 Sunburst (best face/eye/hair consistency across 6x4 grids).",
    ),
    (
        "openai_images_api",
        ("gpt-image-2.5-flare",),
        "OpenAI Images fallback: GPT Image 2.5 Flare (Sunburst unavailable on this connection).",
    ),
    (
        "fal_api",
        lambda m: "sunburst" in m.lower(),
        "fal Sunburst fallback (no OpenAI Images connection available).",
    ),
    (
        "gemini_images_api",
        ("gemini-nano-banana-3", "nano-banana-3", "gemini-3-pro-image", "gemini-nano-banana-2.1", "gemini-3.1-flash-image"),
        "Gemini Images fallback (prefers Nano Banana 3 up to 8K).",
    ),
    (
        "fal_api",
        ("seedream-5.5", "seedream-5.0-pro"),
        "fal Seedream fallback (no OpenAI Images, fal Sunburst, or Gemini Images available).",
    ),
    (
        "seedream_api",
        ("dola-seedream-5-5-261028", "dola-seedream-5-0-pro-260628"),
        "BytePlus Seedream fallback.",
    ),
)


def _extract_models(conn):
    """Return ordered model IDs exposed by a connection dict/object."""
    raw = conn.get("models") if isinstance(conn, dict) else getattr(conn, "models", ())
    ids = []
    for item in raw or ():
        if isinstance(item, str):
            ids.append(item)
        elif isinstance(item, dict) and item.get("id"):
            ids.append(str(item["id"]))
        elif hasattr(item, "id"):
            ids.append(str(item.id))
    return tuple(ids)


def _is_ready_connection(conn):
    state = conn.get("state") if isinstance(conn, dict) else getattr(conn, "state", None)
    if state is not None and state not in ("verified", "configured", "ready", True):
        return False
    return True


def select_hair_reference_model(available_connections):
    """Select the highest-priority connected image-generation route for 6-layer hair sheets.

    Parameters
    ----------
    available_connections:
        Iterable of connection dicts/records containing ``id`` (or ``connection_id``), ``mode``,
        ``models`` (list of model IDs or ``{"id": ...}`` dicts), and optional ``state``.

    Returns
    -------
    dict or None
        ``{"connection_id", "mode", "service", "model", "aspect_ratio", "resolution", "quality",
        "reason", "is_primary_standard"}`` for explicit user approval, or ``None`` if no image
        generation provider is connected.
    """
    ready = []
    for conn in available_connections or ():
        if not _is_ready_connection(conn):
            continue
        mode = conn.get("mode") if isinstance(conn, dict) else getattr(conn, "mode", "")
        if not mode:
            continue
        cid = (
            conn.get("connection_id") or conn.get("id") or ""
            if isinstance(conn, dict)
            else getattr(conn, "connection_id", getattr(conn, "id", ""))
        )
        svc = service_mode(mode) if mode else ""
        models = _extract_models(conn)
        if models:
            ready.append((str(cid), str(mode), str(svc), models))

    for tier_svc, matcher, reason in _PRIORITY_TIERS:
        for cid, mode, svc, models in ready:
            if svc != tier_svc:
                continue
            chosen = None
            if callable(matcher):
                chosen = next((m for m in models if matcher(m)), None)
            else:
                chosen = next((cand for cand in matcher if cand in models), None)
            if chosen is not None:
                is_primary = (svc == "openai_images_api" and chosen == STANDARD_HAIR_REF_MODEL)
                return {
                    "connection_id": cid,
                    "mode": mode,
                    "service": svc,
                    "model": chosen,
                    "aspect_ratio": STANDARD_HAIR_REF_ASPECT,
                    "resolution": STANDARD_HAIR_REF_RESOLUTION,
                    "quality": STANDARD_HAIR_REF_QUALITY if svc == "openai_images_api" else None,
                    "reason": reason,
                    "is_primary_standard": is_primary,
                }
    return None


def build_hair_layer_sheet1_prompt(character_name="the character", hair_description="wavy dark-chestnut bob"):
    """Standardized 6-row x 4-column on-head cumulative concentric-shell hair reference prompt.

    Built-in anti-drift rules validated on GPT Image 2.5 Sunburst:
    - Row 1 (Scalp) strictly smooth hairline-fitted cap with zero hanging nape flicks.
    - Row 4 (+Mid 3) strictly smooth bangs-free concentric bob volume shell (open forehead in Front).
    - Row 5 (+Outer Base) cleanly preserves visible eyes in Left & Right profiles.
    - Row 6 (+Outer Top) reproduces Reference 2's complete hairstyle lock-for-lock.
    """
    return (
        f"Create a crisp, clean, high-resolution 6-row by 4-column anime 3D-modeling hair layering reference "
        f"sheet ON {character_name}'s exact bare head, using a clean thin-bordered pale-cream/white table layout.\n\n"
        "STRICT REFERENCE ROLES:\n"
        f"- Reference 1 (4-view bare head strip: Front | Left | Back | Right): {character_name}'s EXACT bare head, "
        "face, eyes, lashes, eyebrows, nose, mouth, ears, jawline, chin, neck, and exact head scale/position. "
        "Every single cell in every row MUST keep this exact same bare head aligned identically down each column.\n"
        f"- Reference 2 (4-view complete {hair_description} strip: Front | Left | Back | Right): {character_name}'s "
        "EXACT complete hairstyle. Row 6 (+Outer Top) MUST reproduce this exact complete hairstyle — exact rounded "
        "crown volume, parting, bangs, ear peek in Left/Right profiles, silhouette width, and curled hem.\n\n"
        "EXACT GRID: 4 columns labeled `Front` | `Left` | `Back` | `Right`. 6 rows labeled on the left:\n"
        "1. `Scalp`: Strictly a tight, smooth, hairline-fitted scalp cap clinging cleanly to the bare cranium "
        "along a natural forehead, temple, behind-ear, and upper-nape hairline. ZERO hanging hair locks or nape flicks.\n"
        "2. `+Mid 1`: Row 1 scalp cap PLUS ONLY a single clean row of short outward-flicking upturned inner nape "
        "curls hugging the lower nape and peeking neatly beneath the ears/jawline. Zero intra-layer overlap.\n"
        "3. `+Mid 2`: Previous rows PLUS sleek, side-by-side contiguous vertical ribbon locks draping smoothly over "
        "the back half of the skull from the top crown down to the nape curls (forehead stays bare in Front).\n"
        "4. `+Mid 3`: Previous rows PLUS a clean, smooth, BANGS-FREE concentric bob volume shell: organically varied "
        "cheek-framing side curtains leaving the forehead completely open in Front, natural ear-framing bob shell in "
        "Left and Right exposing the ears cleanly, and full smooth continuous rear bob mantle in Back (no forehead "
        "bangs or fine outer wisps yet; preserve Reference 2's natural left/right asymmetry, never mirror identically).\n"
        "5. `+Outer Base`: Previous rows PLUS ONLY the non-overlapping outer base wave locks forming the fuller bob "
        "volume while keeping both eyes clearly visible in Front, Left, and Right (reserving the sweeping top bangs "
        "and hero surface accents strictly for Row 6).\n"
        "6. `+Outer Top`: Previous rows PLUS ONLY the final topmost hero strands (sweeping diagonal bangs, cheek "
        "tendrils, side hero arcs, and rear crossing S-wave strands) completing Reference 2's exact hairstyle across "
        "Front, Left, Back, and Right.\n\n"
        "STYLE & PRECISION: Exact cel-shading, color palette, and crisp anime linework matching Reference 2. Every "
        "lock has a clean broad root arching smoothly from the crown/parting to a sharp tapered tip. Pure white cell "
        "backgrounds, crisp dark-brown serif labels."
    )


def build_hair_layer_sheet2_prompt(character_name="the character"):
    """Standardized 6-row x 4-column isolated non-overlapping per-layer hair guide prompt."""
    return (
        f"Create a crisp, clean, high-resolution 6-row by 4-column ISOLATED HAIR LAYERS construction sheet matching "
        f"Reference 1 (the 6-row cumulative on-head {character_name} hair table) lock-for-lock and pixel-for-pixel "
        "in head position and scale.\n\n"
        "STRICT REFERENCE ROLES:\n"
        "- Reference 1 (6-row cumulative on-head table): Defines the EXACT 6 layers (`Scalp`, `+Mid 1`, `+Mid 2`, "
        "`+Mid 3`, `+Outer Base`, `+Outer Top`), exact head scale, exact cell alignment, and exact locks added at "
        "each step.\n"
        "- Reference 2 (4-view bare head strip: Front | Left | Back | Right): Defines the exact bare head silhouette.\n\n"
        "CRITICAL RULE — ISOLATED INCREMENTAL LAYERS ONLY (NO CUMULATIVE STACKING!):\n"
        "In EVERY cell of EVERY row, draw:\n"
        "1. A very faint pale light-gray bare-head ghost (~15% opacity) ONLY as a spatial registration guide.\n"
        "2. ONLY the hair locks NEWLY ADDED in that single layer in rich solid cel-shading with crisp outlines, "
        "omitting ALL hair from previous or later layers.\n"
        "3. STRICTLY ZERO OVERLAPPING LOCKS INSIDE ANY SINGLE ROW, AND EVERY LOCK IN L3, L4, L5, L6 MUST TRACE "
        "CONTINUOUSLY FROM A SMOOTH BROAD CROWN/PARTING ROOT ALL THE WAY TO ITS CURLED TIP (zero chopped mid-air "
        "scraps or floating fragments).\n\n"
        "EXACT 6 ROWS × 4 COLUMNS (`Front` | `Left` | `Back` | `Right`):\n"
        "1. `Scalp only`: ONLY the tight, smooth, hairline-fitted scalp cap. Zero hanging hair.\n"
        "2. `+Mid 1 only`: ONLY the separated short upturned nape curls (no scalp cap, no upper hair).\n"
        "3. `+Mid 2 only`: ONLY the contiguous vertical rear-crown ribbon dome (empty in Front, no scalp/nape).\n"
        "4. `+Mid 3 only`: ONLY the smooth bangs-free cheek-framing & naturally asymmetric Left/Right ear-framing + rear bob "
        "mantle added in Row 4 of Reference 1 (never mirror Left and Right curls identically).\n"
        "5. `+Outer Base only`: ONLY the newly added outer side/back wavy bob locks added between Row 4 and Row 5 of "
        "Reference 1, each continuously rooted from crown/parting to curled tip with clean white spacing.\n"
        "6. `+Outer Top only`: ONLY the final topmost hero strands (sweeping diagonal bangs, cheek tendrils, side "
        "hero strands, rear crossing S-wave) added between Row 5 and Row 6 of Reference 1, each continuously rooted "
        "from crown/parting to sharp curled tip.\n\n"
        "Pure white cell backgrounds, exact column alignment matching Reference 1."
    )


SPEC_REVIEW_REQUIRED_SHEETS = (
    "five_view_comparison.png",
    "crown_parting_closeup.png",
    "exploded_6_layers_assembly.png",
    "exploded_6_layers_isolated.png",
    "isolated_vs_sheet2_side_by_side.png",
    "isolated_diff_6layer.png",
    "silhouette_diff_4view.png",
    "traced_rails_overlay.png",
    "id_matte_4view.png",
    "individual_locks_both_sides.png",
    "benchmark_spec_run.png",
)


def compose_silhouette_diff_tile(render_alpha, orig_hair_bool, grid_step_px=64):
    """Build an RGBA signed silhouette diff tile with a pixel-coordinate grid (no bpy required).

    Colors: Green = overlap, Red = missing reference hair, Cyan = excess bulk outside reference, White = background.
    Returns ``(rgba_float32_hw4, stats_dict)``.
    """
    import numpy as np

    r_bool = np.asarray(render_alpha, dtype=np.float32) > 0.35
    o_bool = np.asarray(orig_hair_bool, dtype=bool)
    h, w = r_bool.shape[:2]
    inter = int((r_bool & o_bool).sum())
    union = int((r_bool | o_bool).sum())
    ref_n = max(int(o_bool.sum()), 1)
    miss = o_bool & (~r_bool)
    excess = r_bool & (~o_bool)
    both = r_bool & o_bool

    img = np.ones((h, w, 4), dtype=np.float32)
    img[both, :3] = (0.42, 0.78, 0.48)
    img[miss, :3] = (0.92, 0.22, 0.22)
    img[excess, :3] = (0.12, 0.76, 0.92)

    if grid_step_px and grid_step_px > 0:
        for gx in range(grid_step_px, w, grid_step_px):
            c = (0.45, 0.45, 0.50) if abs(gx - w // 2) <= 1 else (0.78, 0.78, 0.82)
            img[:, gx, :3] = img[:, gx, :3] * 0.55 + np.asarray(c, dtype=np.float32) * 0.45
        for gy in range(grid_step_px, h, grid_step_px):
            c = (0.45, 0.45, 0.50) if abs(gy - h // 2) <= 1 else (0.78, 0.78, 0.82)
            img[gy, :, :3] = img[gy, :, :3] * 0.55 + np.asarray(c, dtype=np.float32) * 0.45

    stats = {
        "iou": round(inter / float(max(union, 1)), 4),
        "missing_pct": round(100.0 * int(miss.sum()) / float(ref_n), 2),
        "excess_pct": round(100.0 * int(excess.sum()) / float(ref_n), 2),
    }
    return img, stats


def audit_left_right_mirroring(spec, tol_px=4.0):
    """Detect robotic left/right mirror pairs (``x_R ≈ img_w - x_L`` and ``y_R ≈ y_L``) across spec locks."""
    img_w = float(spec.get("img_w", 512))
    mirrored = []
    total = 0
    for lay in spec.get("layers", ()):
        locks = lay.get("locks", ())
        total += len(locks)
        # Compare pairs inside the same layer (000/180 self-mirror or 090/270 cross-view mirror)
        seen = set()
        for i, a in enumerate(locks):
            if i in seen:
                continue
            ca = a.get("center_px") or []
            pa3 = a.get("points_xyz") or []
            if len(ca) < 3 and len(pa3) < 3:
                continue
            va = a.get("view")
            for j in range(i + 1, len(locks)):
                if j in seen:
                    continue
                b = locks[j]
                if len(pa3) >= 3 and len(b.get("points_xyz") or []) == len(pa3):
                    pb3 = b["points_xyz"]
                    tol_m = float(tol_px) * 0.000645
                    errs3 = [max(abs(-float(p[0]) - float(q[0])), abs(float(p[1]) - float(q[1])), abs(float(p[2]) - float(q[2]))) for p, q in zip(pa3, pb3)]
                    if max(errs3) <= tol_m:
                        seen.add(i); seen.add(j); mirrored.append((a.get("id"), b.get("id"))); break
                    continue
                cb = b.get("center_px") or []
                vb = b.get("view")
                if len(ca) < 3 or len(cb) != len(ca):
                    continue
                same_view = va == vb and va in ("000", "180")
                opp_side = {va, vb} == {"090", "270"}
                if not (same_view or opp_side):
                    continue
                errs = [
                    max(abs((img_w - float(pa[0])) - float(pb[0])), abs(float(pa[1]) - float(pb[1])))
                    for pa, pb in zip(ca, cb)
                ]
                if max(errs) <= tol_px:
                    seen.add(i)
                    seen.add(j)
                    mirrored.append((a.get("id"), b.get("id")))
                    break
    mirrored_locks = 2 * len(mirrored)
    return {
        "mirrored_pair_count": len(mirrored),
        "mirrored_lock_pct": round(100.0 * mirrored_locks / float(max(total, 1)), 1),
        "sample_pairs": mirrored[:10],
    }


def evaluate_spec_hard_gates(
    audit, *, max_tris=15000, max_root_gap_mm=2.5, max_crown_root_gap_mm=4.5, max_pole_pileup=6, allow_mirroring=False,
):
    """Evaluate all non-negotiable quality gates for a Strict Spec-Only build and return a pass/fail verdict."""
    failures = []
    if audit.get("bare_head_intact") is False:
        failures.append(f"bare_head_preserved={audit.get('bare_head_preserved')} (must preserve all original meshes)")
    anat = int(audit.get("anatomy_intersecting_locks", 0) or 0)
    if anat > 0:
        names = audit.get("anatomy_intersecting_names") or []
        failures.append(f"anatomy_intersecting_locks={anat} ({', '.join(map(str, names[:6]))})")
    nat = audit.get("native") or {}
    if int(nat.get("boundary_edges", 0) or 0) > 0:
        failures.append(f"boundary_edges={nat['boundary_edges']}")
    if int(nat.get("uv_degenerate_faces", 0) or 0) > 0:
        failures.append(f"uv_degenerate_faces={nat['uv_degenerate_faces']}")
    tris = int(audit.get("total_tris", 0) or 0)
    if max_tris and tris > int(max_tris):
        failures.append(f"total_tris={tris} > {int(max_tris)}")
    rh = audit.get("root_hygiene") or {}
    for k in ("floating_root_locks", "pinched_root_locks", "protruding_root_tabs", "sharp_takeoff_kinks"):
        if int(rh.get(k, 0) or 0) > 0:
            failures.append(f"{k}={rh[k]}")
    if float(rh.get("max_root_gap_mm", 0.0) or 0.0) > float(max_root_gap_mm) + 1e-6:
        failures.append(f"max_root_gap_mm={rh['max_root_gap_mm']} > {max_root_gap_mm}")
    if rh.get("seat_mode") == "scalp_valley":
        c_gap = float(rh.get("crown_root_gap_mm", 0.0) or 0.0)
        if c_gap > float(max_crown_root_gap_mm) + 1e-6:
            offenders = ", ".join(f"{d.get('id')}:{d.get('gap_mm')}mm" for d in (rh.get("crown_gap_details") or [])[:5])
            extra = f" ({offenders})" if offenders else ""
            failures.append(f"crown_root_gap_mm={rh['crown_root_gap_mm']} > {max_crown_root_gap_mm}{extra}")
    if int(rh.get("pole_pileup_count", 0) or 0) > int(max_pole_pileup):
        failures.append(f"pole_pileup_count={rh['pole_pileup_count']} > {max_pole_pileup}")
    mir = audit.get("mirror_audit") or {}
    if not allow_mirroring and int(mir.get("mirrored_pair_count", 0) or 0) > 0:
        pairs = mir.get("sample_pairs") or []
        failures.append(f"mirrored_pair_count={mir['mirrored_pair_count']} ({pairs[:4]})")
    sm = audit.get("silhouette_smoothness") or {}
    if int(sm.get("kink_lock_count", 0) or 0) > 0:
        offenders = ", ".join(f"{d.get('id')}({d.get('max_ctr_bend_deg')}°)" for d in (sm.get("kink_details") or [])[:4])
        failures.append(f"silhouette_kink_locks={sm['kink_lock_count']} ({offenders})")
    from .hair_sculpt_spec_deep_audit import evaluate_map_audit_gates as _map_gates
    mg = _map_gates(audit); failures.extend(mg["failures"])
    return {"passed": len(failures) == 0, "failures": failures, "checked_gates": 10 + mg["checked_gates"]}


def normalize_construction_method(raw):
    """Validate and normalize optional ``construction_method`` (None -> legacy unchanged)."""
    if raw is None or raw == "":
        return None
    from .hair_sculpt_spec import HAIR_CONSTRUCTION_METHODS
    from .refusal_codes import RefusalError

    key = str(raw).strip().upper()
    if key not in HAIR_CONSTRUCTION_METHODS:
        allowed = ", ".join(HAIR_CONSTRUCTION_METHODS)
        raise RefusalError(
            f"Unsupported construction_method {raw!r}; expected one of: {allowed}",
            code="VALIDATION",
        )
    return key


def apply_construction_method_defaults(spec):
    """Apply non-overriding defaults for ``spec['construction_method']``; legacy specs without it stay untouched."""
    method = normalize_construction_method(spec.get("construction_method"))
    if method is None:
        return spec
    from .hair_sculpt_spec import construction_method_preset

    preset = construction_method_preset(method)
    out = dict(spec)
    out["construction_method"] = method
    out.setdefault("render_turntable_8view", preset["default_render_turntable_8view"])
    mat = dict(out.get("material") or {})
    outline = dict(mat.get("outline") or {})
    if "inner_edge_ratio" not in outline:
        outline["inner_edge_ratio"] = preset["default_inner_edge_ratio"]
    mat["outline"] = outline
    out["material"] = mat
    new_layers = []
    for lay in out.get("layers", ()):
        lay_c = dict(lay)
        lay_cs = lay_c.get("cross_sections")
        lay_rel = lay_c.get("strand_relief_mm")
        new_locks = []
        for lk in lay_c.get("locks", ()):
            lk_c = dict(lk)
            mode = str(lk_c.get("mode") or ("sculpted_sheet" if lk_c.get("strands") else ("spline_3d" if (lk_c.get("points_xyz") or (lk_c.get("left_px") and lk_c.get("right_px"))) else "")))
            if mode == "spline_3d" and "cross_sections" not in lk_c and lay_cs is None:
                lk_c["cross_sections"] = preset["default_cross_sections"]
            elif mode == "sculpted_sheet" and "strand_relief_mm" not in lk_c and lay_rel is None:
                lk_c["strand_relief_mm"] = preset["default_strand_relief_mm"]
            new_locks.append(lk_c)
        lay_c["locks"] = new_locks
        new_layers.append(lay_c)
    out["layers"] = new_layers
    return out


def select_clump_map_image_model(available_connections):
    """Select preferred image model for 8K edit-mode cross-view clump Color-ID maps & 8-angle sheets."""
    tiers = (
        ("gemini_images_api", ("gemini-nano-banana-3", "nano-banana-3"), "8K", "Nano Banana 3 8K edit_mode (sub-pixel clump IDs + cross-view RGB identity)."),
        ("openai_images_api", ("gpt-image-2.5-sunburst", "gpt-image-2.6-sunburst"), "4K", "GPT Image Sunburst 4K fallback."),
        ("gemini_images_api", ("gemini-3-pro-image", "gemini-nano-banana-2.1"), "4K", "Nano Banana Pro/2.1 4K fallback."),
    )
    ready = [c for c in (available_connections or ()) if _is_ready_connection(c)]
    for svc, cands, res, reason in tiers:
        for conn in ready:
            mode = conn.get("mode") if isinstance(conn, dict) else getattr(conn, "mode", None)
            if service_mode(mode) != svc:
                continue
            avail = {m.lower(): m for m in _extract_models(conn)}
            for cand in cands:
                if cand.lower() in avail:
                    cid = conn.get("id") or conn.get("connection_id") if isinstance(conn, dict) else getattr(conn, "id", None)
                    return {
                        "connection_id": cid, "mode": mode, "service": svc, "model": avail[cand.lower()],
                        "resolution": res, "aspect_ratio": "21:9", "edit_mode": True, "reason": reason,
                    }
    return select_hair_reference_model(available_connections)


def build_clump_color_id_edit_prompt(character_name="the character", clump_count_range="24-36"):
    """Character-agnostic prompt for 8K edit_mode pixel-locked 4-view cross-view clump Color-ID maps."""
    return (
        f"STRICT PIXEL-LOCKED COLOR-ID RECOLOR OVERLAY of {character_name}'s exact 4-view hair turnaround "
        f"(Front | Left | Back | Right). Keep every hair silhouette, bang tip, ear opening, curl, and overlap order "
        f"at its EXACT pixel coordinates. Replace shading with flat, 100% unshaded solid saturated clump colors "
        f"({clump_count_range} clean game-ready 3D clumps, merging micro-strokes), assigning the EXACT SAME RGB color "
        f"to the same physical clump across all 4 views, separated by crisp uniform 2px black lines; render bare face, "
        f"eyes, ears, and neck in flat neutral light grey (#C8C8C8) on pure solid white (#FFFFFF) with zero text."
    )


def build_spec_iteration_rules():
    """Return canonical non-negotiable rules for Strict Spec-Only stylized hair authoring."""
    return (
        "0. Offer the 3 Construction Methods as a Choice when the user has not specified one: "
        "(A) LAYERED_CLUMPS — 100% individual volumetric nu=5 Big/Medium/Small clumps for maximum 3D depth & per-lock physics; "
        "(B) SCULPTED_SHEETS — HoYoverse-style smooth closed multi-tip sheets (strand_relief_mm=0, clean low-seam UVs) + "
        "minimal accent locks, ideal for artists who want to hand-paint/texture-paint over a clean shell or hit low mobile budgets; "
        "(C) HYBRID_SHEETS (recommended default) — relief-sculpted crown/parting/nape sheets (zero crown zippers) + rounded "
        "nu=5 hero clumps for bangs, ear framing, side waves, and wide crossing ribbons.",
        "1. Always inspect the full 11-sheet review suite + 8-view turntable_8view.png (000..315 deg Cel & Clay) on every pass "
        "(no stripped quick mode): five_view_comparison.png, crown_parting_closeup.png, exploded_6_layers_assembly.png, "
        "exploded_6_layers_isolated.png, isolated_vs_sheet2_side_by_side.png, isolated_diff_6layer.png, "
        "silhouette_diff_4view.png, traced_rails_overlay.png, id_matte_4view.png, and individual_locks_both_sides.png.",
        "2. Follow the Two-Stage Authoring Workflow: "
        "(Stage A — Exploded Layer Structure) align L1 -> L6 via isolated_diff_6layer.png (64 px grid) against the "
        "exploded 6-layer reference (gpt-image-2.5-sunburst pack) without inflating Cyan excess; "
        "(Stage B — Mandatory Final Turnaround Volume & Gate-Zero Polish Pass) once L1..L6 structure is locked, "
        "ALWAYS run a final pass balancing combined hem volume, bangs, and likeness against the original turnaround "
        "(five_view_comparison.png + silhouette_diff_4view.png) while keeping L1..L6 structure intact.",
        "3. Always author a hairstyle-accurate parting guide (PARTING_LINE, WHORL, or PARTING_AND_WHORL with "
        "seat_mode='scalp_valley' or 'layered') plus root_anchor='hairline' on nape/sideburn under-layers so zero roots float or knot.",
        "4. Never mirror left and right locks identically (no robotic img_w - x copy-mirroring); break symmetry "
        "organically across curl heights, wave phases, strand widths, and tip directions to match natural anime hair.",
        "5. Anchor forehead bangs strictly along the front crown/parting (t in [0.0, 0.35]) with natural layered "
        "coverage across the brow span (no wide dark scalp notch over either eye).",
        "6. For curled lower tips (L2/L5/L6), use tip_density_bias (0.3-0.55) to concentrate existing samples_v "
        "rings into the curled bottom third (zero extra tris), plus curl_belly_scale (1.15-1.38) and tangent-aligned "
        "curl_roll_deg / curl_twist_deg so curled ends form smooth rounded anime spiral bellies instead of sharp J-hooks. "
        "Never leave detached skinny 3-7 px edge-on wires floating off upper crown/sides (keep outer wisps plump, 18-30 px, gravity-hugging).",
        "7. Hard Gate-Zero Exit Check: NEVER finish on a build with hard_gates.passed == False. Always clear every "
        "failure (0 anatomy hits, 0 mirrored pairs, 0/0/0/0 roots, <= 2.5 mm root gap, <= 4.5 mm crown_root_gap in scalp_valley, "
        "0 open edges, 0 UV degen, within triangle budget) and re-run a final clean 11-sheet + 8-view build before reporting completion.",
        "8. Reference-Exact Lock Placement & Zero Unintended Slicing: For hero locks visible in a cardinal reference view "
        "(000/090/180/270), prefer exact 2D reference edge rails (left_px + right_px, optionally paired with side_profile_px or "
        "radial depths_mm) on mode='spline_3d' rather than blind 3D points_xyz guesses. Inspect audit['id_matte_fragments'] on "
        "every pass: tag intentional X-crossings with allows_crossing=true and eliminate unintended sideways slices where a "
        "neighboring lock splits a continuous strand into disconnected fragments.",
        "9. Whole-Head Structure Fidelity — Never Patch Only One Side: Outer silhouette IoU and zero sliced fragments NEVER "
        "excuse oversized un-subdivided slabs or asymmetric detail where one side has layered reference-traced locks and the "
        "opposite side or side profiles are left as stiff flat wedges or blank under-shells. Inspect audit['map_structure_fidelity'] "
        "across BOTH halves (left/right) of ALL four cardinal views (000/090/180/270): resolve every flagged slab_merge and apply "
        "reference-edge spline_3d uniformly across all major visible regions on all sides.",
    )

