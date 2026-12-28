# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Non-destructive MoCap Offset Layers using NLA ``COMBINE`` (never ``ADD`` for quaternions!).

Keeps the raw captured mocap Action read-only on the base NLA track and stacks an editable
``COMBINE`` offset Action on top so artists can fix character proportions, wide armor, or gaze
without destroying a single raw mocap keyframe.
"""

from __future__ import annotations

OFFSET_TRACK_PREFIX = "MoCap_Offset"
BASE_TRACK_NAME = "MoCap_Raw_Base"


def create_offset_layer(arm_obj, *, layer_name: str = "MoCap_Offset", influence: float = 1.0) -> dict:
    """Push current Action onto a read-only base NLA track and create a ``COMBINE`` offset layer."""
    import bpy

    ad = arm_obj.animation_data or arm_obj.animation_data_create()
    raw_action = ad.action
    if raw_action is None:
        raise ValueError(f"Armature '{arm_obj.name}' has no active Action to layer over")

    # Push base action into NLA track if not already tracked
    base_track = ad.nla_tracks.get(BASE_TRACK_NAME)
    if base_track is None:
        base_track = ad.nla_tracks.new()
        base_track.name = BASE_TRACK_NAME
        f_start = int(round(raw_action.frame_range[0])) if raw_action.frame_range else 1
        strip = base_track.strips.new(raw_action.name, f_start, raw_action)
        strip.blend_type = "REPLACE"
        strip.extrapolation = "HOLD"
        base_track.lock = True
        arm_obj["angelo_mocap_raw_action"] = raw_action.name

    # Create offset action and bind it active with COMBINE blend (quaternion-safe!)
    offset_name = str(layer_name or OFFSET_TRACK_PREFIX)
    offset_act = bpy.data.actions.new(name=f"{arm_obj.name}_{offset_name}")
    ad.action = offset_act
    if len(offset_act.slots):
        ad.action_slot = offset_act.slots[0]
    else:
        ad.action_slot = offset_act.slots.new(id_type="OBJECT", name=arm_obj.name)
    ad.action_blend_type = "COMBINE"
    ad.action_influence = max(0.0, min(1.0, float(influence)))

    return {
        "raw_action": raw_action.name,
        "offset_action": offset_act.name,
        "blend_type": "COMBINE",
        "influence": float(ad.action_influence),
        "base_track_locked": bool(base_track.lock),
    }


def list_offset_layers(arm_obj) -> dict:
    """Inspect active raw base track & offset layers on ``arm_obj``."""
    ad = getattr(arm_obj, "animation_data", None)
    if ad is None:
        return {"raw_action": None, "active_action": None, "tracks": []}
    tracks = []
    for tr in ad.nla_tracks:
        tracks.append({
            "name": tr.name,
            "muted": bool(tr.mute),
            "locked": bool(tr.lock),
            "strips": [
                {
                    "name": st.name,
                    "action": st.action.name if st.action else "",
                    "blend_type": str(st.blend_type),
                    "influence": float(st.influence),
                }
                for st in tr.strips
            ],
        })
    return {
        "raw_action": str(arm_obj.get("angelo_mocap_raw_action") or ""),
        "active_action": ad.action.name if ad.action else None,
        "action_blend_type": str(getattr(ad, "action_blend_type", "REPLACE")),
        "action_influence": float(getattr(ad, "action_influence", 1.0)),
        "tracks": tracks,
    }


def toggle_offset_layer(arm_obj, *, influence: float | None = None) -> dict:
    """Mute/unmute or adjust influence of the active offset layer without deleting keyframes."""
    ad = getattr(arm_obj, "animation_data", None)
    if ad is None:
        raise ValueError(f"Armature '{arm_obj.name}' has no animation_data")
    if influence is None:
        ad.action_influence = 0.0 if float(ad.action_influence) > 0.01 else 1.0
    else:
        ad.action_influence = max(0.0, min(1.0, float(influence)))
    return {
        "active_action": ad.action.name if ad.action else None,
        "action_influence": float(ad.action_influence),
    }


def bake_offset_layer(scene, arm_obj, *, new_action_name: str | None = None) -> dict:
    """Bake evaluated base + COMBINE offset tracks into a standalone Action, keeping raw Action intact."""
    from .apply import read_armature_action_clip, write_armature_action_clip

    ad = getattr(arm_obj, "animation_data", None)
    if ad is None:
        raise ValueError(f"Armature '{arm_obj.name}' has no animation_data")
    raw_name = str(arm_obj.get("angelo_mocap_raw_action") or "")
    # Compute union frame range across base NLA strips AND active offset action
    bounds: list[int] = []
    for tr in ad.nla_tracks:
        if tr.mute:
            continue
        for st in tr.strips:
            bounds.append(int(round(float(st.frame_start))))
            bounds.append(int(round(float(st.frame_end))))
    if ad.action is not None and ad.action.frame_range:
        r0, r1 = float(ad.action.frame_range[0]), float(ad.action.frame_range[1])
        if r1 >= r0 and (r0 != 0.0 or r1 != 0.0):
            bounds.extend([int(round(r0)), int(round(r1))])
    f0 = min(bounds) if bounds else None
    f1 = max(bounds) if bounds else None
    clip = read_armature_action_clip(scene, arm_obj, frame_start=f0, frame_end=f1)
    # Mute base NLA tracks after reading evaluated pose so baked action plays cleanly alone
    for tr in ad.nla_tracks:
        if tr.name == BASE_TRACK_NAME:
            tr.mute = True
    baked = write_armature_action_clip(
        arm_obj,
        clip["frames"],
        clip["quats"],
        clip["locs"],
        action_name=new_action_name or f"{arm_obj.name}_BakedOffset",
        create_new_action=True,
    )
    ad.action_blend_type = "REPLACE"
    ad.action_influence = 1.0
    return {
        "baked_action": baked.name,
        "raw_action_preserved": raw_name,
        "frames": int(len(clip["frames"])),
    }
