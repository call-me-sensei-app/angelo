# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Animator Tactile Pack Blender operators, card source, and chat + menu registration.

Reachable from ``+ -> Rig -> Animator Pack`` and F3 search via ``angelo.animator_pack_card``.
"""

import time

import bpy

from . import (
    animator_limb_hud as limb_hud,
    animator_pack_card as card_mod,
    animator_pack_ops as ap_ops,
    animator_pack_ui_actions as ui_actions,
    animator_pack_ui_tools as ui_tools,
    animator_path_timing as pt,
    animator_pivot_bank as pbank,
    animator_pivot_session as psess,
    animator_pivot_xform as px,
    animator_repath_offset as ro,
    animator_selection_sets as ssets,
    animator_sliders as sl,
    animator_space_switch as sw,
    animator_trails_ghost as tg,
    card_host,
    card_keep_clear,
    card_scene,
    chat_destinations,
    ik_controls,
    ik_soft,
    live_windows,
    puppet_pose_ops as pops,
)
from .animator_pack_ops import (  # noqa: F401
    ANGELO_OT_anim_bone_mask,
    ANGELO_OT_anim_ghost_overlay,
    ANGELO_OT_anim_leg_antipop,
    ANGELO_OT_anim_space_switch,
    _MSG_ANTIPOP_CHECK_CLEAN,
    _MSG_ANTIPOP_CHECK_FOUND,
    _MSG_ANTIPOP_CLEAN,
    _MSG_ANTIPOP_FAILED,
    _MSG_ANTIPOP_JUMPED,
    _MSG_ANTIPOP_NO_ISSUES,
    _MSG_ANTIPOP_PARTIAL_HINT,
    _MSG_CLEARED,
    _MSG_GHOST,
    _MSG_IK_HIDDEN,
    _MSG_IK_SHOWN,
    _MSG_LIVE_HAND,
    _MSG_LIVE_PUPPET,
    _MSG_LIVE_TRAIL_OFF,
    _MSG_LIVE_TRAIL_ON,
    _MSG_MASKED,
    _MSG_MIRRORED,
    _MSG_MODAL_CANCELLED,
    _MSG_NEED_BONE,
    _MSG_NEED_CAMERA,
    _MSG_NEED_MESH,
    _MSG_NEED_PARENT,
    _MSG_NEED_RIG,
    _MSG_NEED_TARGET,
    _MSG_NEED_VIEW3D,
    _MSG_PICKED,
    _MSG_PICKER,
    _MSG_SLIDERS_BAR_OFF,
    _MSG_SLIDERS_BAR_ON,
    _MSG_SLIDER_SCRUB,
    _MSG_SWITCHED,
    _MSG_TRAIL,
    _MSG_TRAIL_EDIT,
    _MSG_TWEEN_OPEN,
    _find_targets,
    _has_existing_leg_ik,
    _limb_ends,
    _mask_label,
    _resolve_frame_range,
    _resolve_parent_bone,
    _space_label,
)
from .ui_text import iface_, n_, rpt_

TITLE = n_("Animator Pack")
WHY = n_("Sliders, Temp Pivot, World Xform, Global Offset, Repath, Mirror Clip, Selection Sets, Knee Anti-Pop, Space Switch & Puppet Pose")
GLYPH = "animator_pack"


def _invoke_view3d_modal(window, scene, vl, op_callable, ok_msg, **kwargs):
    """Invoke a 3D Viewport modal inside a valid ``VIEW_3D``/``WINDOW`` override and verify startup."""
    areas = live_windows.areas(window if window is not None else getattr(bpy.context, "window", None))
    v3d = next((a for a in areas if a.type == "VIEW_3D"), None)
    v3d_win = next((r for r in v3d.regions if r.type == "WINDOW"), None) if v3d is not None else None
    if v3d is None or v3d_win is None:
        return False, card_mod.ERROR_KIND, iface_(_MSG_NEED_VIEW3D), ""
    override = {"area": v3d, "region": v3d_win, "scene": scene, "view_layer": vl}
    if window is not None:
        override["window"] = window
    try:
        with bpy.context.temp_override(**override):
            res = op_callable("INVOKE_DEFAULT", **kwargs)
    except Exception as exc:
        return False, card_mod.ERROR_KIND, str(exc), ""
    if res & {"RUNNING_MODAL", "FINISHED"}:
        return True, card_mod.INFO_KIND, ok_msg, ""
    return False, card_mod.ERROR_KIND, iface_(_MSG_MODAL_CANCELLED), ""


class _AnimatorSource:
    """Undo-safe adapter binding ``AnimatorPackCard`` to the card's bound scene via ``card_scene``."""

    def __init__(self, scope=None):
        self.scope = scope
        self.card = None
        self._pose_cache = ()
        self._pose_cache_ts = 0.0
        self._jiggle_hash_cache = None  # (cache_key, ts, changed_bool)
        self._soft_ik_cache = None      # (cache_key, ts, (on_bool, state_str, inst_bool))
        self._ref_deck_cache_key = None
        self._ref_deck_cache_val = (0, False, "Main", "main", (), "2X2", 0.92, (), False)
        self._video_cache = {}

    def sync_live_antipop(self, threshold_str, limb_scope_str, legs_str):
        """Immediately refresh active Limb Extension HUD (and live Soft-IK onset if active) on setting change."""
        try:
            _window, _scene, vl = self._scene_and_layer()
            arm, _mesh, _tgt = _find_targets(vl)
            soft_ratio = float(threshold_str)
            max_ratio = min(leg_math.MAX_MAX_RATIO, max(leg_math.DEFAULT_MAX_RATIO, soft_ratio + 0.01))
            l_scope = str(limb_scope_str or "LEGS").upper()
            legs_scope = str(legs_str or "BOTH").upper()
            if limb_hud.is_hud_enabled() and arm is not None:
                limb_hud.enable_hud(arm.name, soft_ratio=soft_ratio, max_ratio=max_ratio, limb_scope=l_scope)
            if arm is not None and arm.type == "ARMATURE":
                ins = leg_antipop.manage_live_soft_ik(
                    arm, operation="LIVE_SOFT_IK_INSPECT", legs=legs_scope, limb_scope=l_scope,
                )
                active_limbs = [st for st in (ins.get("limbs") or ()) if st["installed"] and float(st["strength"]) > 1e-4]
                if active_limbs:
                    cur_str = float(active_limbs[0]["strength"])
                    leg_antipop.manage_live_soft_ik(
                        arm, operation="LIVE_SOFT_IK_SET", legs=legs_scope, limb_scope=l_scope,
                        strength=cur_str, soft_ratio=soft_ratio, max_ratio=max_ratio,
                    )
                    self._soft_ik_cache = None
        except Exception:
            pass

    def _ref_deck_snapshot(self, scene):
        if scene is None:
            return (0, False, "Main", "main", (), "2X2", 0.92, (), False)
        try:
            from .studios.motion_ref_deck import deck_doc as _mref_dd, overlay as _mref_ov
            raw = scene.get(_mref_dd.SCENE_PROP)
            raw_s = raw if isinstance(raw, str) else None
            is_op = _mref_ov.is_open()
            sel_i = int(_mref_ov._STATE.selected_cell)
            ck = (scene.as_pointer(), raw_s, is_op, sel_i)
            if ck == self._ref_deck_cache_key:
                return self._ref_deck_cache_val
            doc = _mref_dd.load_deck_doc(raw_s)
            brd = _mref_dd.get_board(doc)
            clips = _mref_dd.filter_clips_by_tag(brd)
            boards_t = tuple((b["id"], b["name"], len(b.get("clips") or ())) for b in doc["boards"])
            sel_t = ()
            flip_h = False
            # Never silently clamp an empty cell selection onto the last real clip.
            if 0 <= sel_i < len(clips):
                c = clips[sel_i]
                flip_h = bool(c.get("flip_h", False))
                sel_t = (
                    c["id"], c["label"], float(c.get("speed", 1.0)),
                    bool(c.get("flip_v", False)), str(c.get("sync_mode", "TIMELINE")),
                    len(c.get("annotations") or ()),
                    bool(c.get("grayscale", False)), str(c.get("guide_mode", "NONE")).upper(),
                )
            val = (
                len(clips), is_op, brd["name"], brd["id"], boards_t,
                str(brd.get("grid_mode", "2X2")).upper(),
                float(doc.get("opacity", 0.92)), sel_t, flip_h,
            )
            self._ref_deck_cache_key = ck
            self._ref_deck_cache_val = val
            return val
        except Exception:
            return (0, False, "Main", "main", (), "2X2", 0.92, (), False)

    def _video_capture_state(self, scene, arm):
        from .studios.mocap_studio.blender.video_card_state import poll_video_capture_state
        return poll_video_capture_state(self._video_cache, scene, arm)

    def _pose_entries_cached(self, *, force=False):
        now = time.monotonic()
        if force or (now - self._pose_cache_ts) > 2.5:
            try:
                from .studio_command_palette import resolve_project_output_dir
                from .studios.pose_library.store import PoseClipLibrary
                lib = PoseClipLibrary(resolve_project_output_dir("Exports/PoseLibrary"))
                self._pose_cache = tuple((e["name"], e["kind"]) for e in lib.list_entries()[:24])
            except Exception:
                self._pose_cache = ()
            self._pose_cache_ts = now
        return self._pose_cache

    def _scene_and_layer(self, host=None):
        return card_scene.scene_and_layer(self.card, self.scope, host)

    def snapshot(self):
        _window, scene, vl = self._scene_and_layer()
        arm, mesh, target_obj = _find_targets(vl)
        active_bone = ""
        parent_bone = ""
        picker_bones = ()
        picker_layout = ()
        action_layers = ()
        bone_collections = ()
        ik_limb_states = ()
        ik_controls_visible = True
        has_existing_leg_ik = False
        selection_sets = ()
        if arm is not None and arm.data is not None:
            ab = arm.data.bones.active
            if ab is not None:
                active_bone = ab.name
                parent_bone = _resolve_parent_bone(arm, ab)
            pdata = tg.read_rig_picker_data(arm)
            picker_bones = tuple(b["bone"] for b in pdata)
            picker_layout = tuple((b["bone"], b.get("region", "OTHER"), float(b.get("u", 0.5)), float(b.get("v", 0.5))) for b in pdata)
            action_layers = sw.list_action_layers(arm)
            bone_collections = sw.list_bone_collections(arm)
            states = ik_controls.limb_states(arm)
            ik_limb_states = tuple((s["end"], s["kind"], s["mode"], s["visible"]) for s in states)
            ik_controls_visible = any(s["visible"] for s in states) if states else True
            has_existing_leg_ik = _has_existing_leg_ik(arm)
            raw_sets = ssets.read_selection_sets(arm)
            selection_sets = tuple((sname, len(info["bones"])) for sname, info in sorted(raw_sets.items()))
        active_obj = getattr(vl.objects, "active", None) if vl is not None else None
        # Mode-aware target resolver matching dispatch: honor explicitly active object in Object Mode when not posing an armature.
        motion_tgt = active_obj if (active_obj is not None and active_obj != arm and getattr(active_obj, "mode", "OBJECT") == "OBJECT") else (arm or active_obj or mesh)
        active_object_name = active_obj.name if active_obj is not None else ""
        action_range_text = ""
        scene_range_text = ""
        around_range_text = ""
        if scene is not None:
            a0, a1 = _resolve_frame_range(scene, "ACTION_RANGE", half_span=24, obj=motion_tgt)
            s0, s1 = _resolve_frame_range(scene, "SCENE_RANGE", half_span=24, obj=motion_tgt)
            c0, c1 = _resolve_frame_range(scene, "AROUND_CURRENT", half_span=24, obj=motion_tgt)
            action_range_text = f"f{a0}–{a1}"
            scene_range_text = f"f{s0}–{s1}"
            around_range_text = f"f{c0}–{c1}"
        has_camera = bool(scene is not None and getattr(scene, "camera", None) is not None)
        has_temp_pivot = bool(scene is not None and px._find_temp_pivot_in_scene(scene) is not None)
        active_sess = psess.find_active_pivot_session(scene) if scene is not None else None
        pivot_session_count = len(psess._session_pivots(active_sess)) if active_sess is not None else 0
        live_soft_ik_on = False
        live_soft_ik_state = "OFF"
        live_soft_ik_installed = False
        if arm is not None and arm.type == "ARMATURE":
            l_scope = getattr(self.card, "antipop_limb_scope", "LEGS") if self.card is not None else "LEGS"
            legs_sc = getattr(self.card, "antipop_legs", "BOTH") if self.card is not None else "BOTH"
            sk_key = (arm.name, l_scope, legs_sc, len(arm.data.bones) if arm.data else 0)
            now_t = time.monotonic()
            if self._soft_ik_cache is not None and self._soft_ik_cache[0] == sk_key and (now_t - self._soft_ik_cache[1]) < 0.4:
                live_soft_ik_on, live_soft_ik_state, live_soft_ik_installed = self._soft_ik_cache[2]
            else:
                try:
                    ins = leg_antipop.manage_live_soft_ik(
                        arm, operation="LIVE_SOFT_IK_INSPECT", legs=legs_sc, limb_scope=l_scope,
                    )
                    scoped = list(ins.get("limbs") or ())
                    on_cnt = sum(1 for st in scoped if st["installed"] and float(st["strength"]) > 1e-4)
                    inst_cnt = sum(1 for st in scoped if st["installed"])
                    live_soft_ik_installed = inst_cnt > 0
                    if on_cnt == 0:
                        live_soft_ik_state = "OFF"
                    elif on_cnt == len(scoped):
                        live_soft_ik_state = "ON"
                    else:
                        live_soft_ik_state = "MIXED"
                    live_soft_ik_on = on_cnt > 0
                except Exception:
                    live_soft_ik_on, live_soft_ik_state, live_soft_ik_installed = False, "OFF", False
                self._soft_ik_cache = (sk_key, now_t, (live_soft_ik_on, live_soft_ik_state, live_soft_ik_installed))
        limb_hud_on = limb_hud.is_hud_enabled()
        bank_pivots = ()
        active_bank_pivot = ""
        if motion_tgt is not None:
            try:
                _act_nm, _bpivs = pbank.read_target_bank(motion_tgt, bone_name=active_bone if motion_tgt == arm else "")
                bank_pivots = tuple(str(p.get("name") or "") for p in _bpivs if p.get("name"))
                active_bank_pivot = str(_act_nm or "")
            except Exception:
                bank_pivots = ()
                active_bank_pivot = ""
        (
            ref_deck_clip_count, ref_deck_open, ref_deck_board_name, ref_deck_active_board_id,
            ref_deck_boards, ref_deck_grid, ref_deck_opacity, ref_deck_selected_clip, ref_deck_flip_h,
        ) = self._ref_deck_snapshot(scene)
        has_repath_curve = bool(scene is not None and ro._find_repath_curve(scene, motion_tgt) is not None)
        has_xform_clip = px._XFORM_CLIPBOARD["single"] is not None
        has_face_travel_backup = pt.has_face_travel_backup(motion_tgt, bone_name=active_bone, check_action_match=True)
        has_rig_bp = False
        rl_cnt = sk_cnt = sc_cnt = st_cnt = cf_cnt = sh_cnt = 0
        cage_on = cache_stale = False
        try:
            from .studios.rig_anim_studio import (
                layered_skin as _rls, live_cage_stream as _rlc, playback_seq as _rps,
                rig_blueprint as _rbp, shot_sculpt as _rss,
            )
            if arm is not None:
                has_rig_bp = bool(_rbp.read_blueprint(arm))
                rl_cnt = len(_rbp.read_ref_layers(arm))
            if mesh is not None:
                sk_cnt = len(_rls.read_skin_layers(mesh))
                sc_cnt = len(_rss.read_shot_sculpt_layers(mesh))
                st_cnt = len(_rss.read_sticky_layers(mesh))
            if scene is not None:
                ccfg = _rlc.read_cage_stream_config(scene)
                cage_on = bool(ccfg and ccfg.get("enabled"))
                cst = _rps.playback_cache_status(scene)
                cf_cnt = int(cst.get("frame_count", 0))
                cache_stale = bool(cst.get("stale", False))
                sh_cnt = len(_rps.read_sequence_shots(scene))
        except Exception:
            pass
        jiggle_configured = False
        jiggle_mode = ""
        jiggle_preset = "NATURAL"
        jiggle_support = "NONE"
        jiggle_amount = "1.0"
        jiggle_breast = True
        jiggle_glute = True
        jiggle_loop = False
        jiggle_asym = True
        jiggle_cloth_fabric = "SILK_CHIFFON"
        jiggle_fabric_zone_mode = "UNIFORM"
        jiggle_anim_changed = False
        jiggle_needs_check = False
        jiggle_enabled_count = 0
        jiggle_state_sig = ""
        if arm is not None and scene is not None:
            from .studios.body_jiggle import sample as bj_sample
            jst = bj_sample.read_jiggle_state(arm)
            if jst is not None:
                jiggle_configured = True
                jiggle_mode = str(jst.get("mode", "MESH")).upper()
                jiggle_preset = str(jst.get("preset", "NATURAL")).upper()
                jiggle_support = str(jst.get("support", "NONE")).upper()
                raw_amt = float(jst.get("amount", 1.0))
                jiggle_amount = min(("0.35", "0.70", "1.0", "1.4"), key=lambda b: abs(float(b) - raw_amt))
                regs = jst.get("regions") or {}
                jiggle_breast = any(bool((regs.get(rk) or {}).get("enabled", False)) for rk in ("BREAST_L", "BREAST_R"))
                jiggle_glute = any(bool((regs.get(rk) or {}).get("enabled", False)) for rk in ("GLUTE_L", "GLUTE_R"))
                jiggle_loop = bool(jst.get("loop", False))
                jiggle_asym = bool((jst.get("overrides") or {}).get("asymmetry", True))
                jiggle_cloth_fabric = str(jst.get("cloth_fabric") or "SILK_CHIFFON").upper()
                jiggle_fabric_zone_mode = str(jst.get("fabric_zone_mode") or "UNIFORM").upper()
                jiggle_enabled_count = sum(1 for r in regs.values() if r.get("enabled"))
                # Surface warning when ANY region needs check OR 0 regions were enabled (flat/loose garment)
                jiggle_needs_check = any(r.get("needs_check") for r in regs.values()) or (jiggle_enabled_count == 0)
                jiggle_state_sig = f"{jst.get('setup_uid', '')}:{jst.get('state_rev', 0)}:{jiggle_mode}:{jiggle_preset}:{jiggle_support}:{jiggle_amount}:{int(jiggle_breast)}{int(jiggle_glute)}{int(jiggle_loop)}{int(jiggle_asym)}:{jiggle_cloth_fabric}:{jiggle_fabric_zone_mode}"
                ancs = sorted({r.get("anchor_bone", "") for r in regs.values() if r.get("enabled") and r.get("anchor_bone")})
                fs_j = int(jst.get("frame_start", scene.frame_start))
                fe_j = int(jst.get("frame_end", scene.frame_end))
                ad_j = getattr(arm, "animation_data", None)
                act_nm = ad_j.action.name if (ad_j is not None and ad_j.action is not None) else ""
                h_key = (arm.name, jiggle_state_sig, act_nm, fs_j, fe_j, jst.get("anim_hash"))
                now_ts = time.monotonic()
                if self._jiggle_hash_cache is not None and self._jiggle_hash_cache[0] == h_key and (now_ts - self._jiggle_hash_cache[1]) < 0.5:
                    jiggle_anim_changed = self._jiggle_hash_cache[2]
                else:
                    jiggle_anim_changed = bj_sample.compute_anchor_animation_hash(scene, arm, ancs, fs_j, fe_j) != jst.get("anim_hash")
                    self._jiggle_hash_cache = (h_key, now_ts, jiggle_anim_changed)
        tracked = [o for o in (arm, mesh, active_obj) if o is not None]
        vid = self._video_capture_state(scene, arm)
        return card_mod.Snapshot(
            armature_name=arm.name if arm else "",
            active_bone=active_bone,
            parent_bone=parent_bone,
            target_object=target_obj.name if target_obj else "",
            mesh_name=mesh.name if mesh else "",
            active_object_name=active_object_name,
            action_range_text=action_range_text,
            scene_range_text=scene_range_text,
            around_range_text=around_range_text,
            picker_bones=picker_bones,
            picker_layout=picker_layout,
            action_layers=action_layers,
            bone_collections=bone_collections,
            overlay_active=tg.overlay_active(),
            keep_clear=card_keep_clear.view_screen(tracked) if tracked else card_keep_clear.NOTHING,
            ik_limb_states=ik_limb_states,
            ik_controls_visible=ik_controls_visible,
            has_existing_leg_ik=has_existing_leg_ik,
            has_camera=has_camera,
            has_temp_pivot=has_temp_pivot,
            has_repath_curve=has_repath_curve,
            has_xform_clip=has_xform_clip,
            has_face_travel_backup=has_face_travel_backup,
            live_trail=tg.live_trail_enabled(),
            speed_labels_on=tg.speed_labels_enabled(),
            selection_sets=selection_sets,
            pose_entries=self._pose_entries_cached(),
            has_rig_blueprint=has_rig_bp,
            ref_layer_count=rl_cnt,
            skin_layer_count=sk_cnt,
            shot_sculpt_count=sc_cnt,
            sticky_pin_count=st_cnt,
            cage_stream_on=cage_on,
            cache_frame_count=cf_cnt,
            cache_stale=cache_stale,
            sequence_shot_count=sh_cnt,
            pivot_session_count=pivot_session_count,
            live_soft_ik_on=live_soft_ik_on,
            live_soft_ik_state=live_soft_ik_state,
            live_soft_ik_installed=live_soft_ik_installed,
            limb_hud_on=limb_hud_on,
            bank_pivots=bank_pivots,
            active_bank_pivot=active_bank_pivot,
            ref_deck_clip_count=ref_deck_clip_count,
            ref_deck_open=ref_deck_open,
            ref_deck_board_name=ref_deck_board_name,
            ref_deck_active_board_id=ref_deck_active_board_id,
            ref_deck_boards=ref_deck_boards,
            ref_deck_grid=ref_deck_grid,
            ref_deck_opacity=ref_deck_opacity,
            ref_deck_selected_clip=ref_deck_selected_clip,
            ref_deck_flip_h=ref_deck_flip_h,
            **vid,
            jiggle_configured=jiggle_configured,
            jiggle_mode=jiggle_mode,
            jiggle_preset=jiggle_preset,
            jiggle_support=jiggle_support,
            jiggle_amount=jiggle_amount,
            jiggle_breast=jiggle_breast,
            jiggle_glute=jiggle_glute,
            jiggle_loop=jiggle_loop,
            jiggle_asym=jiggle_asym,
            jiggle_cloth_fabric=jiggle_cloth_fabric,
            jiggle_fabric_zone_mode=jiggle_fabric_zone_mode,
            jiggle_anim_changed=jiggle_anim_changed,
            jiggle_needs_check=jiggle_needs_check,
            jiggle_enabled_count=jiggle_enabled_count,
            jiggle_state_sig=jiggle_state_sig,
        )

    def apply(self, action, value, options, host=None):
        window, scene, vl = self._scene_and_layer(host)
        if scene is None or vl is None:
            return False, card_mod.ERROR_KIND, iface_(card_scene.SCENE_GONE), ""
        arm, mesh, target_obj = _find_targets(vl)
        opts = options or {}

        from .studios.procedural_motion import card_section as proc_motion_sec
        if action in proc_motion_sec.PM_CARD_ACTIONS:
            return proc_motion_sec.dispatch_pm_card_action(self, scene, vl, arm, action, opts)
        from .studios.parametric_character import card_section as param_sec
        if action in param_sec.ANIMATOR_SEC_CHAIN_ACTIONS:
            return param_sec.dispatch_animator_sec_action(scene, vl, arm, mesh, action, opts, card_mod)

        if action in {
            "pose_save", "clip_save", "pose_blend_apply", "pose_mirror_blend",
            "starter_pose_apply", "starter_pose_mirror", "starter_pose_random",
            "com_hud", "secondary_overlap",
        }:
            if arm is None:
                return False, card_mod.ERROR_KIND, iface_(_MSG_NEED_RIG), ""
            from . import v260_card_ctx
            from .studios.pose_library.ops import apply_pose_library_ops
            live_ctx = v260_card_ctx.LiveCardContext(scene, vl)
            entries = self._pose_entries_cached()
            chosen = str(opts.get("pose_entry") or "").strip() or (entries[0][0] if entries else "")
            f0, f1 = _resolve_frame_range(scene, str(opts.get("frame_range") or "ACTION_RANGE"), half_span=12, obj=arm)
            if action in {"starter_pose_apply", "starter_pose_mirror", "starter_pose_random"}:
                other_arms = [o for o in scene.objects if o.type == "ARMATURE" and o != arm]
                params = {
                    "operation": "APPLY_BANK",
                    "armature": arm.name,
                    "partner_armature": (other_arms[0].name if other_arms else None),
                    "blend_factor": float(opts.get("pose_blend", 1.0)),
                    "mirror": action == "starter_pose_mirror",
                    "apply_hands": True,
                    "lock_ground": True,
                }
                if action == "starter_pose_random":
                    params["category"] = str(opts.get("starter_pose_cat") or "ALL")
                    params["random_seed"] = int(opts.get("starter_rand_seed", 1))
                else:
                    params["pose_id"] = str(opts.get("starter_pose_id") or "contrapposto_classic")
            elif action == "pose_save":
                params = {"operation": "SAVE_POSE", "armature": arm.name, "entry_name": f"{arm.name}_Pose_f{scene.frame_current}"}
            elif action == "clip_save":
                params = {"operation": "SAVE_CLIP", "armature": arm.name, "entry_name": f"{arm.name}_Clip_f{f0}_{f1}", "frame_start": f0, "frame_end": f1}
            elif action in {"pose_blend_apply", "pose_mirror_blend"}:
                params = {
                    "operation": "APPLY_BLEND", "armature": arm.name, "entry_name": chosen,
                    "blend_factor": float(opts.get("pose_blend", 0.5)),
                    "mirror": action == "pose_mirror_blend", "frame_start": scene.frame_current,
                }
            elif action == "com_hud":
                params = {"operation": "COM_HUD", "armature": arm.name, "create_overlay_objects": True}
            else:
                params = {"operation": "SECONDARY_OVERLAP", "armature": arm.name, "frame_start": f0, "frame_end": f1}
            rec = apply_pose_library_ops(live_ctx, {"kind": "pose_library_ops", "target": None, "parameters": params})
            self._pose_entries_cached(force=True)
            if not rec.get("ok"):
                return False, card_mod.ERROR_KIND, str(rec.get("message") or rec.get("error") or action), ""
            if rec.get("scene_changed", True):
                v260_card_ctx.push_undo(iface_(TITLE))
            det = rec.get("details") or {}
            if action in {"starter_pose_apply", "starter_pose_mirror", "starter_pose_random"}:
                return True, card_mod.SUCCESS_KIND, iface_("Starter Pose: {name}", name=det.get("title", det.get("pose_id", ""))), ""
            if action == "com_hud":
                state_lbl = iface_("Balanced") if det.get("is_balanced") else iface_("Off-balance")
                return True, card_mod.SUCCESS_KIND, iface_("CoM HUD updated ({state})", state=state_lbl), ""
            if action == "secondary_overlap":
                return True, card_mod.SUCCESS_KIND, iface_("Added overlap pass ({bones} bones)", bones=det.get("bones_processed", 0)), ""
            return True, card_mod.SUCCESS_KIND, iface_("Pose Library: {name}", name=det.get("entry_name", chosen)), ""

        if action in {
            "rig_blueprint_build", "rig_ref_layer_add", "rig_blueprint_rebuild",
            "shot_sculpt_quick", "sticky_pin_quick", "delta_mush_apply",
            "skin_layers_compile", "zm_cache_build", "zm_cache_clear",
            "cage_stream_toggle", "seq_shot_add", "seq_sync_vse",
        }:
            from . import v260_card_ctx
            from .studios.rig_anim_studio import (
                layered_skin as _rls, live_cage_stream as _rlc, playback_seq as _rps, rig_blueprint as _rbp,
            )
            from .studios.rig_anim_studio.ops import apply_rig_anim_studio_ops
            live_ctx = v260_card_ctx.LiveCardContext(scene, vl)
            f0, f1 = _resolve_frame_range(scene, str(opts.get("frame_range") or "SCENE_RANGE"), half_span=12, obj=arm or mesh)

            def _artist_focus_world():
                # Aim quick sculpt/pin at active pose bone head (if selected) or 3D cursor (never floor/ankles blindly).
                if arm is not None and arm.data is not None and arm.data.bones.active is not None:
                    pb = arm.pose.bones.get(arm.data.bones.active.name)
                    if pb is not None:
                        return list(arm.matrix_world @ pb.head)
                cur = getattr(scene, "cursor", None)
                if cur is not None:
                    return list(cur.location)
                return list(mesh.matrix_world.translation) if mesh is not None else [0.0, 0.0, 0.0]

            undo_label = TITLE
            if action == "rig_blueprint_build":
                undo_label = n_("Build Modular Rig")
                params = {"operation": "RIG_BLUEPRINT_BUILD", "preset": str(opts.get("rig_preset") or "HUMANOID_FACE_CURVES")}
            elif action == "rig_ref_layer_add":
                undo_label = n_("Add Rig Layer")
                idx = len(_rbp.read_ref_layers(arm)) + 1 if arm is not None else 1
                params = {"operation": "RIG_REF_LAYER_ADD", "armature": arm.name if arm else None, "layer_name": f"Layer_{idx:02d}_f{scene.frame_current}", "reapply": True}
            elif action == "rig_blueprint_rebuild":
                undo_label = n_("Rebuild Modular Rig")
                params = {"operation": "RIG_BLUEPRINT_REBUILD", "armature": arm.name if arm else None, "preserve_animation": True}
            elif action == "shot_sculpt_quick":
                undo_label = n_("Capture Shot Sculpt")
                params = {
                    "operation": "SHOT_SCULPT_CAPTURE", "target_mesh": mesh.name if mesh else None,
                    "armature": arm.name if arm else None, "frame": int(scene.frame_current),
                    "brush_strokes": [{"brush": "SMOOTH", "center": _artist_focus_world(), "radius": 0.25, "strength": 0.35}],
                }
            elif action == "sticky_pin_quick":
                undo_label = n_("Apply Sticky Pin")
                params = {
                    "operation": "STICKY_PIN_APPLY", "target_mesh": mesh.name if mesh else None,
                    "armature": arm.name if arm else None, "frame_start": int(scene.frame_current),
                    "frame_end": int(min(scene.frame_end, scene.frame_current + 8)),
                    "pin_center": _artist_focus_world(), "pin_radius": 0.22,
                }
            elif action == "delta_mush_apply":
                undo_label = n_("Apply Delta Mush")
                params = {"operation": "DEFORMER_APPLY", "target_mesh": mesh.name if mesh else None, "deformer_kind": "DELTA_MUSH"}
            elif action == "skin_layers_compile":
                undo_label = n_("Bake Skin Weights")
                # Seed (or refresh an untouched auto-seeded) BaseBody layer from current vertex groups.
                if mesh is not None:
                    _rls.refresh_auto_seeded_base_layer(mesh, arm)
                params = {"operation": "SKIN_LAYER_COMPILE", "target_mesh": mesh.name if mesh else None, "armature": arm.name if arm else None}
            elif action == "zm_cache_build":
                undo_label = n_("Build Playback Cache")
                params = {"operation": "PLAYBACK_CACHE_OP", "cache_op": "BUILD", "target_mesh": mesh.name if mesh else None, "frame_start": f0, "frame_end": f1}
            elif action == "zm_cache_clear":
                undo_label = n_("Clear Playback Cache")
                params = {"operation": "PLAYBACK_CACHE_OP", "cache_op": "CLEAR"}
            elif action == "cage_stream_toggle":
                undo_label = n_("Toggle Engine Cage Stream")
                cur_cfg = _rlc.read_cage_stream_config(scene)
                next_on = not bool(cur_cfg and cur_cfg.get("enabled"))
                params = {
                    "operation": "CAGE_STREAM_CONFIG",
                    "target_mesh": mesh.name if mesh else None,
                    "enabled": next_on,
                    "engine": "UNREAL",
                    "subdiv_level": int((cur_cfg or {}).get("subdiv_level", 1)),
                    "push_now": next_on,
                }
            elif action == "seq_shot_add":
                undo_label = n_("Add Sequence Shot")
                sh_n = len(_rps.read_sequence_shots(scene)) + 1
                params = {
                    "operation": "SEQUENCE_SHOT_OP", "sequence_op": "ADD",
                    "shot_name": f"SH{sh_n:02d}",
                    "frame_start": int(scene.frame_current),
                    "frame_end": int(min(scene.frame_end, max(scene.frame_current, scene.frame_current + 24))),
                }
            else:
                undo_label = n_("Sync Sequence VSE")
                params = {"operation": "SEQUENCE_SHOT_OP", "sequence_op": "SYNC_VSE"}
            rec = apply_rig_anim_studio_ops(live_ctx, {"kind": "rig_anim_studio_ops", "target": None, "parameters": params})
            if not rec.get("ok"):
                return False, card_mod.ERROR_KIND, str(rec.get("message") or rec.get("error") or action), ""
            if rec.get("scene_changed", True):
                v260_card_ctx.push_undo(iface_(undo_label))
            m = rec.get("measured") or {}
            if action == "rig_blueprint_build":
                msg = iface_("Built {rig} ({bones} bones, {curves} guide curves)", rig=m.get("armature", ""), bones=m.get("bone_count", 0), curves=len(m.get("guide_curves") or ()))
            elif action == "rig_ref_layer_add":
                msg = iface_("Added rig layer {name} ({cnt} total)", name=m.get("layer_name", ""), cnt=m.get("ref_layer_count", 1))
            elif action == "rig_blueprint_rebuild":
                msg = iface_("Rebuilt {rig} (animation preserved)", rig=m.get("armature", ""))
            elif action == "shot_sculpt_quick":
                msg = iface_("Shot Sculpt {name} ({v} verts moved)", name=m.get("sculpt_name", ""), v=m.get("moved_vertices", 0))
            elif action == "sticky_pin_quick":
                msg = iface_("Pinned {v} verts across F{fs}–F{fe}", v=m.get("pinned_vertices", 0), fs=m.get("frame_start", 0), fe=m.get("frame_end", 0))
            elif action == "delta_mush_apply":
                msg = iface_("Delta Mush active ({it} iterations)", it=m.get("iterations", 8))
            elif action == "skin_layers_compile":
                msg = iface_("Baked {vg} vertex groups ({v} verts)", vg=m.get("vertex_groups_written", 0), v=m.get("weighted_vertices", 0))
            elif action == "zm_cache_build":
                msg = iface_("Cached {f} frames ({mb} MB, zero mutation)", f=m.get("frame_count", 0), mb=m.get("memory_mb", 0))
            elif action == "zm_cache_clear":
                msg = iface_("Cleared {f} cached frames", f=m.get("cleared_frames", 0))
            elif action == "cage_stream_toggle":
                if m.get("enabled"):
                    ed = (m.get("last_packet") or {}).get("editors_reached", 0)
                    msg = iface_("Unreal cage stream ON ({ed} editor linked)", ed=ed)
                else:
                    msg = iface_("Unreal cage stream OFF")
            elif action == "seq_shot_add":
                sh = m.get("shot") or {}
                msg = iface_("Added {name} (F{fs}–F{fe})", name=sh.get("name", "Shot"), fs=sh.get("frame_start", 0), fe=sh.get("frame_end", 0))
            else:
                msg = iface_("Synced {mk} markers & {st} muted VSE strips", mk=m.get("markers_synced", 0), st=m.get("vse_strips_synced", 0))
            warns = list(rec.get("warnings") or ()) or list(m.get("warnings") or ())
            if warns:
                return True, card_mod.WARN_KIND, f"{msg} — {warns[0]}", ""
            return True, card_mod.SUCCESS_KIND, msg, ""

        res = ui_actions.apply_rig_and_space_action(self, action, value, opts, scene, vl, arm, target_obj)
        if res is not None:
            return res
        res = ui_tools.apply_tool_action(action, value, opts, window, scene, vl, arm, mesh, _invoke_view3d_modal)
        if res is not None:
            return res
        return False, card_mod.ERROR_KIND, str(action), ""


