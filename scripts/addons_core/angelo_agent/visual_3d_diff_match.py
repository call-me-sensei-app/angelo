# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Version-aware object and material matching helpers for ``visual_3d_diff``."""

import re

_BLENDER_NUM_RE = re.compile(r"\.\d{3,}$")
_VERSION_PREFIX_RE = re.compile(
    r"^(?:(?:v|ver|version|rev|iter|draft)\d+(?:[._]\d+)*"
    r"|(?:old|new|before|after|prev|next|orig|original|ref|reference|baseline|target|candidate))[-_ .]+",
    re.IGNORECASE,
)
_DELIM_PREFIX_RE = re.compile(r"^([A-Za-z0-9]+)[-_ ]+(.+)$")
_NON_VERSION_PREFIXES = frozenset({
    "left", "right", "upper", "lower", "front", "back", "top", "bottom", "inner", "outer", "main", "sub",
})


def strip_blender_suffix(name):
    """Strip Blender's trailing ``.001`` / ``.002`` disambiguation suffix."""
    return _BLENDER_NUM_RE.sub("", str(name or ""))


def normalize_version_name(name, entry=None):
    """Strip Blender's ``.001`` suffix and version prefix (from ``angelo_version_label`` or version tokens)."""
    s = strip_blender_suffix(name)
    lbl = str((entry or {}).get("angelo_version_label") or "").strip()
    if lbl:
        for sep in ("_", "-", " ", "."):
            pref = lbl + sep
            if s.startswith(pref) and len(s) > len(pref):
                return s[len(pref):]
            if s.lower().startswith(pref.lower()) and len(s) > len(pref):
                return s[len(pref):]
    m = _VERSION_PREFIX_RE.match(s)
    if m and m.end() < len(s):
        return s[m.end():]
    return s


def _pair_buckets(buckets_a, buckets_b, oa, ob, reason, pairs, rem_a, rem_b):
    for key in sorted(set(buckets_a) & set(buckets_b)):
        la = [n for n in buckets_a[key] if n in rem_a]
        lb = [n for n in buckets_b[key] if n in rem_b]
        for na in la:
            if not lb:
                break
            ta = (oa[na] or {}).get("type")
            pick = next((nb for nb in lb if (ob[nb] or {}).get("type") == ta), lb[0])
            lb.remove(pick)
            rem_a.discard(na)
            rem_b.discard(pick)
            pairs.append((na, pick, reason))


def match_objects(oa, ob):
    """Match reference and target objects across versions.

    Priority:
      1. ``angelo_source_id`` custom property (exact 1-to-1 match, preferring same object type)
      2. Exact object name
      3. Stripped ``angelo_version_label`` / version prefix and stripped Blender ``.001`` suffix
      4. Shared non-anatomical delimiter prefix across >= 2 unmatched sibling objects
    """
    rem_a, rem_b, pairs = set(oa), set(ob), []

    src_a, src_b = {}, {}
    for na in sorted(rem_a):
        if (sid := str((oa[na] or {}).get("angelo_source_id") or "").strip()):
            src_a.setdefault(sid, []).append(na)
    for nb in sorted(rem_b):
        if (sid := str((ob[nb] or {}).get("angelo_source_id") or "").strip()):
            src_b.setdefault(sid, []).append(nb)
    _pair_buckets(src_a, src_b, oa, ob, "angelo_source_id", pairs, rem_a, rem_b)

    for nm in sorted(rem_a & rem_b):
        rem_a.discard(nm)
        rem_b.discard(nm)
        pairs.append((nm, nm, "exact"))

    if rem_a and rem_b:
        norm_a, norm_b = {}, {}
        for na in sorted(rem_a):
            norm_a.setdefault(normalize_version_name(na, oa[na]), []).append(na)
        for nb in sorted(rem_b):
            norm_b.setdefault(normalize_version_name(nb, ob[nb]), []).append(nb)
        _pair_buckets(norm_a, norm_b, oa, ob, "normalized_name", pairs, rem_a, rem_b)

    if len(rem_a) >= 2 and len(rem_b) >= 2:
        pa_map, pb_map = {}, {}
        for na in sorted(rem_a):
            if (m := _DELIM_PREFIX_RE.match(strip_blender_suffix(na))):
                tok, rest = m.group(1), m.group(2)
                if len(tok) >= 2 and tok.lower() not in _NON_VERSION_PREFIXES:
                    pa_map.setdefault(tok, []).append((na, rest))
        for nb in sorted(rem_b):
            if (m := _DELIM_PREFIX_RE.match(strip_blender_suffix(nb))):
                tok, rest = m.group(1), m.group(2)
                if len(tok) >= 2 and tok.lower() not in _NON_VERSION_PREFIXES:
                    pb_map.setdefault(tok, []).append((nb, rest))
        for ta, items_a in sorted(pa_map.items()):
            for tb, items_b in sorted(pb_map.items()):
                if ta == tb:
                    continue
                ba, bb = {}, {}
                for na, rest in items_a:
                    if na in rem_a:
                        ba.setdefault(rest, []).append(na)
                for nb, rest in items_b:
                    if nb in rem_b:
                        bb.setdefault(rest, []).append(nb)
                if len(set(ba) & set(bb)) >= 2:
                    _pair_buckets(ba, bb, oa, ob, "prefix_stripped", pairs, rem_a, rem_b)

    pairs.sort(key=lambda item: (item[1], item[0]))
    return pairs, sorted(rem_a), sorted(rem_b)


def match_materials(mats_a, mats_b):
    """Match material names cleanly by exact name first, then ``.001``-stripped fallback."""
    rem_a, rem_b, pairs = set(mats_a), set(mats_b), []
    for nm in sorted(rem_a & rem_b):
        rem_a.discard(nm)
        rem_b.discard(nm)
        pairs.append((nm, nm))
    if rem_a and rem_b:
        na_map, nb_map = {}, {}
        for nm in sorted(rem_a):
            na_map.setdefault(strip_blender_suffix(nm), []).append(nm)
        for nm in sorted(rem_b):
            nb_map.setdefault(strip_blender_suffix(nm), []).append(nm)
        for base in sorted(set(na_map) & set(nb_map)):
            for ma, mb in zip(na_map[base], nb_map[base]):
                rem_a.discard(ma)
                rem_b.discard(mb)
                pairs.append((ma, mb))
    pairs.sort(key=lambda p: p[1])
    return pairs, sorted(rem_a), sorted(rem_b)
