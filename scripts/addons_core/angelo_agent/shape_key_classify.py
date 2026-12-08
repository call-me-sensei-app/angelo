# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python shape key ecosystem classification, filtering, and sync-list comparison (zero bpy/numpy)."""

import re

from . import face_rig_spec
from .shape_key_presets import CATEGORIES, CATEGORY_ORDER  # noqa: F401 (re-exported)

_MAX_REGEX_LEN = 128

_VRCHAT_VISEMES = frozenset({
    "sil", "pp", "ff", "th", "dd", "kk", "ch", "ss", "nn", "rr", "aa", "e", "ih", "oh", "ou",
})
_MMD_EXACT_JP = frozenset({
    "あ", "い", "う", "え", "お", "あ2", "い2", "う2", "え2", "お2",
    "ワ", "ω", "ω□", "▲", "∧", "□", "へ", "ん",
    "にやり", "にっこり", "ぺろっ", "てへぺろ", "はぁと",
    "まばたき", "笑い", "ウィンク", "ウィンク2", "ウィンク２", "ウィンク右", "ウィンク左",
    "ウィンク２右", "ウィンク2右", "ｳｨﾝｸ", "じと目", "ジト目", "びっくり",
    "なごみ", "はちゅ目", "星目", "しいたけ", "白目", "ハイライト消",
    "真面目", "困る", "にこり", "怒り", "怒る", "上", "下", "前",
    "涙", "照れ", "青ざめ", "はぅ", "＞＜", "><", "赤面", "汗", "怒りマーク",
})
_MMD_PREFIX_JP = ("口", "瞳", "眉", "まゆ", "ウィンク", "ｳｨﾝｸ", "じと目", "ジト目", "まばたき")
_MMD_EXACT_ROMAJI = frozenset({
    "a", "i", "u", "e", "o", "blink", "blink_l", "blink_r", "blink_left", "blink_right",
    "wink", "wink_l", "wink_r", "wink_left", "wink_right", "wink2", "wink_2",
    "mabataki", "warai", "jitome", "bikkuri", "majime", "komaru", "nikori", "ikari", "tere", "namida", "aozame",
})
_BODY_PREFIX_JP = ("胸", "体型", "服", "貫通", "袖", "襟", "スカート", "靴", "腰", "脚", "尻", "身長", "衣装", "着痩せ")
_BODY_TOKENS = frozenset({
    "breast", "breasts", "bust", "chest", "waist", "hip", "hips", "thigh", "thighs", "height",
    "muscle", "muscles", "shrink", "cloth", "clothes", "clothing", "sleeve", "sleeves", "collar",
    "skirt", "shoe", "shoes", "heel", "heels", "torso", "belly", "stomach", "shoulder", "shoulders",
    "outfit", "dress", "jacket", "pant", "pants", "shirt", "boot", "boots", "sock", "socks",
    "glove", "gloves", "hood", "cape", "glute", "glutes", "butt", "boob", "boobs", "body", "rib", "ribs",
})
_BODY_PREFIXES = (
    "breast", "bust", "chest", "waist", "hip", "thigh", "height", "muscle", "shrink", "hide_",
    "fit_", "cloth", "sleeve", "collar", "skirt", "shoe", "heel", "body_", "outfit_", "arm_", "leg_",
)
_FACIAL_TOKENS = frozenset({
    "eye", "eyes", "brow", "brows", "eyebrow", "eyebrows", "mouth", "cheek", "cheeks", "nose",
    "lip", "lips", "jaw", "smile", "frown", "viseme", "visemes", "eyelash", "eyelashes", "lash",
    "lashes", "eyelid", "eyelids", "lid", "lids", "pupil", "pupils", "iris", "gaze", "squint",
    "sneer", "smirk", "grin", "pout", "tongue", "teeth", "tooth", "chin", "face", "facial",
    "blush", "tear", "tears", "happy", "sad", "angry", "surprised", "surprise", "fear", "disgust",
    "joy", "sorrow", "fun", "neutral", "kiss", "oo", "oh", "ah", "ee", "ih", "ch", "fv", "mbp", "sil",
})
_CORRECTIVE_PREFIXES = ("jcm_", "jcm.", "jcm-", "psd_", "psd.", "psd-", "corr_", "corr.", "corr-", "corrective_")
_CORRECTIVE_SUFFIXES = ("_corrective", ".corrective", "-corrective", "_fix", ".fix", "-fix", "_jcm", "_psd")
_CAMEL_RE = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
_SPLIT_RE = re.compile(r"[^a-zA-Z0-9]+")


def _tokens(name):
    return [tok for tok in _SPLIT_RE.split(_CAMEL_RE.sub("_", name).lower()) if tok]


def _is_vrchat(low):
    if low.startswith("vrc."):
        rest = low[4:]
        return (rest.startswith("v_") and bool(rest[2:])) or rest.startswith(("blink", "lowerlid", "eyelid"))
    if low.startswith("vrc_"):
        rest = low[4:]
        return (rest.startswith("v_") and rest[2:] in _VRCHAT_VISEMES) or rest.startswith(("blink", "lowerlid", "eyelid"))
    return False


def _is_corrective(low, toks):
    return (low.startswith(_CORRECTIVE_PREFIXES) or low.endswith(_CORRECTIVE_SUFFIXES)
            or "_corrective_" in low or ".corrective." in low
            or any(tok in ("jcm", "psd", "corrective") for tok in toks))