class ANGELO_OT_animator_pack_card(bpy.types.Operator):
    """Open the Angelo Animator Tactile Pack corner card"""

    bl_idname = "angelo.animator_pack_card"
    bl_label = "Animator Pack"
    bl_description = "Open the Animator Pack corner card for Puppet Pose, Direct Surface Posing, Modular Procedural Rigs, Reference Layers, Layered Skinning, Shot Sculpt, Sticky Pin, Delta Mush, Live Unreal Cage Streaming, Motion Trails & Pose Library"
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
            arm, mesh, tgt = _find_targets(scope.view_layer())
            scope.take([o for o in (arm, mesh, tgt) if o is not None])
        except card_scene.Refused as why:
            self.report({"ERROR"}, str(why))
            return {"CANCELLED"}
        source = _AnimatorSource(scope)
        card = card_mod.AnimatorPackCard(source)
        from . import workspace_focus
        wanted_tab = self.target_tab or workspace_focus.preferred_tab_for("animator_pack")
        if wanted_tab:
            card.select_target_tab(wanted_tab)
        source.card = card
        card_host.request(card, scope=scope)
        card_host.pump(lambda: True)
        return {"FINISHED"}


class ANGELO_OT_mocap_video_pick(bpy.types.Operator):
    """Choose a video or keypoints JSON file to run Angelo Video MoCap"""

    bl_idname = "angelo.mocap_video_pick"
    bl_label = "Capture Video MoCap"
    bl_description = "Select an MP4/MOV video or keypoints JSON for full-body, hands, face/tongue & VRM springs capture"
    bl_options = {"REGISTER"}

    filepath: bpy.props.StringProperty(subtype="FILE_PATH", options={"SKIP_SAVE"})
    filter_glob: bpy.props.StringProperty(default="*.mp4;*.mov;*.mkv;*.avi;*.webm;*.json", options={"HIDDEN"})
    armature_name: bpy.props.StringProperty(default="", options={"SKIP_SAVE"})
    include_hands: bpy.props.BoolProperty(default=True, options={"SKIP_SAVE"})
    include_face: bpy.props.BoolProperty(default=True, options={"SKIP_SAVE"})
    face_smoothing: bpy.props.StringProperty(default="ADAPTIVE", options={"SKIP_SAVE"})
    gnm_preview: bpy.props.BoolProperty(default=True, options={"SKIP_SAVE"})
    bake_springs: bpy.props.BoolProperty(default=True, options={"SKIP_SAVE"})

    def invoke(self, context, _event):
        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}

    def execute(self, context):
        from types import SimpleNamespace
        from .studios.mocap_studio.blender.ops import apply_mocap_studio_ops

        path = str(self.filepath or "").strip()
        if not path:
            return {"CANCELLED"}
        scene = context.scene
        vl = context.view_layer
        arm = scene.objects.get(self.armature_name) if self.armature_name else None
        live_ctx = SimpleNamespace(scene=scene, view_layer=vl, active_object=arm, is_live_card=True)
        finish = ["CLEAN", "CONTACTS", "SPRINGS"] if self.bake_springs else ["CLEAN", "CONTACTS"]
        rec = apply_mocap_studio_ops(live_ctx, {
            "kind": "mocap_studio_ops",
            "target": arm.name if arm is not None else None,
            "parameters": {
                "operation": "VIDEO",
                "target": arm.name if arm is not None else None,
                "args": {
                    "filepath": path,
                    "include_hands": bool(self.include_hands),
                    "include_face": bool(self.include_face),
                    "face_smoothing": str(self.face_smoothing or "ADAPTIVE").upper(),
                    "gnm_preview": bool(self.gnm_preview),
                    "finish": finish,
                },
            },
        })
        if not rec.get("ok"):
            self.report({"ERROR"}, str(rec.get("message") or rec.get("error") or rpt_("Video capture failed")))
            return {"CANCELLED"}
        if rec.get("scene_changed"):
            try:
                bpy.ops.ed.undo_push(message="MoCap Studio VIDEO")  # i18n: Blender undo step label
            except RuntimeError:
                pass
        data = rec.get("data") or {}
        if data.get("job_id"):
            self.report({"INFO"}, rpt_("Video MoCap job started ({job_id}).", job_id=data["job_id"]))
        else:
            self.report({"INFO"}, rpt_("Video MoCap complete."))
        card_host.refresh(card_mod.KIND)
        return {"FINISHED"}


