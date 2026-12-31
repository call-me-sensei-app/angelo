# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Character Studio corner-card bridge for GNM Realistic Human Head & Body actions."""

import time

import bpy

from ... import char_studio_card as card_mod, v260_card_ctx
from ...ui_text import iface_, n_, plural_
from . import card_section as sec
from .ops import apply_gnm_head_studio
from .ops_v410 import read_head_meta
from .sliders_spec import SLIDER_BY_NAME, SLIDER_SPECS

_MSG_NO_MESH = n_("Select a local editable mesh object first")
_MSG_NEED_PHOTOS = n_("Pick at least one portrait photo first")
_MSG_HEAD_GEN = n_("Generated {name}")
_MSG_HEAD_GEN_SUM = n_("OpenXR {oxr} | ARKit {ark} | 7 UDIMs")
_MSG_PORTRAIT_OK = n_("Built portrait head {name}")
_MSG_PBR_OK = n_("Baked 4-map Skin PBR ({res}px)")
_MSG_HEAD_UPD = n_("Updated identity on {name}")
_MSG_HEAD_UPD_SUM = n_("Preset: {preset}")
_MSG_HEAD_SYNC = n_("Synced {count} shapes")
_MSG_HEAD_STITCH = n_("Stitched {count} neck verts")
_MSG_HEAD_GAP = n_("Max gap {gap} mm")
_MSG_HEAD_STABILIZE = n_("Stabilized {channels} face channels")
_MSG_HEAD_STABILIZE_SAME = n_("Already stabilized with current settings")
_MSG_HEAD_STABILIZE_SUM = n_("-{pct:.1f}% jitter · {kept}/{total} blinks kept")
_MSG_HEAD_STABILIZE_SUM_NOBLINK = n_("-{pct:.1f}% jitter · no blink events detected")
_MSG_HEAD_STABILIZE_INC = n_("Jitter +{pct:.1f}% · {kept}/{total} blinks kept")
_MSG_HEAD_STABILIZE_INC_NOBLINK = n_("Jitter +{pct:.1f}% · no blink events detected")
_MSG_HEAD_PREVIEW_RAW = n_("Previewing raw face take ({action})")
_MSG_HEAD_PREVIEW_SMOOTH = n_("Previewing stabilized face take ({action})")
_MSG_HEAD_REVERT_FACE = n_("Reverted face animation to raw ({action})")
_MSG_HEAD_NEED_BODY = n_("Select the head and target body mesh.")
_MSG_HEAD_PACK_OK = n_("Installed Google GNM v4.0 (17.8K)")
_MSG_BODY_PACK_OK = n_("Installed Google GNM Body v4.0 (37K)")
_MSG_HEAD_PACK_STARTED = n_("Started GNM Head v4.0 download…")
_MSG_BODY_PACK_STARTED = n_("Started GNM Body v4.0 download…")
_MSG_PACK_VERIFY_PENDING = n_("Apache-2.0 · SHA-256 verified on completion")
_MSG_HEAD_PACK_SUM = n_("SHA-256 verified · Apache-2.0")
_MSG_NEED_LICENCE = n_("Accept the Apache-2.0 licence before downloading.")
_MSG_BODY_GEN = n_("Generated {name}")
_MSG_BODY_GEN_SUM = n_("OpenXR {oxr} | 64 controls + {twist} twist")
_MSG_BODY_UPD = n_("Updated body on {name}")
_MSG_BODY_UPD_SUM = n_("Height {h} m · {bones} bones refit")
_MSG_MM_APPLIED = n_("Applied {slider} ({mm:+.1f} mm)")
_MSG_MM_SUM = n_("Version {ver} · max shift {shift:.1f} mm")
_MSG_REVERTED = n_("Reverted {name} to {ver}")
_MSG_GROOM_OK = n_("Groomed {count} facial hair strands")
_MSG_GROOM_REMOVED = n_("Removed facial hair from {name}")
_MSG_GROOM_SUM = n_("{preset} · {mode}")
_MSG_SIDE_L = n_("Left")
_MSG_SIDE_R = n_("Right")
_MSG_SLIDER_SIDE = n_("{slider} ({side})")
_MSG_FH_CHIP = n_("{preset} · {mode}")

