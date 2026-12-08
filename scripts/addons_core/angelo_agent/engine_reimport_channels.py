# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Keyed channel and motion evidence for each owner in a named export take."""

import math
import re
from dataclasses import dataclass

from .engine_reimport import _finding
from .engine_reimport_detail import SCALE_TOLERANCE

_TRANSFORM = re.compile(
    r'(pose\.bones\["((?:\\.|[^"\\])*)"\]\.)?'
    r'((?:delta_)?(?:location|scale|rotation_euler|rotation_quaternion|rotation_axis_angle))'
)
_ROTATION_WIDTH = {"rotation_euler": 3, "rotation_quaternion": 4, "rotation_axis_angle": 4}


@dataclass
class SlotEvidence:
    identifier: str
    channels: dict  # (RNA data path, array index) -> sample values, or None when evidence is ambiguous.


def with_take(finding, take, channels=()):
    """Carry names with the finding so report surfaces can translate their own labels."""
    finding["facts"].update(take=take, channels=list(channels[:4]))
    return finding


def conflicting_fbx_slot(take, owner, slot):
    finding = with_take(_finding("reimport_take_slot_conflict", "warn", owner.name,
                                 "The FBX take %s has competing source slots on %s. Slot %s cannot be "
                                 "verified independently." % (take, owner.name, slot.identifier),
                                 "one slot per owner in each FBX take", "slot %s" % slot.identifier), take)
    finding["facts"]["slot"] = slot.identifier
    return finding


def skipped_gltf_track(subject, track, strip_count):
    finding = _finding("reimport_nla_track_skipped", "warn", subject,
                       "Actions mode skipped NLA track %s on %s (%d strips total)" %
                       (track, subject, strip_count), "one unmuted action strip per track in Actions mode",
                       "%d strips total" % strip_count)
    finding["facts"]["track"] = track
    return finding


def describe_slot(action, slot, frames):
    from io_scene_fbx.export_fbx_bin import action_slot_curves
    channels = {}
    for curve in action_slot_curves(action, slot):
        if curve.mute or not (len(curve.keyframe_points) or len(curve.sampled_points)):
            continue
        key = (curve.data_path, curve.array_index)
        # Several F-curves can address one property. Their individual values do not establish the blended result.
        values = tuple(curve.evaluate(frame) for frame in frames) if key not in channels else ()
        channels[key] = values if values and all(math.isfinite(value) for value in values) else None
    return SlotEvidence(slot.identifier, channels)


def _has_pose(part, expected, arrived):
    return all(poses and poses["samples"] and all(part in sample for sample in poses["samples"].values())
               for poses in (expected, arrived))


def _rotation_converted(prefix, prop, channels):
    """For a different RNA rotation representation, require all of its components and compare the pose."""
    if prop not in _ROTATION_WIDTH or any((prefix + prop, i) in channels for i in range(_ROTATION_WIDTH[prop])):
        return False
    return any(all((prefix + other, i) in channels for i in range(width))
               for other, width in _ROTATION_WIDTH.items() if other != prop)


def _compare_channels(kind, wanted, got, poses):
    missing, changed, limited = [], [], []
    for (path, index), values in sorted(wanted.items()):
        key = path, index
        label = "%s[%d]" % key
        transform = _TRANSFORM.fullmatch(path) if kind == "OBJECT" else None
        with_pose = False
        if transform is not None:
            prefix, bone, prop = transform.groups()
            if bone:
                from bpy.utils import unescape_identifier
                bone = unescape_identifier(bone)
            with_pose = _has_pose(bone or "", *poses)
            if key not in got and with_pose:
                prefix = prefix or ""
                base = prop.removeprefix("delta_")
                # FBX and glTF can bake an object's delta transform into its regular transform.
                if (prefix + base, index) in got or _rotation_converted(prefix, base, got):
                    continue
        if key not in got:
            missing.append(label)
        elif not with_pose:
            read = got[key]
            if values is None or read is None or len(values) != len(read):
                limited.append(label)
            elif not all(math.isclose(a, b, rel_tol=SCALE_TOLERANCE, abs_tol=1e-6) for a, b in zip(values, read)):
                changed.append(label)
    return missing, changed, limited


def findings(pairs, expected, arrived, source_poses, arrived_poses):
    """Require channels per take and contributor, and qualify records with only binding evidence."""
    out = []
    for take, slots in expected.items():
        got = {(pairs.get(obj), kind): (obj, slot) for (obj, kind), slot in arrived.get(take, {}).items()}
        for (owner, kind), slot in sorted(slots.items()):
            match = got.get((owner, kind))
            if match is None:
                channels = ["%s[%d]" % key for key in sorted(slot.channels)[:4]]
                out.append(with_take(_finding("reimport_take_slot", "warn", owner,
                                              "%s is missing an animation binding on %s (%s)" % (take, owner, kind),
                                              "%s slot %s" % (kind, slot.identifier), "missing keyed slot"),
                                     take, channels))
                continue
            obj, read = match
            poses = source_poses.get(owner, {}).get(take), arrived_poses.get(obj, {}).get(take)
            missing, changed, limited = _compare_channels(kind, slot.channels, read.channels, poses)
            if missing or changed:
                channels = (missing + changed)[:4]
                out.append(with_take(_finding("reimport_take_channel", "warn", owner,
                                              "%s has missing or changed channels on %s (%s): %s" %
                                              (take, owner, kind, ", ".join(channels)),
                                              "each keyed channel and its motion", "%d missing, %d changed" %
                                              (len(missing), len(changed))), take, channels))
            if limited or not slot.channels:
                out.append(with_take(_finding("reimport_take_evidence", "warn", owner,
                                              "Motion evidence is incomplete for %s on %s (%s)" % (take, owner, kind),
                                              "motion samples for each channel", "binding evidence only for %s" %
                                              (", ".join(limited[:4]) or slot.identifier)), take, limited))
    return out