CLASSES = (*ap_ops.OP_CLASSES, ANGELO_OT_animator_pack_card, ANGELO_OT_mocap_video_pick)


def register():
    tg.register()
    pops.register()
    sl.register()
    px.register()
    ro.register()
    pt.register()
    ssets.register()
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    chat_destinations.register(chat_destinations.Feature(
        "animator_pack", TITLE, WHY, glyph=GLYPH, order=62,
        operator="angelo.animator_pack_card", owner="animator_pack_ui", opens="card",
        keywords=("puppet", "hand feel", "tween", "breakdown", "plant feet", "space switch", "camera space", "bone mask", "ghost", "speed ghost", "onion skin", "motion trail", "bezier handle", "arc tracker", "ease preset", "even speed", "face travel", "auto rotate", "picker", "selection set", "sliders", "stagger", "temp pivot", "multi-pivot", "multi pivot", "pivot bank", "pose pivot", "sparse pivot", "xform", "global offset", "repath", "mirror animation", "ik", "fk", "bake", "arm ik", "mmd", "knee pop", "elbow pop", "soft ik", "live soft ik", "limb hud", "hyperextension", "anti-pop", "leg pop", "action layer", "animo", "animbot", "pose library", "clip library", "center of mass", "com hud", "spring overlap", "ref deck", "reference video", "video reference", "movespirit", "contact sheet", "draw over", "plumb line", "grayscale ref", "beat note", "video mocap", "dance video", "green man", "gnm body", "vrm springs", "body jiggle", "jiggle", "jiggle physics", "breast", "butt", "glute", "soft tissue", "physbone", "springbone", "rumba", "modular rig", "procedural rig", "reference layer", "direct surface", "shot sculpt", "sticky pin", "delta mush", "rbf", "voronoi", "layered skin", "matrix curve", "live cage", "cage stream", "cached playback", "playback cache", "sequence", "multi-shot", "unreal", "secondary chains", "skirt bones", "ribbon bones", "coat tail bones", "ponytail bones"),  # i18n: search keywords
    ))


def unregister():
    try:
        limb_hud.disable_hud()
    except Exception:
        pass
    try:
        from .studios.rig_anim_studio.ops import cleanup_rig_anim_studio
        cleanup_rig_anim_studio()
    except Exception:
        pass
    chat_destinations.unregister("animator_pack")
    if card_host.is_active(card_mod.KIND):
        card_host.close("done")
    card_host.withdraw(card_mod.KIND)
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
    ssets.unregister()
    pt.unregister()
    ro.unregister()
    px.unregister()
    sl.unregister()
    pops.unregister()
    tg.unregister()
