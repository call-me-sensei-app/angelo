# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Light Mixer & Gobos/IES Blender operators, card source, and chat + menu registration.

Reachable from ``+ -> Render -> Light Mixer & Gobos`` and F3 search via ``angelo.light_mixer_card``.
"""

import bpy

from . import (
    card_host,
    card_keep_clear,
    card_scene,
    chat_destinations,
    light_mixer_card as card_mod,
    light_mixer_engine as eng,
)
from .light_mixer_spec import GOBO_PATTERNS, GOBO_PROP, TINT_PRESET_RGB
from .studios.cine_camera import card_section as cine_sec
from .ui_text import iface_, n_, plural_, rpt_

TITLE = n_("Light Mixer & Camera")
WHY = n_("Adjust per-light exposure, color tint, Gobo/IES, plus physical EV100/Kelvin camera, perspective match, relighting & motion rigs")
GLYPH = "light_mixer"

_MSG_EV = n_("Updated {group} to {ev:+.2f} EV.")
_MSG_TINT = n_("Updated {group} color tint to {tint}.")
_MSG_SOLO = n_("Toggled Solo on {group}.")
_MSG_MUTE = n_("Toggled Mute on {group}.")
_MSG_RESET = n_("Reset Light Mixer channels and restored baseline lights.")
_MSG_GOBO_OK = n_("Applied {pattern} Gobo/IES projector to {light}.")
_MSG_GOBO_CLEARED = n_("Cleared Gobo/IES projector on {light}.")
_MSG_NEED_LIGHT = n_("Select a Light object in the 3D view.")
_MSG_LINKED = n_("Cannot modify Light Mixer on a linked scene.")
_MSG_LINKED_LIGHT = n_("Cannot modify Gobo/IES on a linked light.")
_MSG_CAM_NEED_BACKPLATE = n_("Enter a backplate image path first for perspective match or relighting.")
_MSG_CAM_NEED_TARGET = n_("Select a target object in the 3D view for this camera rig.")
_MSG_CAM_EV_OK = n_("Applied physical exposure and white balance.")
_MSG_CAM_LVL_OK = n_("Leveled camera verticals (2-point tilt-shift).")
_MSG_CAM_RIG_ADD_OK = n_("Added camera motion rig.")
_MSG_CAM_RIG_BAKE_OK = n_("Baked camera rig motion to standalone keyframes.")
_MSG_CAM_RIG_REM_OK = n_("Removed camera motion rig.")
_MSG_CAM_RELIGHT_OK = n_("Matched scene lighting to backplate.")
_MSG_CAM_MATCH_OK = n_("Matched camera perspective and floor catcher.")

_TINT_CYCLE = (
    ("NEUTRAL", TINT_PRESET_RGB["NEUTRAL"]),
    ("WARM", TINT_PRESET_RGB["WARM"]),
    ("COOL", TINT_PRESET_RGB["COOL"]),
)


def _rgb_close(a, b, tol=0.05):
    return all(abs(float(a[i]) - float(b[i])) <= tol for i in range(3))


def _classify_tint(rgb):
    if not rgb or len(rgb) < 3:
        return "NEUTRAL"
    for preset in ("NEUTRAL", "WARM", "COOL"):
        if _rgb_close(rgb, TINT_PRESET_RGB[preset]):
            return preset
    r, g, b = float(rgb[0]), float(rgb[1]), float(rgb[2])
    if max(abs(r - 1.0), abs(g - 1.0), abs(b - 1.0)) <= 0.04:
        return "NEUTRAL"
    if r - b > 0.08 and g >= b:
        return "WARM"
    if b - r > 0.08 and g >= r:
        return "COOL"
    return "CUSTOM"


def _next_tint(cur_rgb):
    cur = _classify_tint(cur_rgb)
    order = [k for k, _ in _TINT_CYCLE]
    if cur not in order:
        return _TINT_CYCLE[0]
    nxt = (order.index(cur) + 1) % len(_TINT_CYCLE)
    return _TINT_CYCLE[nxt]


def _is_linked_id(datablock):
    return (
        datablock is not None
        and (getattr(datablock, "library", None) is not None or getattr(datablock, "override_library", None) is not None)
    )


def _active_light(scene, view_layer=None):
    """Return ONLY the active or selected LIGHT in ``scene`` (never silently pick an unrelated light)."""
    if view_layer is not None:
        obj = getattr(view_layer.objects, "active", None)
        if obj is not None and obj.type == "LIGHT" and obj.name in scene.objects:
            return obj
        for cand in view_layer.objects.selected:
            if cand.type == "LIGHT" and cand.name in scene.objects:
                return cand
    return None


class _LightMixerSource:
    """Undo-safe adapter binding ``LightMixerCard`` to live scene lights via ``card_scene``."""

    def __init__(self, scope=None):
        self.scope = scope
        self.card = None

    def _scene_and_layer(self, host=None):
        _window, scene, layer = card_scene.scene_and_layer(self.card, self.scope, host)
        return scene, layer

    def snapshot(self):
        scene, layer = self._scene_and_layer()
        if scene is None:
            return card_mod.Snapshot()
        store = eng.load_mixer_store(scene)
        channels = tuple(
            card_mod.MixerChannelItem(
                group=g,
                ev=float(store["channels"][g].get("ev", 0.0)),
                muted=bool(store["channels"][g].get("muted", False)),
                solo=bool(store["channels"][g].get("solo", False)),
                tint_preset=_classify_tint(store["channels"][g].get("tint")),
                tint_rgba=tuple(float(v) for v in (store["channels"][g].get("tint") or TINT_PRESET_RGB["NEUTRAL"])[:4]),
            )
            for g in store["order"]
        )
        light = _active_light(scene, layer)
        active_gobo = str(light.data.get(GOBO_PROP, "NONE")) if (light and light.data) else "NONE"
        tracked = [light] if light is not None else []
        vfx_ov_pct = 0.0
        vfx_plate = ""
        vfx_sc_cnt = sum(1 for o in scene.objects if getattr(o, "is_shadow_catcher", False))
        vfx_has_rig = "Angelo_VFX_LookDev_Rig" in bpy.data.collections
        try:
            from .studios.vfx_shot.ops import PLATE_META_PROP, _effective_base_resolution, _read_scene_json
            _bw, _bh, vfx_ov_pct = _effective_base_resolution(scene, getattr(scene, "camera", None))
            pm = _read_scene_json(scene, PLATE_META_PROP, {}) or {}
            vfx_plate = str(pm.get("image_name") or "")
        except Exception:
            pass
        cine_snap = {}
        try:
            cine_snap = cine_sec.read_cine_camera_snapshot(scene, layer)
        except Exception:
            cine_snap = {}
        return card_mod.Snapshot(
            channels=channels,
            active_light=light.name if light else "",
            active_gobo=active_gobo,
            render_engine=str(scene.render.engine),
            keep_clear=card_keep_clear.view_screen(tracked) if tracked else card_keep_clear.NOTHING,
            vfx_overscan_pct=float(vfx_ov_pct),
            vfx_shadow_catchers=int(vfx_sc_cnt),
            vfx_has_lookdev_rig=bool(vfx_has_rig),
            vfx_plate_name=vfx_plate,
            **cine_snap,
        )

    def apply(self, action, value, options, host=None):
        scene, layer = self._scene_and_layer(host)
        if scene is None:
            return False, "error", iface_(card_scene.SCENE_GONE), ""
        if _is_linked_id(scene):
            return False, "error", iface_(_MSG_LINKED), ""
        if action == "setup_groups":
            res = eng.setup_light_groups(scene, layer)
            eng.sync_compositor_light_mixer(scene, layer)
            bpy.ops.ed.undo_push(message="Setup Light Groups")  # i18n: Blender undo step label
            return True, "success", plural_(
                res["group_count"],
                "Configured {count} Light Mixer group.",
                "Configured {count} Light Mixer groups.",
            ), ""
        if action in ("ev_down", "ev_up", "ev_step"):
            store = eng.load_mixer_store(scene)
            if action == "ev_step":
                grp, _sep, step_s = str(value or "").rpartition("|")
                try:
                    delta = float(step_s)
                except ValueError:
                    return False, "error", str(value), ""
            else:
                grp, delta = value, (-0.5 if action == "ev_down" else 0.5)
            if grp not in store["channels"]:
                return False, "error", str(grp), ""
            ch = eng.set_channel(scene, grp, ev=float(store["channels"][grp].get("ev", 0.0)) + delta)
            eng.sync_compositor_light_mixer(scene, layer)
            bpy.ops.ed.undo_push(message=f"Light Mixer EV {grp}")  # i18n: Blender undo step label
            return True, "success", iface_(_MSG_EV).format(group=grp, ev=ch["ev"]), ""
        if action in ("cycle_tint", "set_tint"):
            store = eng.load_mixer_store(scene)
            if action == "set_tint":
                grp, _sep, preset = str(value or "").rpartition("|")
                preset = preset.upper()
                if grp not in store["channels"] or preset not in TINT_PRESET_RGB:
                    return False, "error", str(value), ""
                rgba = TINT_PRESET_RGB[preset]
            else:
                grp = value
                if grp not in store["channels"]:
                    return False, "error", str(grp), ""
                preset, rgba = _next_tint(store["channels"][grp].get("tint"))
            eng.set_channel(scene, grp, tint=rgba)
            eng.sync_compositor_light_mixer(scene, layer)
            bpy.ops.ed.undo_push(message=f"Light Mixer Tint {grp}")  # i18n: Blender undo step label
            tint_txt = iface_(card_mod.TINT_LABELS.get(preset, card_mod.TINT_NEUTRAL))
            return True, "success", iface_(_MSG_TINT).format(group=grp, tint=tint_txt), ""
        if action == "toggle_solo":
            eng.solo_group(scene, value)
            eng.sync_compositor_light_mixer(scene, layer)
            bpy.ops.ed.undo_push(message=f"Light Mixer Solo {value}")  # i18n: Blender undo step label
            return True, "success", iface_(_MSG_SOLO).format(group=value), ""
        if action == "toggle_mute":
            store = eng.load_mixer_store(scene)
            if value not in store["channels"]:
                return False, "error", str(value), ""
            eng.set_channel(scene, value, muted=not bool(store["channels"][value].get("muted", False)))
            eng.sync_compositor_light_mixer(scene, layer)
            bpy.ops.ed.undo_push(message=f"Light Mixer Mute {value}")  # i18n: Blender undo step label
            return True, "success", iface_(_MSG_MUTE).format(group=value), ""
        if action == "push_scene":
            res = eng.push_mixer_to_scene_lights(scene)
            eng.sync_compositor_light_mixer(scene, layer, neutral=True)
            bpy.ops.ed.undo_push(message="Push Light Mixer to Scene")  # i18n: Blender undo step label
            return True, "success", plural_(
                res["updated_count"],
                "Pushed mixer values to {count} scene light.",
                "Pushed mixer values to {count} scene lights.",
            ), ""
        if action == "reset_mixer":
            eng.reset_mixer(scene)
            eng.sync_compositor_light_mixer(scene, layer, neutral=True)
            bpy.ops.ed.undo_push(message="Reset Light Mixer")  # i18n: Blender undo step label
            return True, "success", iface_(_MSG_RESET), ""
        if action in ("apply_gobo", "clear_gobo"):
            light = _active_light(scene, layer)
            if light is None:
                return False, "error", iface_(_MSG_NEED_LIGHT), ""
            if _is_linked_id(light) or _is_linked_id(light.data):
                return False, "error", iface_(_MSG_LINKED_LIGHT), ""
            opts = options or {}
            pat = "NONE" if action == "clear_gobo" else opts.get("gobo_pattern", "WINDOW_BLINDS")
            eng.apply_gobo_ies_projector(
                light,
                pattern=pat,
                scale=float(opts.get("gobo_scale", 2.0)),
                contrast=float(opts.get("gobo_contrast", 0.75)),
                rotation_deg=float(opts.get("gobo_rotation", 0.0)),
                softness=float(opts.get("gobo_softness", 0.25)),
                enable=(pat != "NONE"),
            )
            bpy.ops.ed.undo_push(message=f"Gobo {pat}")  # i18n: Blender undo step label
            msg = (
                iface_(_MSG_GOBO_CLEARED).format(light=light.name)
                if pat == "NONE"
                else iface_(_MSG_GOBO_OK).format(pattern=card_mod.gobo_pattern_label(pat), light=light.name)
            )
            return True, "success", msg, ""
        if action in ("cam_set_exposure", "cam_level_verticals", "cam_rig_add", "cam_rig_bake", "cam_rig_remove", "cam_relight", "cam_match_apply"):
            from types import SimpleNamespace
            from .studios.camera_studio.ops import apply_camera_studio_ops
            opts = options or {}
            bp_path = str(opts.get("backplate_path") or "").strip()
            act_obj = getattr(layer.objects, "active", None) if layer is not None else None
            sel_objs = list(layer.objects.selected) if layer is not None else []
            non_cam_sel = [o for o in sel_objs if o.type != "CAMERA"]
            if not non_cam_sel and act_obj is not None and act_obj.type != "CAMERA":
                non_cam_sel = [act_obj]

            if action in ("cam_relight", "cam_match_apply") and not bp_path:
                return False, "warn", iface_(_MSG_CAM_NEED_BACKPLATE), ""

            rig_t = str(opts.get("cam_rig_type") or "TURNTABLE").upper()
            extra = {}
            if action == "cam_set_exposure":
                op_name = "SET_EXPOSURE"
                extra = {
                    "fstop": float(opts.get("cam_fstop", 2.8)),
                    "shutter_s": float(opts.get("cam_shutter", 1.0 / 125.0)),
                    "iso": float(opts.get("cam_iso", 100.0)),
                    "kelvin": float(opts.get("cam_kelvin", 5600.0)),
                }
                ok_msg = iface_(_MSG_CAM_EV_OK)
            elif action == "cam_level_verticals":
                op_name = "LEVEL_VERTICALS"
                ok_msg = iface_(_MSG_CAM_LVL_OK)
            elif action == "cam_rig_add":
                op_name = "RIG_ADD"
                extra = {"rig_type": rig_t}
                if rig_t == "LAZY_FOLLOW":
                    if not non_cam_sel:
                        return False, "warn", iface_(_MSG_CAM_NEED_TARGET), ""
                    extra["target_object"] = non_cam_sel[0].name
                elif rig_t == "TARGET_SWITCH":
                    if len(non_cam_sel) < 2:
                        return False, "warn", iface_(_MSG_CAM_NEED_TARGET), ""
                    extra["target_objects"] = [o.name for o in non_cam_sel[:6]]
                ok_msg = iface_(_MSG_CAM_RIG_ADD_OK)
            elif action == "cam_rig_bake":
                op_name = "RIG_BAKE"
                ok_msg = iface_(_MSG_CAM_RIG_BAKE_OK)
            elif action == "cam_rig_remove":
                op_name = "RIG_REMOVE"
                ok_msg = iface_(_MSG_CAM_RIG_REM_OK)
            elif action == "cam_relight":
                op_name = "RELIGHT_APPLY"
                extra = {"image_path": bp_path}
                ok_msg = iface_(_MSG_CAM_RELIGHT_OK)
            else:
                op_name = "MATCH_APPLY"
                # Default 2-point horizon reference lines for quick backplate camera setup
                extra = {
                    "image_path": bp_path,
                    "create_floor": True,
                    "shadow_catcher": True,
                    "lines": [
                        {"axis": "X", "p0": [400, 700], "p1": [900, 620]},
                        {"axis": "X", "p0": [400, 420], "p1": [900, 460]},
                        {"axis": "Y", "p0": [900, 620], "p1": [1450, 720]},
                        {"axis": "Y", "p0": [900, 460], "p1": [1450, 410]},
                    ],
                }
                ok_msg = iface_(_MSG_CAM_MATCH_OK)

            live_ctx = SimpleNamespace(
                scene=scene, view_layer=layer, active_object=act_obj,
                selected_objects=sel_objs, is_live_card=True,
            )
            rec = apply_camera_studio_ops(live_ctx, {"kind": "camera_studio_ops", "target": None, "parameters": {"operation": op_name, **extra}})
            if not rec.get("ok"):
                return False, "error", str(rec.get("message") or rec.get("error") or action), ""
            bpy.ops.ed.undo_push(message=f"Camera Studio {op_name}")  # i18n: Blender undo step label
            warns = rec.get("warnings") or []
            warn_body = str(warns[0].get("hint") or warns[0].get("code") or "") if (warns and isinstance(warns[0], dict)) else ""
            return True, ("warn" if warn_body else "success"), ok_msg, warn_body
        if action in cine_sec.CINE_CARD_ACTIONS:
            return cine_sec.dispatch_cine_card_action(scene, layer, action, options, card=self.card)
        if action in ("vcam_start", "vcam_stop", "vcam_bake", "vcam_remove"):
            from types import SimpleNamespace
            from .studios.mocap_studio.blender.ops import apply_mocap_studio_ops
            from .studios.mocap_studio.capture.gate import default_gate
            from . import face_rig_stream

            live_ctx = SimpleNamespace(scene=scene, view_layer=layer, is_live_card=True)
            if action == "vcam_start":
                ips = face_rig_stream.addresses() or ["127.0.0.1"]
                bind_host = "0.0.0.0" if ips[0] != "127.0.0.1" else "127.0.0.1"
                gclass = "camera" if bind_host == "127.0.0.1" else "lan_server"
                try:
                    default_gate().mint_user_grant(gclass, interface=bind_host, port=0)
                except Exception as exc:
                    return False, "error", str(exc), ""
                rec = apply_mocap_studio_ops(live_ctx, {
                    "kind": "mocap_studio_ops", "target": None,
                    "parameters": {
                        "operation": "VCAM",
                        "args": {"mode": "START", "host": bind_host, "port": 0, "lan_ips": ips},
                    },
                })
                if not rec.get("ok"):
                    return False, "error", str(rec.get("message") or action), ""
                comp = (rec.get("data") or {}).get("companion") or {}
                return True, "success", iface_("Phone VCam companion ready."), str(comp.get("url") or "")
            if action == "vcam_stop":
                rec = apply_mocap_studio_ops(live_ctx, {"kind": "mocap_studio_ops", "target": None, "parameters": {"operation": "VCAM", "args": {"mode": "STOP"}}})
                return bool(rec.get("ok")), "success", iface_("Phone VCam stopped."), ""
            vmode = "BAKE" if action == "vcam_bake" else "REMOVE"
            rec = apply_mocap_studio_ops(live_ctx, {"kind": "mocap_studio_ops", "target": None, "parameters": {"operation": "VCAM", "args": {"mode": vmode}}})
            if not rec.get("ok"):
                return False, "error", str(rec.get("message") or action), ""
            bpy.ops.ed.undo_push(message=f"Phone VCam {vmode}")  # i18n: Blender undo step label
            return True, "success", iface_("Phone VCam updated."), ""
        if action in ("mm_inspect", "mm_solve", "mm_orient", "mm_comp_rig"):
            from types import SimpleNamespace
            from .studios.vfx_matchmove.ops import apply_vfx_matchmove_ops

            op_map = {"mm_inspect": "INSPECT", "mm_solve": "SOLVE", "mm_orient": "ORIENT", "mm_comp_rig": "BUILD_COMP_RIG"}
            live_ctx = SimpleNamespace(scene=scene, view_layer=layer, active_object=getattr(layer.objects, "active", None), is_live_card=True)
            rec = apply_vfx_matchmove_ops(live_ctx, {"kind": "vfx_matchmove_ops", "target": None, "parameters": {"operation": op_map[action]}})
            if not rec.get("ok"):
                return False, "error", str(rec.get("message") or rec.get("error") or action), ""
            if rec.get("scene_changed"):
                bpy.ops.ed.undo_push(message=f"VFX Matchmove {op_map[action]}")  # i18n: Blender undo step label
            m = rec.get("measured") or {}
            warns = rec.get("warnings") or []
            warn_body = str(warns[0].get("message") or warns[0].get("code") or "") if (warns and isinstance(warns[0], dict)) else (str(warns[0]) if warns else "")
            if action == "mm_inspect":
                title = iface_("Matchmove: {t} tracks, {o} obs.", t=int(m.get("unique_tracks", 0)), o=int(m.get("track_observations", 0)))
            elif action == "mm_solve":
                title = iface_("Solved camera ({mode}, RMS {rms:.2f} px).", mode=str(m.get("motion_model") or "FREE"), rms=float(m.get("rms_px", 0.0)))
            elif action == "mm_orient":
                title = iface_("Oriented ground plane (scale {s:.3f}).", s=float(m.get("scale", 1.0)))
            else:
                title = iface_("Built plate comp rig (overscan {ov:.1f}%).", ov=float(m.get("overscan_pct", 0.0)))
            return True, ("warn" if warn_body else "success"), title, warn_body
        if action in ("look_film_apply", "look_film_remove", "look_add_kit", "look_turntable", "look_probe"):
            from types import SimpleNamespace
            from .studios.lookdev_turntable.ops import apply_lookdev_turntable_ops

            act_obj = getattr(layer.objects, "active", None)
            live_ctx = SimpleNamespace(scene=scene, view_layer=layer, active_object=act_obj, is_live_card=True)
            params_map = {
                "look_film_apply": {"operation": "FILM_LOOK", "film_action": "APPLY", "preset": "KODAK_2383"},
                "look_film_remove": {"operation": "FILM_LOOK", "film_action": "REMOVE"},
                "look_add_kit": {"operation": "ADD_LOOKDEV_KIT"},
                "look_turntable": {"operation": "BUILD_TURNTABLE", **({"target_object": act_obj.name} if act_obj else {})},
                "look_probe": {"operation": "PROBE"},
            }
            rec = apply_lookdev_turntable_ops(live_ctx, {"kind": "lookdev_turntable_ops", "target": None, "parameters": params_map[action]})
            if not rec.get("ok"):
                return False, "error", str(rec.get("message") or rec.get("error") or action), ""
            if rec.get("scene_changed"):
                bpy.ops.ed.undo_push(message=f"Lookdev {params_map[action]['operation']}")  # i18n: Blender undo step label
            m = rec.get("measured") or {}
            warns = rec.get("warnings") or []
            warn_body = str(warns[0].get("message") or warns[0].get("code") or "") if (warns and isinstance(warns[0], dict)) else (str(warns[0]) if warns else "")
            if action == "look_film_apply":
                title = iface_("Applied film look '{p}' ({vt}).", p=str(m.get("preset") or "KODAK_2383"), vt=str(m.get("view_transform") or ""))
            elif action == "look_film_remove":
                title = iface_("Removed Angelo film look chain.")
            elif action == "look_add_kit":
                title = iface_("Added calibrated Macbeth 24 + chrome/grey balls ({n} objects).", n=len(m.get("kit_objects") or ()))
            elif action == "look_turntable":
                title = iface_("Built 360° linear turntable ({f} frames).", f=int(m.get("frame_count", m.get("frames", 72))))
            else:
                pr = m.get("probe") or {}
                title = iface_("Lookdev Probe: P50 {p50:.2f} / P99 {p99:.2f} ({vt}).", p50=float(pr.get("p50", 0.0)), p99=float(pr.get("p99", 0.0)), vt=str(m.get("view_transform") or ""))
            return True, ("warn" if warn_body else "success"), title, warn_body
        if action in (
            "vfx_ingest_plate", "vfx_shadow_pro", "vfx_match_grain", "vfx_light_wrap",
            "vfx_set_overscan", "vfx_clear_overscan", "vfx_gen_stmaps", "vfx_verify_stmap",
            "vfx_spawn_lookdev", "vfx_remove_lookdev", "vfx_build_wedge", "vfx_unclip_hdri",
        ):
            from types import SimpleNamespace
            from .refusal_codes import RefusalError
            from .studios.vfx_shot.ops import apply_vfx_shot_ops

            opts = options or {}
            bp_path = str(opts.get("backplate_path") or "").strip()
            k1_val = float(opts.get("vfx_k1", -0.06))
            ov_val = float(opts.get("vfx_overscan", 10.0))
            op_map = {
                "vfx_ingest_plate": ("INGEST_PLATE", {"plate_path": bp_path}, iface_("Ingested VFX plate & ASC-CDL preview.")),
                "vfx_shadow_pro": ("SETUP_SHADOW_CATCHER_PRO", {}, iface_("Shadow Catcher Pro & plate comp stack configured.")),
                "vfx_match_grain": ("MATCH_PLATE_GRAIN", {"plate_path": bp_path or None}, iface_("Matched plate grain configured in compositor.")),
                "vfx_light_wrap": ("TUNE_INTEGRATION", {}, iface_("Optical light wrap & premult edge blend configured.")),
                "vfx_set_overscan": ("SET_OVERSCAN", {"overscan_percent": ov_val}, iface_("Applied native camera overscan.")),
                "vfx_clear_overscan": ("CLEAR_OVERSCAN", {}, iface_("Cleared camera overscan.")),
                "vfx_gen_stmaps": ("GENERATE_STMAPS", {"overscan_percent": ov_val, "k1": k1_val}, iface_("Generated paired 32-bit undistort & redistort STMap EXRs.")),
                "vfx_verify_stmap": ("VERIFY_STMAP_ROUNDTRIP", {"overscan_percent": ov_val, "k1": k1_val}, iface_("Verified STMap undistort/redistort round-trip.")),
                "vfx_spawn_lookdev": ("SPAWN_LOOKDEV_RIG", {}, iface_("Spawned calibrated 18% grey, chrome & Macbeth LookDev rig.")),
                "vfx_remove_lookdev": ("REMOVE_LOOKDEV_RIG", {}, iface_("Removed LookDev reference rig & purged orphan meshes.")),
                "vfx_build_wedge": ("BUILD_LOOKDEV_WEDGE", {}, iface_("Built 360° asset & HDRI LookDev turntable wedge.")),
                "vfx_unclip_hdri": ("UNCLIP_HDRI", {"hdri_path": bp_path or None}, iface_("Extracted aligned Sun light and wrote unclipped fill HDRI.")),
            }
            vfx_op, extra, ok_msg = op_map[action]
            live_ctx = SimpleNamespace(scene=scene, view_layer=layer, active_object=getattr(bpy.context, "active_object", None), is_live_card=True)
            try:
                rec = apply_vfx_shot_ops(live_ctx, {"kind": "vfx_shot_ops", "target": None, "parameters": {"operation": vfx_op, **extra}})
            except (RefusalError, ValueError, OSError, PermissionError) as exc:
                return False, "error", str(exc), ""
            if not rec.get("ok"):
                return False, "error", str(rec.get("message") or rec.get("error") or action), ""
            if rec.get("scene_changed"):
                bpy.ops.ed.undo_push(message=f"VFX Shot {vfx_op}")  # i18n: Blender undo step label
            m = rec.get("measured") or {}
            warns = rec.get("warnings") or []
            detail = ""
            if vfx_op == "SET_OVERSCAN":
                detail = f"{m.get('overscan_width')}x{m.get('overscan_height')} ({m.get('overscan_percent', 0)}%)"
            elif vfx_op == "GENERATE_STMAPS":
                rv = m.get("roundtrip_verification") or {}
                detail = f"Err {rv.get('max_roundtrip_error_px', 0)} px · {(m.get('undistort_stmap') or {}).get('path', '')}"
            elif vfx_op == "VERIFY_STMAP_ROUNDTRIP":
                detail = iface_(
                    "Max err {err} px · Coverage {cov}%",
                    err=m.get("max_roundtrip_error_px", 0),
                    cov=m.get("overscan_coverage_pct", 0),
                )
            elif vfx_op == "UNCLIP_HDRI":
                detail = iface_(
                    "Sun el {el}° · Energy {energy}",
                    el=m.get("sun_elevation_deg", 0),
                    energy=m.get("sun_energy", 0),
                )
            elif warns:
                detail = str(warns[0])
            kind = "warn" if (warns or any(not c.get("passed", True) for c in (rec.get("checks") or ()))) else "success"
            return True, kind, ok_msg, detail
        return False, "error", str(action), ""


class ANGELO_OT_light_mixer_setup(bpy.types.Operator):
    """Assign scene lights to Cycles Light Groups for interactive mixing"""

    bl_idname = "angelo.light_mixer_setup"
    bl_label = "Setup Light Mixer Groups"
    bl_description = "Assign scene lights and World to Cycles Light Groups and wire the live Compositor mixer"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        if _is_linked_id(context.scene):
            self.report({"ERROR"}, rpt_(_MSG_LINKED))
            return {"CANCELLED"}
        res = eng.setup_light_groups(context.scene, context.view_layer)
        sync_res = eng.sync_compositor_light_mixer(context.scene, context.view_layer)
        if sync_res.get("fallback_single_image"):
            self.report({"WARNING"}, rpt_("Light Mixer groups created ({count}); render in Cycles to populate per-group passes",
                                          count=res["group_count"]))
        else:
            self.report({"INFO"}, plural_(
                res["group_count"],
                "Configured {count} Light Mixer group.",
                "Configured {count} Light Mixer groups.",
            ))
        return {"FINISHED"}


class ANGELO_OT_light_mixer_push(bpy.types.Operator):
    """Bake Light Mixer exposure, color tint, solo and mute values back into scene lights"""

    bl_idname = "angelo.light_mixer_push"
    bl_label = "Push Light Mixer to Scene Lights"
    bl_description = "Bake Light Mixer exposure, tint, solo, and mute values back into scene lights and reset compositor gains"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        if _is_linked_id(context.scene):
            self.report({"ERROR"}, rpt_(_MSG_LINKED))
            return {"CANCELLED"}
        res = eng.push_mixer_to_scene_lights(context.scene)
        eng.sync_compositor_light_mixer(context.scene, context.view_layer, neutral=True)
        self.report({"INFO"}, plural_(
            res["updated_count"],
            "Pushed mixer values to {count} scene light.",
            "Pushed mixer values to {count} scene lights.",
        ))
        return {"FINISHED"}


class ANGELO_OT_light_gobo_apply(bpy.types.Operator):
    """Apply a procedural Gobo or IES photometric projection profile to the active light"""

    bl_idname = "angelo.light_gobo_apply"
    bl_label = "Apply Light Gobo / IES"
    bl_description = "Install or clear a procedural Gobo or IESNA LM-63 photometric projector on the active light"
    bl_options = {"REGISTER", "UNDO"}

    pattern: bpy.props.EnumProperty(
        name="Pattern",
        items=[(p, card_mod.gobo_pattern_label(p), "") for p in GOBO_PATTERNS],
        default="WINDOW_BLINDS",
    )
    scale: bpy.props.FloatProperty(name="Scale", default=2.0, min=0.1, max=20.0)
    contrast: bpy.props.FloatProperty(name="Contrast", default=0.75, min=0.0, max=1.0)
    rotation_deg: bpy.props.FloatProperty(name="Rotation", default=0.0, min=-360.0, max=360.0)
    softness: bpy.props.FloatProperty(name="Softness", default=0.2, min=0.0, max=1.0)
    ies_falloff: bpy.props.FloatProperty(name="IES Falloff", default=2.2, min=0.5, max=8.0)

    def execute(self, context):
        if _is_linked_id(context.scene):
            self.report({"ERROR"}, rpt_(_MSG_LINKED))
            return {"CANCELLED"}
        light = context.active_object if (context.active_object and context.active_object.type == "LIGHT") else None
        if light is None:
            self.report({"ERROR"}, rpt_(_MSG_NEED_LIGHT))
            return {"CANCELLED"}
        if _is_linked_id(light) or _is_linked_id(light.data):
            self.report({"ERROR"}, rpt_(_MSG_LINKED_LIGHT))
            return {"CANCELLED"}
        eng.apply_gobo_ies_projector(
            light,
            pattern=self.pattern,
            scale=self.scale,
            contrast=self.contrast,
            rotation_deg=self.rotation_deg,
            softness=self.softness,
            ies_falloff=self.ies_falloff,
            enable=(self.pattern != "NONE"),
        )
        msg = (
            rpt_(_MSG_GOBO_CLEARED).format(light=light.name)
            if self.pattern == "NONE"
            else rpt_(_MSG_GOBO_OK).format(pattern=card_mod.gobo_pattern_label(self.pattern), light=light.name)
        )
        self.report({"INFO"}, msg)
        return {"FINISHED"}


class ANGELO_OT_light_mixer_card(bpy.types.Operator):
    """Open the Angelo Light Mixer & Camera corner card"""

    bl_idname = "angelo.light_mixer_card"
    bl_label = "Light Mixer & Camera"
    bl_description = "Open the Interactive Light Mixer, Physical Camera, Match & Gobo/IES Projector corner card"
    bl_options = {"REGISTER"}

    target_tab: bpy.props.StringProperty(default="", options={"SKIP_SAVE"})

    def execute(self, context):
        if card_host.is_active(card_mod.KIND):
            active = card_host.active_card()
            if active is not None and self.target_tab:
                active.select_target_tab(self.target_tab)
                card_host.refresh(card_mod.KIND)
            return {"FINISHED"}
        try:
            scope = card_scene.resolve(context)
        except card_scene.Refused as why:
            self.report({"ERROR"}, str(why))
            return {"CANCELLED"}
        source = _LightMixerSource(scope)
        card = card_mod.LightMixerCard(source)
        from . import workspace_focus
        wanted_tab = self.target_tab or workspace_focus.preferred_tab_for("light_mixer")
        if wanted_tab:
            card.select_target_tab(wanted_tab)
        source.card = card
        card_host.request(card, scope=scope)
        card_host.pump(lambda: True)
        return {"FINISHED"}


CLASSES = (
    ANGELO_OT_light_mixer_setup,
    ANGELO_OT_light_mixer_push,
    ANGELO_OT_light_gobo_apply,
    ANGELO_OT_light_mixer_card,
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    chat_destinations.register(chat_destinations.Feature(
        "light_mixer", TITLE, WHY, glyph=GLYPH, order=61,
        operator="angelo.light_mixer_card", owner="light_mixer_ui", opens="card",
        keywords=("light mixer", "light groups", "relight", "exposure", "gobo", "ies", "projector", "blinds"),  # i18n: search keywords
    ))


def unregister():
    chat_destinations.unregister("light_mixer")
    if card_host.is_active(card_mod.KIND):
        card_host.close("done")
    card_host.withdraw(card_mod.KIND)
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
