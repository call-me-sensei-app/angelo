# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Collapsible Prompt Timeline UI section & inline editor for Pose Connector (ComboCard).

Features inline prompt text editing, continuous duration resizing, per-strip & global seeds,
pose-chaining/include toggles, reordering, pagination beyond 6 strips, real incremental generation
via ``motion_prompt_job.submit_prompt_sequence``, and isolated ``selected_timeline_idx`` tracking
so prompt strips never collide with ``card.selected`` (pose index). Tracks IDs by ``session_uid``.
"""

import random

import bpy

from . import card_kit as kit, card_scene, motion_combo as poses, motion_combo_nla as combo_nla
from . import motion_combo_spec as spec, motion_combo_text as T, motion_prompt_timeline as pt
from . import ui_kit_field as field
from .job_motion_spec import MAX_SECONDS, MAX_SEED, MAX_TEXT, MIN_SECONDS
from .ui_text import iface_

DEFAULT_PROMPT_TEXT = "A person walks forward"   # i18n: English default sent to motion model; placeholder is translated.
PAGE_SIZE = 6


def _scene_fps(scene):
    return float(scene.render.fps) / max(float(scene.render.fps_base), 1e-6) if scene else 30.0


def init_prompt_state(card, saved):
    """Initialize Prompt Timeline state on ``ComboCard`` without clobbering pose selection."""
    card.selected_timeline_idx = 0
    card.prompt_global_seed = int(saved.get("global_seed", 0)) if isinstance(saved, dict) else 0
    card.prompt_text_field = field.FieldState(text="", editing=False)
    card.prompt_editing_id = ""
    card.prompt_page_limit = PAGE_SIZE


def prompt_version(card):
    fs = getattr(card, "prompt_text_field", None)
    return (
        int(getattr(card, "prompt_global_seed", 0)),
        int(getattr(card, "selected_timeline_idx", 0)),
        getattr(card, "prompt_editing_id", ""),
        int(getattr(card, "prompt_page_limit", PAGE_SIZE)),
        (fs.text, fs.editing) if fs is not None else ("", False),
    )


def prompt_editor_fields(card):
    fs = getattr(card, "prompt_text_field", None)
    return (fs,) if fs is not None and card.open_section == "prompts" else ()


def prompt_key_event(card, event, host):
    fs = getattr(card, "prompt_text_field", None)
    if fs is None or not fs.editing or card.open_section != "prompts":
        return False
    outcome = field.handle_event(fs, event, clipboard=lambda: bpy.context.window_manager.clipboard)
    if outcome is None:
        return False
    fs.text = fs.text[:MAX_TEXT]
    if outcome == "submit":
        fs.editing = False
        rig, scene = card.rig_object(), card_scene.scene(card, host)
        if rig is not None:
            _apply_edited_text(card, rig, scene)
    elif outcome == "cancel":
        fs.editing = False
    card._version += 1
    return True


def _merged_items(card, rig):
    from .motion_combo_ops import effective_timeline_items
    base = effective_timeline_items(card)
    return combo_nla.items_from_rig_nla(rig, base) if rig is not None else list(base)


def _status_label(status):
    return iface_({
        "CACHED": T.PROMPT_CACHED,
        "RUNNING": T.PROMPT_RUNNING,
        "FAILED": T.PROMPT_FAILED,
        "SKIPPED": T.PROMPT_SKIPPED,
    }.get(status, T.PROMPT_PENDING))


def _sync_field_to_strip(card, item):
    sid = item.get("id", "")
    if getattr(card, "prompt_editing_id", "") != sid:
        card.prompt_editing_id = sid
        card.prompt_text_field = field.FieldState(text=str(item.get("text", "")), editing=False)


def draw_prompt_timeline_section(card, b, items):
    """Draw the collapsible Prompt Timeline section with inline editor inside Pose Connector."""
    b.disclosure("prompts", iface_(T.PROMPT_SECTION), card.open_section == "prompts")
    if card.open_section != "prompts":
        b.gap(6)
        return
    b.gap(6)
    g_seed = int(getattr(card, "prompt_global_seed", 0))
    existing_actions = {a.name for a in bpy.data.actions}
    plan = pt.plan_incremental_generation(items, global_seed=g_seed, existing_actions=existing_actions)
    prompts = [(i, it) for i, it in enumerate(plan["items"]) if it.get("kind") == "prompt"]
    b.paragraph(
        iface_(T.PROMPT_SUMMARY, total=len(prompts), cached=len(plan["reused"]), pending=len(plan["to_generate"])),
        12, kit.MUTED,
    )
    b.gap(4)
    b.buttons([
        ("prompt_seed_dec", None, "-1", "secondary", g_seed > 0),   # i18n: numeric step
        ("prompt_seed_inc", None, "+1", "secondary", g_seed < MAX_SEED),   # i18n: numeric step
        ("prompt_seed_rand", None, iface_(T.PROMPT_SEED_BTN, seed=g_seed), "secondary", True),
    ], align="left", size=11.5, height=25)
    b.gap(6)
    sel_idx = int(getattr(card, "selected_timeline_idx", -1))
    limit = int(getattr(card, "prompt_page_limit", PAGE_SIZE))
    for idx, item in prompts[:limit]:
        tag = _status_label(item.get("status"))
        secs = "%g" % round(float(item.get("seconds", 3.0)), 2)
        is_sel = idx == sel_idx
        b.buttons([
            ("prompt_select", str(idx),
             iface_(T.PROMPT_ROW, status=tag, name=item.get("name", ""), seconds=secs),
             "primary" if is_sel else "secondary", True),
        ], align="left", size=11.5, height=26)
        if is_sel:
            _draw_selected_editor(card, b, idx, item, len(plan["items"]))
        b.gap(4)
    remaining = len(prompts) - limit
    if remaining > 0:
        b.buttons([("prompt_show_more", None, iface_(T.PROMPT_SHOW_MORE, count=remaining), "ghost", True)],
                  align="left", size=11.5, height=24)
        b.gap(4)
    b.buttons([
        ("prompt_add", None, iface_(T.PROMPT_ADD), "secondary", True),
        ("prompt_generate", None, iface_(T.PROMPT_GENERATE_MISSING), "primary", bool(plan["to_generate"])),
    ], align="left", size=12, height=28)
    b.gap(6)


def _draw_selected_editor(card, b, idx, item, total_items):
    _sync_field_to_strip(card, item)
    b.gap(4)
    b.text_field("prompt_text_focus", str(idx), card.prompt_text_field, placeholder=iface_(T.PROMPT_PLACEHOLDER))
    b.gap(3)
    cur_s = float(item.get("seconds", 3.0))
    cur_seed = int(item.get("seed", 0))
    use_g = bool(item.get("use_global_seed", True))
    b.buttons([
        ("prompt_apply_text", str(idx), iface_(T.PROMPT_APPLY_TEXT), "secondary", bool(card.prompt_text_field.text.strip())),
        ("prompt_shorter", str(idx), iface_(T.STEP_DEC), "ghost", cur_s - 0.5 >= MIN_SECONDS - 1e-6),
        ("prompt_longer", str(idx), iface_(T.STEP_INC), "ghost", cur_s + 0.5 <= MAX_SECONDS + 1e-6),
    ], align="left", size=11.5, height=24)
    b.gap(3)
    b.buttons([
        ("prompt_toggle_seed_mode", str(idx),
         iface_(T.PROMPT_SEED_GLOBAL if use_g else T.PROMPT_SEED_OWN, seed=cur_seed), "ghost", True),
        ("prompt_strip_seed_rand", str(idx), iface_(T.SEED_RANDOM), "ghost", not use_g),
        ("prompt_toggle_chain", str(idx),
         iface_(T.PROMPT_CHAIN_ON if item.get("chain_from_previous", True) else T.PROMPT_CHAIN_OFF), "ghost", True),
        ("prompt_toggle_include", str(idx),
         iface_(T.PROMPT_INC_ON if item.get("include_in_generation", True) else T.PROMPT_INC_OFF), "ghost", True),
    ], align="left", size=11.5, height=24)
    b.gap(3)
    b.buttons([
        ("prompt_move_up", str(idx), iface_(T.EARLIER), "ghost", idx > 0),
        ("prompt_move_down", str(idx), iface_(T.LATER), "ghost", idx + 1 < total_items),
        ("prompt_remove", str(idx), iface_(T.DELETE), "ghost", True),
    ], align="left", size=11.5, height=24)
    if item.get("error_note"):
        b.paragraph(item["error_note"], 11.5, kit.AMBER)


def _apply_edited_text(card, rig, scene):
    items = _merged_items(card, rig)
    idx = int(getattr(card, "selected_timeline_idx", -1))
    txt = card.prompt_text_field.text.strip()
    if not txt or not (0 <= idx < len(items)) or items[idx].get("kind") != "prompt":
        return
    updated, pruned = pt.edit_prompt_slot(items, idx, text=txt, fps=_scene_fps(scene), transitions=card.transitions)
    _commit_items(card, rig, updated, transitions=pruned, selected_timeline=idx)


def perform_prompt_action(card, action, value, rig, scene, host=None):
    """Execute a Prompt Timeline action on ``ComboCard``; returns True if handled."""
    if action == "prompt_show_more":
        card.prompt_page_limit = int(getattr(card, "prompt_page_limit", PAGE_SIZE)) + PAGE_SIZE
        return True
    if action == "prompt_select":
        idx = int(value)
        card.selected_timeline_idx = idx
        items = _merged_items(card, rig)
        if 0 <= idx < len(items) and items[idx].get("kind") == "prompt":
            _sync_field_to_strip(card, items[idx])
        return True
    if action == "prompt_text_focus":
        card.prompt_text_field.editing = True
        return True
    if action == "prompt_apply_text":
        card.prompt_text_field.editing = False
        _apply_edited_text(card, rig, scene)
        return True
    if action == "prompt_seed_dec":
        card.prompt_global_seed = max(0, int(getattr(card, "prompt_global_seed", 0)) - 1)
        _save_global_seed(card, rig)
        return True
    if action == "prompt_seed_inc":
        card.prompt_global_seed = min(MAX_SEED, int(getattr(card, "prompt_global_seed", 0)) + 1)
        _save_global_seed(card, rig)
        return True
    if action == "prompt_seed_rand":
        card.prompt_global_seed = random.SystemRandom().randint(1, 999999)
        _save_global_seed(card, rig)
        return True
    if action == "prompt_add":
        items = _merged_items(card, rig)
        target_f = None if items else int(scene.frame_current) if scene is not None else 1
        updated, idx = pt.add_prompt_slot(
            items, DEFAULT_PROMPT_TEXT, 3.0, target_frame=target_f,
            fps=_scene_fps(scene), seed=int(getattr(card, "prompt_global_seed", 0)),
        )
        _commit_items(card, rig, updated, selected_timeline=idx)
        _sync_field_to_strip(card, updated[idx])
        card.prompt_text_field.editing = True
        return True
    if action in ("prompt_shorter", "prompt_longer"):
        idx = int(value)
        items = _merged_items(card, rig)
        if 0 <= idx < len(items) and items[idx].get("kind") == "prompt":
            delta = -0.5 if action == "prompt_shorter" else 0.5
            new_s = max(MIN_SECONDS, min(MAX_SECONDS, round((float(items[idx]["seconds"]) + delta) * 2.0) / 2.0))
            updated, pruned = pt.resize_prompt_slot(items, idx, new_s, fps=_scene_fps(scene), transitions=card.transitions)
            _commit_items(card, rig, updated, transitions=pruned, selected_timeline=idx)
        return True
    if action == "prompt_toggle_seed_mode":
        idx = int(value)
        items = _merged_items(card, rig)
        if 0 <= idx < len(items) and items[idx].get("kind") == "prompt":
            use_g = not bool(items[idx].get("use_global_seed", True))
            updated, pruned = pt.edit_prompt_slot(items, idx, use_global_seed=use_g, transitions=card.transitions)
            _commit_items(card, rig, updated, transitions=pruned, selected_timeline=idx)
        return True
    if action == "prompt_strip_seed_rand":
        idx = int(value)
        items = _merged_items(card, rig)
        if 0 <= idx < len(items) and items[idx].get("kind") == "prompt":
            updated, pruned = pt.edit_prompt_slot(
                items, idx, seed=random.SystemRandom().randint(1, 999999),
                use_global_seed=False, transitions=card.transitions,
            )
            _commit_items(card, rig, updated, transitions=pruned, selected_timeline=idx)
        return True
    if action == "prompt_toggle_chain":
        idx = int(value)
        items = _merged_items(card, rig)
        if 0 <= idx < len(items) and items[idx].get("kind") == "prompt":
            updated, pruned = pt.edit_prompt_slot(
                items, idx, chain_from_previous=not bool(items[idx].get("chain_from_previous", True)),
                transitions=card.transitions,
            )
            _commit_items(card, rig, updated, transitions=pruned, selected_timeline=idx)
        return True
    if action == "prompt_toggle_include":
        idx = int(value)
        items = _merged_items(card, rig)
        if 0 <= idx < len(items) and items[idx].get("kind") == "prompt":
            updated, pruned = pt.edit_prompt_slot(
                items, idx, include_in_generation=not bool(items[idx].get("include_in_generation", True)),
                transitions=card.transitions,
            )
            _commit_items(card, rig, updated, transitions=pruned, selected_timeline=idx)
        return True
    if action in ("prompt_move_up", "prompt_move_down"):
        idx = int(value)
        items = _merged_items(card, rig)
        dst = idx - 1 if action == "prompt_move_up" else idx + 1
        if 0 <= idx < len(items) and 0 <= dst < len(items):
            updated, pruned = pt.reorder_prompt_slot(items, idx, dst, transitions=card.transitions)
            _commit_items(card, rig, updated, transitions=pruned, selected_timeline=dst)
        return True
    if action == "prompt_remove":
        idx = int(value)
        items = _merged_items(card, rig)
        if 0 <= idx < len(items):
            updated, pruned = spec.delete_timeline_item(items, idx, transitions=card.transitions)
            _commit_items(card, rig, updated, transitions=pruned, selected_timeline=max(0, idx - 1))
        return True
    if action == "prompt_generate":
        from . import motion_prompt_job, ui
        from .motion_card_actions import refusal_text
        g_seed = int(getattr(card, "prompt_global_seed", 0))
        window = host.window() if host is not None and hasattr(host, "window") else bpy.context.window
        try:
            res = motion_prompt_job.submit_prompt_sequence(
                ui.get_controller(), window, rig, global_seed=g_seed, card=card)
            if res["queued"] == 0:
                card.status_note = iface_(T.PROMPT_ALL_READY, count=res["reused"])
            else:
                card.status_note = iface_(T.PROMPT_QUEUED, pending=res["pending"], reused=res["reused"])
            card.error = ""
        except Exception as err:   # noqa: BLE001
            card.error = refusal_text(err)
        return True
    return False


def _save_global_seed(card, rig):
    items = _merged_items(card, rig)
    poses.save_timeline_on_rig(rig, {"items": items, "transitions": card.transitions,
                                     "global_seed": int(getattr(card, "prompt_global_seed", 0))})


def _commit_items(card, rig, items, *, transitions=None, selected_timeline=None):
    pruned = spec.prune_stale_transitions(items, card.transitions if transitions is None else transitions)
    card.timeline_items = items
    card.transitions = pruned
    if selected_timeline is not None:
        card.selected_timeline_idx = max(0, min(int(selected_timeline), max(0, len(items) - 1)))
    poses.sync_nla_clips(rig, items)
    poses.save_timeline_on_rig(rig, {"items": items, "transitions": pruned,
                                     "global_seed": int(getattr(card, "prompt_global_seed", 0))})
    card._refresh_ghost_overlay()