def _is_arkit(name):
    if face_rig_spec.canonical(name) is not None:
        return True
    low = name.lower()
    return any(low.startswith(p) and face_rig_spec.canonical(name[len(p):]) is not None
               for p in ("arkit_", "arkit.", "arkit-", "bs_", "blendshape."))


def _is_mmd(stripped, low):
    return (stripped in _MMD_EXACT_JP or stripped.startswith(_MMD_PREFIX_JP)
            or low in _MMD_EXACT_ROMAJI or low.startswith(("mmd_", "mmd."))
            or (low.startswith(("blink", "wink")) and not low.startswith("vrc")))


def _is_body(stripped, low, toks):
    return stripped.startswith(_BODY_PREFIX_JP) or low.startswith(_BODY_PREFIXES) or any(t in _BODY_TOKENS for t in toks)


def classify_shape_key(name):
    """Classify a single shape key name into one of ``CATEGORIES``."""
    if not isinstance(name, str):
        return "OTHER"
    stripped = name.strip()
    if not stripped or stripped.lower() == "basis":
        return "OTHER"
    low = stripped.lower()
    toks = _tokens(stripped)
    if _is_vrchat(low):
        return "VRCHAT"
    if _is_corrective(low, toks):
        return "CORRECTIVE"
    if _is_arkit(stripped):
        return "ARKIT"
    if _is_body(stripped, low, toks):
        return "BODY"
    if _is_mmd(stripped, low):
        return "MMD"
    if any(tok in _FACIAL_TOKENS for tok in toks):
        return "FACIAL"
    return "OTHER"


def categorize_keys(names):
    """Group shape key names by category, preserving input order within each category."""
    groups = {cat: [] for cat in CATEGORIES}
    for name in names:
        groups[classify_shape_key(name)].append(name)
    return groups


def category_counts(names):
    """Return ``{category: count}`` for all ``CATEGORIES``."""
    counts = {cat: 0 for cat in CATEGORIES}
    for name in names:
        counts[classify_shape_key(name)] += 1
    return counts


def filter_keys(names, query=None, categories=None, regex=False, prefix=None):
    """Filter shape key names by optional categories, prefix, and substring/regex query."""
    allowed_cats = None
    if categories is not None:
        allowed_cats = {str(c).upper() for c in categories}
        unknown = allowed_cats - set(CATEGORIES)
        if unknown:
            raise ValueError("Unknown shape key categories: %s" % ", ".join(sorted(unknown)))
    pattern, query_low = None, None
    if query:
        if regex:
            if len(query) > _MAX_REGEX_LEN:
                raise ValueError("Regex query exceeds maximum length of %d characters" % _MAX_REGEX_LEN)
            try:
                pattern = re.compile(query, re.IGNORECASE)
            except re.error as err:
                raise ValueError("Invalid regex query: %s" % err) from err
        else:
            query_low = query.lower()
    pref_low = prefix.lower() if prefix else None
    out = []
    for name in names:
        if allowed_cats is not None and classify_shape_key(name) not in allowed_cats:
            continue
        if pref_low is not None and not name.lower().startswith(pref_low):
            continue
        if pattern is not None and pattern.search(name) is None:
            continue
        if query_low is not None and query_low not in name.lower():
            continue
        out.append(name)
    return out


def compare_key_lists(source_names, target_names, *, exclude_basis=True, basis_name="Basis"):
    """Compare source and target shape key name lists (exact matches reserved first, unambiguous CI 1-to-1)."""
    def _strip(seq):
        items = list(seq)
        if not exclude_basis or not items:
            return items
        if items[0] == basis_name or items[0].lower() == "basis":
            return items[1:]
        return [n for n in items if n != basis_name]

    src, tgt = _strip(source_names), _strip(target_names)
    tgt_set, src_set = set(tgt), set(src)
    matched = [n for n in src if n in tgt_set]
    unmatched_src = [n for n in src if n not in tgt_set]
    unmatched_tgt = [n for n in tgt if n not in src_set]

    src_ci, tgt_ci = {}, {}
    for s in unmatched_src:
        src_ci.setdefault(s.lower(), []).append(s)
    for t in unmatched_tgt:
        tgt_ci.setdefault(t.lower(), []).append(t)

    case_only, matched_ci, source_only, ambiguous = [], set(), [], []
    seen_ambig = set()
    for s in unmatched_src:
        low = s.lower()
        s_group, t_group = src_ci[low], tgt_ci.get(low, [])
        if len(s_group) == 1 and len(t_group) == 1:
            case_only.append({"source": s, "target": t_group[0]})
            matched_ci.add(t_group[0])
        else:
            source_only.append(s)
            if t_group and low not in seen_ambig:
                seen_ambig.add(low)
                ambiguous.append({"sources": list(s_group), "targets": list(t_group)})
    target_only = [t for t in unmatched_tgt if t not in matched_ci]
    coverage = (len(matched) / len(src)) if src else 1.0
    out = {
        "matched": matched, "case_only_matches": case_only, "source_only": source_only,
        "target_only": target_only, "coverage_ratio": round(coverage, 6),
    }
    if ambiguous:
        out["ambiguous_case_matches"] = ambiguous
    return out
