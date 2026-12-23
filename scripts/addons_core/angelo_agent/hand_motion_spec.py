# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Closed typed schemas and constants for Angelo v3.3.0 Hand Motion Library (NO_NUMPY_OK).

Exposes 2 scene-program verbs backed by the bundled MIT Handcraft 64-take bilateral library:
- ``hand_motion_catalog``: read-only search/list/inspect over the 64 hand animations, groups,
  contact windows, event markers, and synchronized partner pairs.
- ``hand_motion_apply``: retargets any clip (L / R / Both, optional synchronized partner,
  optional wrist layer, loop/trim, speed, FPS resampling, optional SDF prop settle, optional
  single-action export flatten) onto any humanoid deform or control rig via bone-roll-invariant
  anatomical ``(flex, spread, twist)`` frames on dedicated owned NLA tracks.
"""

from .action_schema_types import (
    NULLABLE_POINTER,
    POINTER,
    array,
    boolean,
    enum,
    integer,
    nullable,
    number,
    obj,
    text,
)

HAND_TRACK_PREFIX = "Angelo Hand"
WRIST_TRACK_PREFIX = "Angelo Wrist"
HAND_MOTION_OWNER_PROP = "angelo_hand_motion_v1"

HAND_SIDES = ("LEFT", "RIGHT", "BOTH")
SYNC_MODES = ("SAME_TAKE", "PARTNER")
APPLY_MODES = ("NLA_LAYER", "FLATTEN_ACTION")
HAND_GROUPS = (
    "ALL",
    "PRESENCE",
    "SIGNALS",
    "DEXTERITY",
    "TOUCH",
    "GRIPS",
    "MANIPULATION",
    "CLIMBING",
    "EXCHANGE",
)

HAND_MOTION_CATALOG_SCHEMA = obj({
    "query": text(64, default=""),
    "group": enum(HAND_GROUPS, "ALL"),
    "clip_id": nullable(text(64)),
    "loop_only": boolean(False),
    "with_contacts_only": boolean(False),
    "limit": integer(1, 64, 16),
    "offset": integer(0, 63, 0),
})

HAND_MOTION_APPLY_SCHEMA = obj({
    "clip_id": text(64, default="Rest"),
    "side": enum(HAND_SIDES, "BOTH"),
    "sync_mode": enum(SYNC_MODES, "PARTNER"),
    "apply_mode": enum(APPLY_MODES, "NLA_LAYER"),
    "start_frame": integer(-100000, 100000, 1),
    "speed": number(0.1, 4.0, 1.0),
    "loops": number(0.1, 16.0, 1.0),
    "trim_start_s": number(0.0, 30.0, 0.0),
    "trim_end_s": nullable(number(0.0, 30.0)),
    "blend_in_frames": integer(0, 60, 4),
    "blend_out_frames": integer(0, 60, 4),
    "include_wrist": boolean(False),
    "wrist_influence": number(0.0, 1.0, 0.65),
    "wrist_limit_deg": number(10.0, 90.0, 55.0),
    "strength": number(0.0, 1.5, 1.0),
    "compensate_rest_curl": boolean(True),
    "clamp_to_limits": boolean(True),
    "pad_compression_keys": boolean(False),
    "settle_prop": NULLABLE_POINTER,
    "settle_clearance_mm": number(0.0, 10.0, 1.0),
    "hand_bone": nullable(text(64)),
    "thumb_bone": nullable(text(64)),
    "palm_normal": nullable(array(number(-100.0, 100.0), 3, 3)),
    "flatten_action_name": nullable(text(63)),
    "clear_existing": boolean(False),
}, required=("clip_id",))

HAND_MOTION_SCHEMAS = {
    "hand_motion_catalog": HAND_MOTION_CATALOG_SCHEMA,
    "hand_motion_apply": HAND_MOTION_APPLY_SCHEMA,
}
HAND_MOTION_CREATE_KINDS = frozenset()
HAND_MOTION_SCENE_KINDS = frozenset({"hand_motion_catalog"})
HAND_MOTION_MUTATIONS = {
    "hand_motion_catalog": (),
    "hand_motion_apply": ("armature", "action"),
}
HAND_MOTION_GEOMETRY_KEEPS = frozenset({"hand_motion_catalog", "hand_motion_apply"})
HAND_MOTION_NOTES = {
    "hand_motion_catalog": (
        "hand_motion_catalog: read-only search/list/inspect over Angelo's bundled 64 MIT Handcraft "
        "bilateral 60 fps hand animations (groups, duration, loopability, contact windows, events, partners)."
    ),
    "hand_motion_apply": (
        "hand_motion_apply: retargets any of the 64 bilateral hand animations onto a character armature's "
        "left, right, or both hands via bone-roll-invariant anatomical frames (deform or control rigs), "
        "layering on dedicated NLA tracks over full-body clips or flattening into one export-ready Action."
    ),
}


def hand_motion_spec_rules():
    def _canon_apply(result, _raw):
        p = result["parameters"]
        cid = str(p.get("clip_id") or "").strip()
        if not cid:
            raise ValueError("hand_motion_apply requires a non-empty clip_id")
        p["clip_id"] = cid
        ts = float(p.get("trim_start_s", 0.0))
        te = p.get("trim_end_s")
        if te is not None and float(te) <= ts:
            raise ValueError("hand_motion_apply trim_end_s must be greater than trim_start_s")
        pn = p.get("palm_normal")
        if pn is not None and (pn[0] * pn[0] + pn[1] * pn[1] + pn[2] * pn[2]) < 1e-12:
            raise ValueError("hand_motion_apply palm_normal must be non-zero")
    return {"hand_motion_apply": _canon_apply}


def hand_motion_references(operation):
    if operation.get("kind") != "hand_motion_apply":
        return []
    p = operation.get("parameters") or {}
    ref = p.get("settle_prop")
    if isinstance(ref, str) and ref.strip():
        return [ref]
    if isinstance(ref, dict) and isinstance(ref.get("object"), str):
        return [ref["object"]]
    return []


def hand_motion_written_extra(_operation):
    return []


def hand_motion_work_counts(kind, params, base_counts):
    v, e, f = int(base_counts[0]), int(base_counts[1]), int(base_counts[2])
    if kind == "hand_motion_catalog":
        return 0, 0, 0
    frames = max(1, int(round(180 * float(params.get("loops", 1.0)) / max(0.1, float(params.get("speed", 1.0))))))
    sides = 2 if params.get("side") == "BOTH" else 1
    return max(v, frames * 16 * sides), e, f