_PHASE_LABELS = {
    "downloading": n_("downloading"),
    "verifying": n_("verifying SHA-256"),
    "installing": n_("installing"),
    "preparing": n_("preparing"),
    "failed": n_("failed"),
    "cancelled": n_("cancelled"),
}
_ERR_LABELS = {
    "offline": n_("offline mode is active"),
    "network": n_("network error"),
    "checksum": n_("checksum mismatch"),
    "space": n_("insufficient disk space"),
    "io": n_("disk I/O error"),
}

HEAD_ACTIONS = frozenset({
    "gnm_generate_head", "gnm_update_head", "gnm_sync_openxr", "gnm_stitch_neck", "gnm_stabilize_face",
    "gnm_pick_portrait", "gnm_photo_to_head", "gnm_bake_skin_pbr",
    "gnm_apply_mm", "gnm_revert_head", "gnm_reset_base",
    "gnm_groom_facial_hair", "gnm_clear_facial_hair",
    "gnm_download_pack", "gnm_generate_body", "gnm_update_body", "gnm_download_body",
})


def read_gnm_head_snapshot(obj) -> tuple[bool, str, int, tuple, int, str]:
    """Read compact live metadata from the active head mesh for the Character Studio card."""
    if obj is None or obj.type != "MESH":
        return False, "", 0, (), 0, ""
    meta = read_head_meta(obj)
    if not meta:
        return False, "", 0, (), 0, ""
    ver = str(meta.get("active_version") or "v001")
    sliders = meta.get("sliders_mm") or {}
    s_pairs = tuple(sorted((str(k), round(float(v), 2)) for k, v in sliders.items() if abs(float(v)) > 1e-6))
    pbr = meta.get("pbr_maps") or {}
    pbr_res = int(pbr.get("resolution") or 0) if isinstance(pbr, dict) else 0
    fh = meta.get("facial_hair") or {}
    fh_sum = ""
    if isinstance(fh, dict) and int(fh.get("total_strands") or 0) > 0:
        p_key = str(fh.get("preset") or "")
        m_key = str(fh.get("output_mode") or "CURVES")
        p_lbl = iface_(dict(sec.GNM_FACIAL_HAIR_CHOICES).get(p_key, p_key))
        m_lbl = iface_(dict(sec.GNM_FH_OUTPUT_CHOICES).get(m_key, m_key))
        fh_sum = iface_(_MSG_FH_CHIP, preset=p_lbl, mode=m_lbl)
    return True, ver, len(s_pairs), s_pairs, pbr_res, fh_sum


def poll_gnm_pack_snapshot(cache):
    """Lightweight throttled GNM Head/Body install & background download status (no SHA-256 hashing)."""
    now = time.monotonic()
    if (now - float(cache.get("ts", 0.0))) > 2.5 or cache.get("was_running"):
        head_ok = False
        body_ok = False
        try:
            from .body_model import resolve_gnm_body_pack_status
            bst = resolve_gnm_body_pack_status(verify_hash=False)
            body_ok = bool(bst.get("installed"))
            head_ok = bool(bst.get("head_installed"))
        except Exception:
            try:
                from .model import resolve_gnm_pack_status
                head_ok = bool(resolve_gnm_pack_status(verify_hash=False).get("installed"))
            except Exception:
                pass
        cache["head_ok"] = head_ok
        cache["body_ok"] = body_ok
        cache["ts"] = now

    setup_running = False
    setup_failed = False
    setup_status = ""
    try:
        from ... import motion_setup
        su = (
            motion_setup.current("gnm_body")
            or motion_setup.current("gnm_head")
            or motion_setup.latest("gnm_body")
            or motion_setup.latest("gnm_head")
        )
        if su is not None:
            st = su.state or {}
            ph = str(st.get("phase") or "downloading")
            pack_lbl = iface_("GNM Body") if getattr(su, "pack", "") == "gnm_body" else iface_("GNM Head")
            if su.running():
                setup_running = True
                done_b = int(st.get("done") or 0)
                tot_b = int(st.get("total") or 0)
                if ph == "downloading" and tot_b > 0:
                    pct = min(100, int(round(100.0 * done_b / tot_b)))
                    setup_status = iface_("Downloading {pack} ({pct}%)…", pack=pack_lbl, pct=pct)
                else:
                    ph_lbl = iface_(_PHASE_LABELS.get(ph, ph))
                    setup_status = iface_("Setting up {pack} ({phase})…", pack=pack_lbl, phase=ph_lbl)
            elif ph == "failed":
                setup_failed = True
                raw_err = str(st.get("error") or "io")
                err_lbl = iface_(_ERR_LABELS.get(raw_err, raw_err))
                setup_status = iface_("{pack} download failed ({err})", pack=pack_lbl, err=err_lbl)
            elif ph == "cancelled":
                setup_failed = True
                setup_status = iface_("{pack} download cancelled", pack=pack_lbl)
    except Exception:
        pass
    cache["was_running"] = setup_running
    return bool(cache.get("head_ok")), bool(cache.get("body_ok")), setup_running, setup_failed, setup_status


def _neighbor_keep_keys(base_slider: str) -> list[str]:
    sp = SLIDER_BY_NAME.get(base_slider)
    if sp is None:
        return []
    grp = sp["group"]
    return [s["name"] for s in SLIDER_SPECS if s["group"] == grp and s["name"] != base_slider][:3]


def apply_head_card_action(action, scene, layer, obj, body, params, undo_push):
    """Execute one Character Studio Head & Body card action and return a card receipt tuple."""
    p = dict(params or {})
    live_ctx = v260_card_ctx.LiveCardContext(scene, layer)
    try:
        if action == "gnm_pick_portrait":
            if hasattr(bpy.ops, "angelo") and hasattr(bpy.ops.angelo, "char_studio_pick_portrait"):
                bpy.ops.angelo.char_studio_pick_portrait("INVOKE_DEFAULT")
            return True, card_mod.INFO_KIND, "", ""

        if action in ("gnm_download_pack", "gnm_download_body"):
            if not p.get("gnm_accept_licence"):
                return False, card_mod.ERROR_KIND, iface_(_MSG_NEED_LICENCE), ""
            from ..mocap_studio.capture.gate import default_gate
            grant = default_gate().mint_user_grant("model_download", ttl_s=60.0)
            try:
                from ... import motion_install, motion_setup
                base = motion_install.root()
                if base is not None:
                    pack_key = "gnm_body" if action == "gnm_download_body" else "gnm_head"
                    motion_setup.begin(base, pack_key, None, {"apache-2.0": True})
                    started_lbl = _MSG_BODY_PACK_STARTED if action == "gnm_download_body" else _MSG_HEAD_PACK_STARTED
                    return True, card_mod.INFO_KIND, iface_(started_lbl), iface_(_MSG_PACK_VERIFY_PENDING)
                pack_kind = "BODY" if action == "gnm_download_body" else "HEAD"
                rec = apply_gnm_head_studio(live_ctx, {
                    "kind": "gnm_head_studio", "target": None,
                    "parameters": {"operation": "DOWNLOAD_PACK", "pack": pack_kind},
                })
                if not rec.get("ok"):
                    return False, card_mod.ERROR_KIND, str(rec.get("message") or rec.get("error") or action), ""
                ok_lbl = _MSG_BODY_PACK_OK if action == "gnm_download_body" else _MSG_HEAD_PACK_OK
                return True, card_mod.INFO_KIND, iface_(ok_lbl), iface_(_MSG_HEAD_PACK_SUM)
            finally:
                default_gate().revoke(grant.grant_id)

        if action == "gnm_photo_to_head":
            photos = [str(x).strip() for x in (p.get("gnm_portrait_paths") or ()) if str(x or "").strip()][:5]
            if not photos:
                return False, card_mod.ERROR_KIND, iface_(_MSG_NEED_PHOTOS), ""
            rec = apply_gnm_head_studio(live_ctx, {
                "kind": "gnm_head_studio", "target": None,
                "parameters": {
                    "operation": "PHOTO_TO_HEAD",
                    "head_name": "Angelo_GNM_Head",
                    "photo_paths": photos,
                    "shape_standard": str(p.get("gnm_standard", "BOTH")),
                    "neutralize_expression": bool(p.get("gnm_neutralize_expr", True)),
                    "bake_pbr": bool(p.get("gnm_bake_pbr", True)),
                    "pbr_resolution": int(p.get("gnm_pbr_res", 1024)),
                },
            })
            if not rec.get("ok"):
                return False, card_mod.ERROR_KIND, str(rec.get("message") or rec.get("error") or action), ""
            undo_push(iface_("Build Portrait Head"))
            det = rec.get("details") or {}
            pbr_d = det.get("pbr_maps") or {}
            views = int(det.get("accepted_views") or len(photos))
            if isinstance(pbr_d, dict) and pbr_d.get("resolution"):
                sub = plural_(views, "{views} view · Skin PBR {res}px", "{views} views · Skin PBR {res}px", views=views, res=int(pbr_d["resolution"]))
            else:
                sub = plural_(views, "{views} view fitted", "{views} views fitted", views=views)
            return True, card_mod.INFO_KIND, iface_(_MSG_PORTRAIT_OK, name=det.get("head_name", "Angelo_GNM_Head")), sub

        if action == "gnm_generate_body":
            rec = apply_gnm_head_studio(live_ctx, {
                "kind": "gnm_head_studio", "target": None,
                "parameters": {
                    "operation": "GENERATE_BODY",
                    "body_object": "Angelo_GNM_Body",
                    "preset": str(p.get("gnm_preset", "NEUTRAL_ADULT")),
                    "shape_standard": str(p.get("gnm_standard", "OPENXR_68")),
                    "gender_spectrum": float(p.get("gnm_gender", 0.0)),
                    "body": {
                        "height_m": float(p.get("gnm_body_height_m", 1.71)),
                        "build": float(p.get("gnm_body_build", 0.0)),
                        "preview_green": bool(p.get("gnm_preview_green", False)),
                    },
                },
            })
            if not rec.get("ok"):
                return False, card_mod.ERROR_KIND, str(rec.get("message") or rec.get("error") or action), ""
            undo_push(iface_("Generate GNM Full Body"))
            det = rec.get("details") or {}
            return (
                True, card_mod.INFO_KIND,
                iface_(_MSG_BODY_GEN, name=det.get("body_name", "Angelo_GNM_Body")),
                iface_(_MSG_BODY_GEN_SUM, oxr=det.get("openxr68_keys", 0), twist=det.get("twist_helper_bones", 0)),
            )

        if action == "gnm_update_body":
            if obj is None:
                return False, card_mod.ERROR_KIND, iface_(_MSG_NO_MESH), ""
            rec = apply_gnm_head_studio(live_ctx, {
                "kind": "gnm_head_studio", "target": None,
                "parameters": {
                    "operation": "UPDATE_BODY",
                    "body_object": obj.name,
                    "preset": str(p.get("gnm_preset", "NEUTRAL_ADULT")),
                    "gender_spectrum": float(p.get("gnm_gender", 0.0)),
                    "body": {
                        "height_m": float(p.get("gnm_body_height_m", 1.71)),
                        "build": float(p.get("gnm_body_build", 0.0)),
                        "preview_green": bool(p.get("gnm_preview_green", False)),
                    },
                },
            })
            if not rec.get("ok"):
                return False, card_mod.ERROR_KIND, str(rec.get("message") or rec.get("error") or action), ""
            undo_push(iface_("Update GNM Body"))
            det = rec.get("details") or {}
            return (
                True, card_mod.INFO_KIND,
                iface_(_MSG_BODY_UPD, name=det.get("body_name", obj.name)),
                iface_(_MSG_BODY_UPD_SUM, h=f"{float(det.get('actual_height_m', 0.0)):.2f}", bones=det.get("bones_refit", 0)),
            )

        if action == "gnm_generate_head":
            rec = apply_gnm_head_studio(live_ctx, {
                "kind": "gnm_head_studio", "target": None,
                "parameters": {
                    "operation": "GENERATE_HEAD",
                    "head_name": "Angelo_GNM_Head",
                    "preset": str(p.get("gnm_preset", "NEUTRAL_ADULT")),
                    "shape_standard": str(p.get("gnm_standard", "BOTH")),
                    "age": float(p.get("gnm_age", 0.0)),
                    "gender_spectrum": float(p.get("gnm_gender", 0.0)),
                    "jaw_width": float(p.get("gnm_jaw", 0.0)),
                    "nose_bridge": float(p.get("gnm_nose", 0.0)),
                },
            })
            if not rec.get("ok"):
                return False, card_mod.ERROR_KIND, str(rec.get("message") or rec.get("error") or action), ""
            undo_push(iface_("Generate Human Head"))
            det = rec.get("details") or {}
            return (
                True, card_mod.INFO_KIND,
                iface_(_MSG_HEAD_GEN, name=det.get("head_name", "Angelo_GNM_Head")),
                iface_(_MSG_HEAD_GEN_SUM, oxr=det.get("openxr68_keys", 0), ark=det.get("arkit52_keys", 0)),
            )

        if obj is None:
            return False, card_mod.ERROR_KIND, iface_(_MSG_NO_MESH), ""

        if action == "gnm_bake_skin_pbr":
            photos = [str(x).strip() for x in (p.get("gnm_portrait_paths") or ()) if str(x or "").strip()][:5]
            if not photos:
                return False, card_mod.ERROR_KIND, iface_(_MSG_NEED_PHOTOS), ""
            rec = apply_gnm_head_studio(live_ctx, {
                "kind": "gnm_head_studio", "target": None,
                "parameters": {
                    "operation": "BAKE_SKIN_PBR",
                    "head_name": obj.name,
                    "photo_paths": photos,
                    "pbr_resolution": int(p.get("gnm_pbr_res", 1024)),
                },
            })
            if not rec.get("ok"):
                return False, card_mod.ERROR_KIND, str(rec.get("message") or rec.get("error") or action), ""
            undo_push(iface_("Bake Skin PBR"))
            det = rec.get("details") or {}
            pct = int(round(100.0 * float(det.get("observed_uv_frac", det.get("visible_uv_frac", 0.0)))))
            return (
                True, card_mod.INFO_KIND,
                iface_(_MSG_PBR_OK, res=int(det.get("resolution", 1024))),
                plural_(int(det.get("views_used", 1)), "{views} view · {pct}% observed", "{views} views · {pct}% observed", views=int(det.get("views_used", 1)), pct=pct),
            )

        if action == "gnm_update_head":
            rec = apply_gnm_head_studio(live_ctx, {
                "kind": "gnm_head_studio", "target": None,
                "parameters": {
                    "operation": "UPDATE_IDENTITY",
                    "head_name": obj.name,
                    "preset": str(p.get("gnm_preset", "NEUTRAL_ADULT")),
                    "age": float(p.get("gnm_age", 0.0)),
                    "gender_spectrum": float(p.get("gnm_gender", 0.0)),
                    "jaw_width": float(p.get("gnm_jaw", 0.0)),
                    "nose_bridge": float(p.get("gnm_nose", 0.0)),
                },
            })
            if not rec.get("ok"):
                return False, card_mod.ERROR_KIND, str(rec.get("message") or rec.get("error") or action), ""
            undo_push(iface_("Update Head Identity"))
            det = rec.get("details") or {}
            preset_key = det.get("preset", p.get("gnm_preset", ""))
            preset_lbl = iface_(dict(sec.GNM_PRESET_CHOICES).get(preset_key, str(preset_key)))
            return (
                True, card_mod.INFO_KIND,
                iface_(_MSG_HEAD_UPD, name=det.get("head_name", obj.name)),
                iface_(_MSG_HEAD_UPD_SUM, preset=preset_lbl),
            )

        if action == "gnm_sync_openxr":
            rec = apply_gnm_head_studio(live_ctx, {
                "kind": "gnm_head_studio", "target": None,
                "parameters": {"operation": "BRIDGE_OPENXR_ARKIT", "head_name": obj.name, "shape_standard": "ARKIT_52"},
            })
            if not rec.get("ok"):
                return False, card_mod.ERROR_KIND, str(rec.get("message") or rec.get("error") or action), ""
            undo_push(iface_("Sync OpenXR 68 <-> ARKit 52"))
            det = rec.get("details") or {}
            return True, card_mod.INFO_KIND, iface_(_MSG_HEAD_SYNC, count=det.get("updated", 0)), str(det.get("direction", ""))

        if action == "gnm_stabilize_face":
            is_body_mode = str(p.get("gnm_mode", "HEAD")).upper() == "BODY"
            target_param = {"body_object": obj.name} if is_body_mode else {"head_name": obj.name}
            rec = apply_gnm_head_studio(live_ctx, {
                "kind": "gnm_head_studio", "target": None,
                "parameters": {
                    "operation": "STABILIZE_FACE",
                    **target_param,
                    "smoothing": str(p.get("gnm_face_preset", "ADAPTIVE")).upper(),
                    "smoothing_strength": float(p.get("gnm_face_strength", 1.0)),
                    "source": "AUTO",
                },
            })
            if not rec.get("ok"):
                return False, card_mod.ERROR_KIND, str(rec.get("message") or rec.get("error") or action), ""
            det = rec.get("details") or {}
            if det.get("already_smoothed"):
                return True, card_mod.INFO_KIND, iface_(_MSG_HEAD_STABILIZE_SAME), str(det.get("action") or "")
            undo_push(iface_("Stabilize Face Animation"))
            pct = float(det.get("jitter_reduction_pct", 0.0))
            b_kept = int(det.get("blink_peaks_preserved", 0))
            b_tot = int(det.get("blink_peaks_total", 0))
            if pct >= 0.0:
                summary = (
                    iface_(_MSG_HEAD_STABILIZE_SUM, pct=pct, kept=b_kept, total=b_tot)
                    if b_tot > 0
                    else iface_(_MSG_HEAD_STABILIZE_SUM_NOBLINK, pct=pct)
                )
            else:
                summary = (
                    iface_(_MSG_HEAD_STABILIZE_INC, pct=abs(pct), kept=b_kept, total=b_tot)
                    if b_tot > 0
                    else iface_(_MSG_HEAD_STABILIZE_INC_NOBLINK, pct=abs(pct))
                )
            return True, card_mod.INFO_KIND, iface_(_MSG_HEAD_STABILIZE, channels=det.get("channels_smoothed", 0)), summary

        if action == "gnm_toggle_face_raw":
            from ..mocap_studio.blender.apply import toggle_face_raw_preview
            arm_p = obj.parent if (obj.parent is not None and obj.parent.type == "ARMATURE") else None
            t_res = toggle_face_raw_preview(obj, arm_obj=arm_p)
            if not t_res.get("ok"):
                return False, card_mod.ERROR_KIND, str(t_res.get("error") or action), ""
            msg_key = _MSG_HEAD_PREVIEW_RAW if t_res.get("mode") == "RAW" else _MSG_HEAD_PREVIEW_SMOOTH
            return True, card_mod.INFO_KIND, iface_(msg_key, action=str(t_res.get("active_action") or "")), ""

        if action == "gnm_revert_face":
            is_body_mode = str(p.get("gnm_mode", "HEAD")).upper() == "BODY"
            target_param = {"body_object": obj.name} if is_body_mode else {"head_name": obj.name}
            rec = apply_gnm_head_studio(live_ctx, {
                "kind": "gnm_head_studio", "target": None,
                "parameters": {"operation": "STABILIZE_FACE", **target_param, "revert_raw": True},
            })
            if not rec.get("ok"):
                return False, card_mod.ERROR_KIND, str(rec.get("message") or rec.get("error") or action), ""
            undo_push(iface_("Revert Face Animation to Raw"))
            det = rec.get("details") or {}
            return True, card_mod.INFO_KIND, iface_(_MSG_HEAD_REVERT_FACE, action=str(det.get("active_action") or "")), ""

        if action == "gnm_apply_mm":
            base_key = str(p.get("gnm_mm_slider") or "jaw_width")
            side = str(p.get("gnm_mm_side") or "BOTH").upper()
            sp = SLIDER_BY_NAME.get(base_key)
            if sp and sp.get("unilateral") and side in ("LEFT", "RIGHT"):
                sl_key = f"{base_key}_{side.lower()}"
            else:
                sl_key = base_key
                side = "BOTH"
            sl_val = float(p.get("gnm_mm_val", 0.0))
            keep_keys = _neighbor_keep_keys(base_key) if bool(p.get("gnm_pin_neighbors", False)) else []
            rec = apply_gnm_head_studio(live_ctx, {
                "kind": "gnm_head_studio", "target": None,
                "parameters": {
                    "operation": "EDIT_SLIDERS_MM",
                    "head_name": obj.name,
                    "sliders_mm": {sl_key: sl_val},
                    "keep_sliders": keep_keys,
                },
            })
            if not rec.get("ok"):
                return False, card_mod.ERROR_KIND, str(rec.get("message") or rec.get("error") or action), ""
            undo_push(iface_("Millimeter Head Sculpt"))
            det = rec.get("details") or {}
            # Display exact achieved/applied mm and localized human control name (never raw snake_case!)
            actual_mm = float((det.get("applied_sliders_mm") or {}).get(sl_key, sl_val))
            sl_lbl = iface_(sec.GNM_SLIDER_LABELS.get(base_key, base_key))
            if side == "LEFT":
                sl_lbl = iface_(_MSG_SLIDER_SIDE, slider=sl_lbl, side=iface_(_MSG_SIDE_L))
            elif side == "RIGHT":
                sl_lbl = iface_(_MSG_SLIDER_SIDE, slider=sl_lbl, side=iface_(_MSG_SIDE_R))
            return (
                True, card_mod.INFO_KIND,
                iface_(_MSG_MM_APPLIED, slider=sl_lbl, mm=actual_mm),
                iface_(_MSG_MM_SUM, ver=det.get("version_id", "v002"), shift=float(det.get("max_vertex_shift_mm", 0.0))),
            )

        if action in ("gnm_revert_head", "gnm_reset_base"):
            ver_req = "BASE" if action == "gnm_reset_base" else "PREV"
            rec = apply_gnm_head_studio(live_ctx, {
                "kind": "gnm_head_studio", "target": None,
                "parameters": {
                    "operation": "HISTORY_REVERT",
                    "head_name": obj.name,
                    "version_id": ver_req,
                },
            })
            if not rec.get("ok"):
                return False, card_mod.ERROR_KIND, str(rec.get("message") or rec.get("error") or action), ""
            undo_push(iface_("Revert Head Version"))
            det = rec.get("details") or {}
            return (
                True, card_mod.INFO_KIND,
                iface_(_MSG_REVERTED, name=obj.name, ver=det.get("reverted_to", "v001")),
                str(det.get("label", "")),
            )

        if action in ("gnm_groom_facial_hair", "gnm_clear_facial_hair"):
            fh_preset = "NONE" if action == "gnm_clear_facial_hair" else str(p.get("gnm_facial_hair_preset") or "BROWS_LASHES").upper()
            fh_out = str(p.get("gnm_facial_hair_output") or "CURVES").upper()
            tone_key = str(p.get("gnm_facial_hair_tone") or "AUTO").upper()
            tone_rgb = sec.GNM_FH_TONE_RGB.get(tone_key)
            fh_params = {
                "operation": "GROOM_FACIAL_HAIR",
                "head_name": obj.name,
                "facial_hair_preset": fh_preset,
                "facial_hair_output": fh_out,
                "remove_facial_hair": fh_preset == "NONE",
            }
            if tone_rgb is not None:
                fh_params["facial_hair_color"] = list(tone_rgb)
            rec = apply_gnm_head_studio(live_ctx, {
                "kind": "gnm_head_studio", "target": None,
                "parameters": fh_params,
            })
            if not rec.get("ok"):
                return False, card_mod.ERROR_KIND, str(rec.get("message") or rec.get("error") or action), ""
            undo_push(iface_("Groom 3D Facial Hair"))
            det = rec.get("details") or {}
            if fh_preset == "NONE":
                return True, card_mod.INFO_KIND, iface_(_MSG_GROOM_REMOVED, name=obj.name), ""
            preset_lbl = iface_(dict(sec.GNM_FACIAL_HAIR_CHOICES).get(fh_preset, fh_preset))
            mode_lbl = iface_(dict(sec.GNM_FH_OUTPUT_CHOICES).get(fh_out, fh_out))
            return (
                True, card_mod.INFO_KIND,
                iface_(_MSG_GROOM_OK, count=int(det.get("total_strands", 0))),
                iface_(_MSG_GROOM_SUM, preset=preset_lbl, mode=mode_lbl),
            )

        if action == "gnm_stitch_neck":
            if body is None:
                return False, card_mod.ERROR_KIND, iface_(_MSG_HEAD_NEED_BODY), ""
            rec = apply_gnm_head_studio(live_ctx, {
                "kind": "gnm_head_studio", "target": None,
                "parameters": {"operation": "STITCH_NECK_SEAM", "head_name": obj.name, "body_object": body.name},
            })
            if not rec.get("ok"):
                return False, card_mod.ERROR_KIND, str(rec.get("message") or rec.get("error") or action), ""
            undo_push(iface_("Stitch Neck Seam"))
            det = rec.get("details") or {}
            return (
                True, card_mod.INFO_KIND,
                iface_(_MSG_HEAD_STITCH, count=det.get("stitched_verts", 0)),
                iface_(_MSG_HEAD_GAP, gap=det.get("max_gap_mm", 0.0)),
            )
    except Exception as exc:  # noqa: BLE001 — card_host boundary must never crash the draw/event loop
        return False, card_mod.ERROR_KIND, str(exc), ""
    return False, card_mod.ERROR_KIND, str(action), ""
