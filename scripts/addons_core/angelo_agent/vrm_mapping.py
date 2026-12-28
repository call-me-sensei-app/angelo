# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Auto-mapping for VRM humanoid bones, expressions, spring bones, colliders, and first-person annotations.

Pure Python (NO_NUMPY_OK, no Blender). Combines geometric skeleton role resolution (when supplied by
``skeleton_roles.map_roles``) with multi-ecosystem name matching (VRM/VRoid, Mixamo, Rigify, UE5, Godot,
MMD Japanese, Angelo Anime rigs) and enforces valid VRM humanoid ancestry.
"""

import re

from .vrm_spec import (
    ARKIT_52_SHAPES,
    ARKIT_TO_VRM_RECIPES,
    HUMANOID_BONE_NAMES,
    HUMANOID_PARENT,
    ROLE_TO_VRM1_BONE,
    VRM1_EXPRESSION_PRESETS,
    required_ancestors,
)

# --- Bone name normalization & pattern tables ------------------------------------------------------------------------

_STRIP_PREFIX = re.compile(
    r"^(?:mixamorig\d*[:_]?|j_bip_|bip0*\d+[_ ]?|def[-_.]|org[-_.]|mch[-_.]|valvebiped\.bip01_|cc_base_|rig_)",
    re.IGNORECASE,
)


def _norm_token(name):
    s = (name or "").strip()
    if ":" in s:
        s = s.rsplit(":", 1)[-1]
    s = _STRIP_PREFIX.sub("", s)
    return re.sub(r"[\s._-]+", "", s).lower()


def _detect_side(name):
    """Detect bone laterality ('left', 'right', or None) from prefix/suffix/Japanese kanji."""
    raw = (name or "").strip()
    low = raw.lower()
    if raw.startswith("左") or "左" in raw:
        return "left"
    if raw.startswith("右") or "右" in raw:
        return "right"
    if re.search(r"(?:^|[._:\s-])(?:l|left)(?:$|[._:\s-]\d*$)", low) or low.startswith(("j_bip_l_", "left_", "l_")):
        return "left"
    if re.search(r"(?:^|[._:\s-])(?:r|right)(?:$|[._:\s-]\d*$)", low) or low.startswith(("j_bip_r_", "right_", "r_")):
        return "right"
    if re.search(r"(?:left)", low) and "right" not in low:
        return "left"
    if re.search(r"(?:right)", low) and "left" not in low:
        return "right"
    return None


# Exact normalized name aliases (after prefix stripping) -> VRM 1.0 humanoid bone.
_CENTER_ALIASES = {
    "hips": "hips", "pelvis": "hips", "chips": "hips", "hip": "hips", "waist": "hips",
    "roothips": "hips", "下半身": "hips", "腰": "hips", "センター": "hips",
    "spine": "spine", "cspine": "spine", "spine01": "spine", "spine1": "spine", "abdomen": "spine",
    "上半身": "spine",
    "chest": "chest", "cchest": "chest", "spine02": "chest", "spine2": "chest", "torso": "chest",
    "上半身2": "chest",
    "upperchest": "upperChest", "cupperchest": "upperChest", "spine03": "upperChest", "spine3": "upperChest",
    "spine04": "upperChest", "spine05": "upperChest", "upperchest01": "upperChest", "上半身3": "upperChest",
    "neck": "neck", "cneck": "neck", "neck01": "neck", "neck1": "neck", "首": "neck",
    "head": "head", "chead": "head", "head01": "head", "頭": "head",
    "jaw": "jaw", "cjaw": "jaw", "chin": "jaw", "あご": "jaw",
}

_SIDED_ALIASES = {
    # Eyes
    "eye": "Eye", "eyeball": "Eye", "目": "Eye",
    # Arms
    "shoulder": "Shoulder", "clavicle": "Shoulder", "collar": "Shoulder", "肩": "Shoulder",
    "upperarm": "UpperArm", "arm": "UpperArm", "uparm": "UpperArm", "humerus": "UpperArm", "腕": "UpperArm",
    "lowerarm": "LowerArm", "forearm": "LowerArm", "elbow": "LowerArm", "ひじ": "LowerArm", "肘": "LowerArm",
    "hand": "Hand", "wrist": "Hand", "手首": "Hand",
    # Legs
    "upperleg": "UpperLeg", "upleg": "UpperLeg", "thigh": "UpperLeg", "hipleg": "UpperLeg", "足": "UpperLeg",
    "lowerleg": "LowerLeg", "leg": "LowerLeg", "shin": "LowerLeg", "calf": "LowerLeg", "knee": "LowerLeg", "ひざ": "LowerLeg",
    "foot": "Foot", "ankle": "Foot", "足首": "Foot",
    "toes": "Toes", "toe": "Toes", "toebase": "Toes", "ball": "Toes", "toetip": "Toes", "つま先": "Toes",
    # Thumb & fingers (VRM 1.0: Thumb Metacarpal/Proximal/Distal; others Proximal/Intermediate/Distal)
    "thumbmetacarpal": "ThumbMetacarpal", "thumb1": "ThumbMetacarpal", "thumb01": "ThumbMetacarpal",
    "handthumb1": "ThumbMetacarpal", "fthumb01": "ThumbMetacarpal", "親指０": "ThumbMetacarpal", "親指0": "ThumbMetacarpal",
    "thumbproximal": "ThumbProximal", "thumb2": "ThumbProximal", "thumb02": "ThumbProximal",
    "handthumb2": "ThumbProximal", "fthumb02": "ThumbProximal", "親指１": "ThumbProximal", "親指1": "ThumbProximal",
    "thumbintermediate": "ThumbProximal",
    "thumbdistal": "ThumbDistal", "thumb3": "ThumbDistal", "thumb03": "ThumbDistal",
    "handthumb3": "ThumbDistal", "fthumb03": "ThumbDistal", "親指２": "ThumbDistal", "親指2": "ThumbDistal",
}

for _stem, _vrm_f, _jp, _extras in (
    ("index", "Index", "人指", ("indexfinger",)),
    ("middle", "Middle", "中指", ("middlefinger",)),
    ("ring", "Ring", "薬指", ("ringfinger",)),
    ("little", "Little", "小指", ("pinky", "littlefinger")),
):
    for _idx, (_seg, _jp_n) in enumerate((("Proximal", "１"), ("Intermediate", "２"), ("Distal", "３")), 1):
        _val = f"{_vrm_f}{_seg}"
        for _k in (f"{_stem}{_seg.lower()}", f"{_stem}{_idx}", f"{_stem}0{_idx}",
                   f"hand{_stem}{_idx}", f"f{_stem}0{_idx}", f"{_jp}{_jp_n}"):
            _SIDED_ALIASES[_k] = _val
        for _ex in _extras:
            for _k in (f"{_ex}{_idx}", f"{_ex}0{_idx}", f"hand{_ex}{_idx}", f"f{_ex}0{_idx}"):
                _SIDED_ALIASES[_k] = _val

# Build exact direct lookup for canonical VRM 1.0 names and VRoid J_Bip_ names.
_DIRECT_VRM1 = {b.lower(): b for b in HUMANOID_BONE_NAMES}


def _match_bone_by_name(name):
    """Map one Blender bone name to a VRM 1.0 humanoid bone key, or None."""
    raw = (name or "").strip()
    if not raw:
        return None
    low_clean = re.sub(r"[\s._-]+", "", raw).lower()
    if low_clean in _DIRECT_VRM1:
        return _DIRECT_VRM1[low_clean]
    if raw in _CENTER_ALIASES:
        return _CENTER_ALIASES[raw]

    norm = _norm_token(raw)
    if norm in _DIRECT_VRM1:
        return _DIRECT_VRM1[norm]

    side = _detect_side(raw)
    if side is not None:
        # Remove side token from raw before normalizing.
        stem = re.sub(r"^(?:j_bip_)?(?:l|r|left|right)[._:\s-]+", "", raw, flags=re.IGNORECASE)
        stem = re.sub(r"[._:\s-]+(?:l|r|left|right)(?:[._:\s-]\d*)?$", "", stem, flags=re.IGNORECASE)
        stem = stem.replace("左", "").replace("右", "")
        key = _norm_token(stem)
        # Also handle "LeftUpperArm" style camelCase where side has no separator.
        if key.startswith(side):
            key = key[len(side):]
        # Handle "l_upper_arm" or "lupperarm"
        if key in _SIDED_ALIASES:
            return side + _SIDED_ALIASES[key]
        if stem in _SIDED_ALIASES:
            return side + _SIDED_ALIASES[stem]

    # Center bones (no side).
    stem_c = re.sub(r"^(?:j_bip_)?c[._:\s-]+", "", raw, flags=re.IGNORECASE)
    key_c = _norm_token(stem_c)
    if key_c in _CENTER_ALIASES:
        return _CENTER_ALIASES[key_c]
    if norm in _CENTER_ALIASES:
        return _CENTER_ALIASES[norm]
    return None


def _is_descendant(bone_name, ancestor_name, parent_map):
    cur = parent_map.get(bone_name)
    seen = set()
    while cur and cur not in seen:
        if cur == ancestor_name:
            return True
        seen.add(cur)
        cur = parent_map.get(cur)
    return False


def _enforce_ancestry(mapping, parent_map):
    """Drop any mapped bone that violates VRM humanoid parent-child ancestry."""
    clean = dict(mapping)
    changed = True
    while changed:
        changed = False
        for vrm_bone in list(clean):
            bname = clean[vrm_bone]
            ancestors = required_ancestors(vrm_bone)
            for anc_role in ancestors:
                if anc_role in clean:
                    if not _is_descendant(bname, clean[anc_role], parent_map):
                        del clean[vrm_bone]
                        changed = True
                    break
    return clean


def auto_map_humanoid_bones(bone_names, parent_map, geometric_roles=None, existing=None):
    """Build a valid VRM 1.0 ``{vrm1_bone: blender_bone_name}`` map.

    Priority:
      1. Valid user-configured ``existing`` mappings (kept if the bone exists in the armature).
      2. Geometric role resolution from Angelo's ``skeleton_roles.map_roles`` (``{Role: bone_name}``).
      3. Multi-ecosystem name matching (VRM/VRoid, Mixamo, Rigify, UE5, Godot, MMD, Angelo).
    """
    valid_bones = set(bone_names)
    result = {}
    used = set()

    # 1. Preserve explicit overrides.
    for vrm_bone, bname in (existing or {}).items():
        if vrm_bone in HUMANOID_PARENT and bname in valid_bones and bname not in used:
            result[vrm_bone] = bname
            used.add(bname)

    # 2. Check VRM 0.0 thumb shift when bones are named specifically leftThumbProximal + leftThumbIntermediate
    # without leftThumbMetacarpal (e.g. imported VRM 0.0 rig).
    norm_all = {_norm_token(b) for b in bone_names}
    vrm0_thumb_style = (
        ("leftthumbintermediate" in norm_all or "rightthumbintermediate" in norm_all)
        and "leftthumbmetacarpal" not in norm_all and "rightthumbmetacarpal" not in norm_all
    )

    # 3. Geometric roles from skeleton_roles (names-independent, works on arbitrary rigs).
    if geometric_roles:
        for role, bname in geometric_roles.items():
            vrm_bone = ROLE_TO_VRM1_BONE.get(role)
            if not (vrm_bone and vrm_bone not in result and bname in valid_bones and bname not in used):
                continue
            if _match_spring_preset(bname) is not None:
                continue
            named = _match_bone_by_name(bname)
            if named and named != vrm_bone:
                continue
            result[vrm_bone] = bname
            used.add(bname)

    # 4. Name matching for any remaining bones (especially fingers, eyes, jaw, upperChest).
    # For MMD skeletons where '腰' or 'センター' parents both '上半身' and '下半身', prefer the true common ancestor.
    if "hips" not in result:
        hips_cands = [b for b in bone_names if b not in used and _match_bone_by_name(b) == "hips"]
        if len(hips_cands) > 1:
            spine_cands = [b for b in bone_names if _match_bone_by_name(b) == "spine"]
            leg_cands = [b for b in bone_names if _match_bone_by_name(b) in ("leftUpperLeg", "rightUpperLeg")]
            for cand in hips_cands:
                if any(_is_descendant(s, cand, parent_map) for s in spine_cands) and (
                    not leg_cands or any(_is_descendant(lg, cand, parent_map) for lg in leg_cands)
                ):
                    result["hips"] = cand
                    used.add(cand)
                    break
    for bname in bone_names:
        if bname in used:
            continue
        vrm_bone = _match_bone_by_name(bname)
        if vrm0_thumb_style and vrm_bone in ("leftThumbProximal", "rightThumbProximal"):
            low = _norm_token(bname)
            if "proximal" in low:
                vrm_bone = vrm_bone.replace("Proximal", "Metacarpal")
        if vrm_bone and vrm_bone not in result:
            result[vrm_bone] = bname
            used.add(bname)

    # 5. Enforce valid VRM hierarchy ancestry (drop mismatched stray matches).
    return _enforce_ancestry(result, parent_map)


# --- Expression / BlendShape auto-mapping ----------------------------------------------------------------------------

_EXPR_EXACT_ALIASES = {
    "aa": ("aa", "a", "fcl_mth_a", "mth_a", "vrc.v_aa", "vowel_a", "mouth_a", "あ"),
    "ih": ("ih", "i", "fcl_mth_i", "mth_i", "vrc.v_ih", "vowel_i", "mouth_i", "い"),
    "ou": ("ou", "u", "fcl_mth_u", "mth_u", "vrc.v_ou", "vowel_u", "mouth_u", "う"),
    "ee": ("ee", "e", "fcl_mth_e", "mth_e", "vrc.v_e", "vowel_e", "mouth_e", "え"),
    "oh": ("oh", "o", "fcl_mth_o", "mth_o", "vrc.v_oh", "vowel_o", "mouth_o", "お"),
    "blink": ("blink", "fcl_eye_close", "eye_close", "eyeblink", "まばたき"),
    "blinkLeft": ("blinkleft", "blink_l", "fcl_eye_close_l", "eye_close_l", "eyeblinkleft", "eyeblink_l", "wink_l", "ウィンク"),
    "blinkRight": ("blinkright", "blink_r", "fcl_eye_close_r", "eye_close_r", "eyeblinkright", "eyeblink_r", "wink_r", "ウィンク右"),
    "happy": ("happy", "joy", "fcl_all_joy", "smile", "笑い", "にこり"),
    "angry": ("angry", "fcl_all_angry", "anger", "怒り", "怒る"),
    "sad": ("sad", "sorrow", "fcl_all_sorrow", "困る", "悲しい"),
    "relaxed": ("relaxed", "fun", "fcl_all_fun", "calm", "楽", "楽しい"),
    "surprised": ("surprised", "fcl_all_surprised", "surprise", "びっくり", "驚き"),
    "lookUp": ("lookup", "look_up", "eye_up"),
    "lookDown": ("lookdown", "look_down", "eye_down"),
    "lookLeft": ("lookleft", "look_left", "eye_left"),
    "lookRight": ("lookright", "look_right", "eye_right"),
    "neutral": ("neutral", "fcl_all_neutral"),
}


def auto_map_expressions(mesh_shape_keys, include_arkit_custom=False):
    """Auto-map mesh shape keys ``{mesh_name: [key_names...]}`` to VRM 1.0 preset and custom expressions.

    Returns ``(presets, custom)`` where each entry is:
    ``{"binds": [{"mesh": mesh_name, "shape_key": key_name, "weight": float}, ...], "is_binary": bool}``.
    """
    # Build lowercase lookup per mesh.
    index = {}
    for mesh_name, keys in mesh_shape_keys.items():
        for key in keys:
            low = key.strip().lower()
            index.setdefault(low, []).append((mesh_name, key))

    presets = {}
    used_keys = set()

    for preset in VRM1_EXPRESSION_PRESETS:
        binds = []
        # 1. Exact VRM / VRoid / MMD alias match across meshes.
        for alias in _EXPR_EXACT_ALIASES.get(preset, ()):
            matches = index.get(alias.lower())
            if matches:
                for mesh_name, key_name in matches:
                    binds.append({"mesh": mesh_name, "shape_key": key_name, "weight": 1.0})
                    used_keys.add((mesh_name, key_name))
                break

        # 2. Fallback to ARKit 52 composite recipe (e.g. Angelo Face Rig!).
        if not binds and preset in ARKIT_TO_VRM_RECIPES:
            for arkit_key, weight in ARKIT_TO_VRM_RECIPES[preset]:
                matches = index.get(arkit_key.lower())
                if matches:
                    for mesh_name, key_name in matches:
                        binds.append({"mesh": mesh_name, "shape_key": key_name, "weight": float(weight)})

        if binds:
            presets[preset] = {
                "binds": binds,
                "is_binary": False,
                "override_blink": "none",
                "override_look_at": "none",
                "override_mouth": "none",
            }

    custom = {}
    if include_arkit_custom:
        for arkit_key in ARKIT_52_SHAPES:
            matches = index.get(arkit_key.lower())
            if matches:
                custom[arkit_key] = {
                    "binds": [{"mesh": m, "shape_key": k, "weight": 1.0} for m, k in matches],
                    "is_binary": False,
                    "override_blink": "none",
                    "override_look_at": "none",
                    "override_mouth": "none",
                }
    return presets, custom


# --- Spring bone & collider auto-detection ---------------------------------------------------------------------------

_SPRING_KEYWORDS = (
    ("hair", 1.2, 0.4, 0.15, 0.02), ("bang", 1.5, 0.45, 0.1, 0.015), ("ponytail", 1.0, 0.35, 0.25, 0.025),
    ("twintail", 1.0, 0.35, 0.25, 0.025), ("ahoge", 1.8, 0.4, 0.05, 0.012), ("skirt", 1.1, 0.45, 0.2, 0.03),
    ("ribbon", 0.9, 0.35, 0.15, 0.015), ("tie", 1.2, 0.4, 0.2, 0.015), ("scarf", 0.9, 0.4, 0.2, 0.02),
    ("cape", 0.8, 0.45, 0.25, 0.03), ("tail", 1.0, 0.4, 0.15, 0.025), ("ear", 1.4, 0.4, 0.05, 0.02),
    ("bust", 1.8, 0.5, 0.0, 0.035), ("breast", 1.8, 0.5, 0.0, 0.035), ("boob", 1.8, 0.5, 0.0, 0.035),
    ("glute", 2.2, 0.55, 0.0, 0.045), ("butt", 2.2, 0.55, 0.0, 0.045), ("jiggle", 1.8, 0.5, 0.0, 0.035),
    ("spring", 1.0, 0.4, 0.1, 0.02), ("sec_", 1.0, 0.4, 0.1, 0.02),
    ("j_sec_", 1.0, 0.4, 0.1, 0.02),
)

_SOFT_TISSUE_SPRING_KEYWORDS = frozenset({"bust", "breast", "boob", "glute", "butt", "jiggle"})


_SPRING_EXCLUDED_TOKENS = frozenset({"twist", "helper", "corrective", "mch", "org", "ctrl", "ik", "pole", "target", "roll"})


def _spring_tokens(name):
    spaced = re.sub(r"([a-z])([A-Z])", r"\1_\2", str(name or ""))
    spaced = re.sub(r"([a-zA-Z])(\d)", r"\1_\2", spaced)
    spaced = re.sub(r"(\d)([a-zA-Z])", r"\1_\2", spaced)
    return [tok for tok in re.split(r"[^a-z0-9]+", spaced.lower()) if tok]


def _match_spring_preset(bname):
    tokens = _spring_tokens(bname)
    tset = set(tokens)
    if tset & _SPRING_EXCLUDED_TOKENS:
        return None
    # Match specific anatomy/hair/skirt keywords BEFORE generic VRoid 'J_Sec_' prefix
    # so J_Sec_L_Bust1 matches 'bust' (zero gravity, no Torso collider) instead of generic 'sec'.
    for item in _SPRING_KEYWORDS:
        kw = item[0].rstrip("_")
        if kw in tset or any(t.startswith(kw) and (len(t) == len(kw) or t[len(kw):].isdigit() or t[len(kw):] == "s") for t in tokens):
            return item
    low = (bname or "").lower()
    if low.startswith(("j_sec_", "sec_")) or "sec" in tset:
        return ("sec", 1.0, 0.4, 0.1, 0.02)
    return None


def _capsule_tail_from_bone(bname, default_tail, bone_heads, bone_tails, source_reversed=False):
    if bone_heads and bone_tails and bname in bone_heads and bname in bone_tails:
        h, t = bone_heads[bname], bone_tails[bname]
        dx, dy, dz = float(t[0] - h[0]), float(t[1] - h[1]), float(t[2] - h[2])
        if (dx * dx + dy * dy + dz * dz) > 1e-6:
            gx, gy, gz = dx, dz, -dy
            return [round(-gx, 4), round(gy, 4), round(-gz, 4)] if source_reversed else [round(gx, 4), round(gy, 4), round(gz, 4)]
    return list(default_tail)


def auto_detect_spring_bones(bone_names, parent_map, humanoid_map, *, bone_heads=None, bone_tails=None, source_reversed=False):
    """Detect non-humanoid secondary bone chains (including branched chains & holders) and body colliders."""
    humanoid_bones = set(humanoid_map.values())
    children = {b: [] for b in bone_names}
    for b, p in parent_map.items():
        if p in children:
            children[p].append(b)
    colliders, available_groups = [], set()
    for grp, role, shape, offset, default_tail, radius in (
        ("Head", "head", "sphere", (0.0, 0.05, 0.0), (0.0, 0.0, 0.0), 0.10),
        ("Torso", "chest", "sphere", (0.0, 0.0, 0.0), (0.0, 0.0, 0.0), 0.13),
        ("Torso", "spine", "sphere", (0.0, 0.0, 0.0), (0.0, 0.0, 0.0), 0.12),
        ("Arms", "leftUpperArm", "capsule", (0.0, 0.0, 0.0), (0.22, 0.0, 0.0), 0.045),
        ("Arms", "rightUpperArm", "capsule", (0.0, 0.0, 0.0), (-0.22, 0.0, 0.0), 0.045),
        ("Legs", "leftUpperLeg", "capsule", (0.0, 0.0, 0.0), (0.0, -0.35, 0.0), 0.07),
        ("Legs", "rightUpperLeg", "capsule", (0.0, 0.0, 0.0), (0.0, -0.35, 0.0), 0.07),
    ):
        bname = humanoid_map.get(role)
        if bname:
            tail = _capsule_tail_from_bone(bname, default_tail, bone_heads, bone_tails, source_reversed) if shape == "capsule" else list(default_tail)
            colliders.append({"group": grp, "bone": bname, "shape": shape, "offset": list(offset), "tail": tail, "radius": float(radius)})
            available_groups.add(grp)

    def _nearest_humanoid_ancestor(b):
        cur, seen = parent_map.get(b), set()
        while cur and cur not in seen:
            if cur in humanoid_bones:
                return cur
            seen.add(cur)
            cur = parent_map.get(cur)
        return None

    springs, visited = [], set()
    roots_to_scan = []
    for bname in bone_names:
        if bname in humanoid_bones or parent_map.get(bname) not in humanoid_bones:
            continue
        if set(_spring_tokens(bname)) & _SPRING_EXCLUDED_TOKENS:
            continue
        kids = [c for c in children.get(bname, ()) if c not in humanoid_bones]
        toks = set(_spring_tokens(bname))
        # Unwrap non-humanoid grouping holders (e.g. VRoid J_Sec_Root / HairGroup) with multiple child branches.
        if len(kids) > 1 and (toks & {"root", "group", "holder", "container", "sec"} or _match_spring_preset(bname) is None):
            roots_to_scan.extend(kids)
        else:
            roots_to_scan.append(bname)

    for bname in roots_to_scan:
        if bname in humanoid_bones or bname in visited:
            continue
        if set(_spring_tokens(bname)) & _SPRING_EXCLUDED_TOKENS:
            continue
        preset = _match_spring_preset(bname)
        chains = _walk_chains(bname, children, humanoid_bones)
        for ci, chain in enumerate(chains):
            if preset is None and len(chain) < 2:
                continue
            visited.update(chain)
            kw_tag, stiff, drag, grav, radius = preset or ("secondary", 1.0, 0.4, 0.1, 0.02)
            anc = _nearest_humanoid_ancestor(chain[0])
            groups = []
            if kw_tag in _SOFT_TISSUE_SPRING_KEYWORDS:
                # Soft-tissue breast/glute bones start inside the torso/pelvis volume; skip Torso/Legs colliders.
                groups = []
            elif anc == humanoid_map.get("head"):
                groups = [g for g in ("Head", "Torso", "Arms") if g in available_groups]
            elif anc in (humanoid_map.get("hips"), humanoid_map.get("spine")):
                groups = [g for g in ("Legs", "Torso") if g in available_groups]
            elif "Torso" in available_groups:
                groups = ["Torso"]
            cname = chain[0] if ci == 0 else f"{chain[0]}_{ci + 1}"
            springs.append({
                "name": cname, "root_bone": chain[0], "bones": chain,
                "stiffness": stiff, "drag_force": drag, "gravity_power": grav,
                "gravity_dir": [0.0, -1.0, 0.0], "hit_radius": radius,
                "center_bone": "", "collider_groups": groups,
            })

    return springs, colliders


def _walk_chains(root, children, stop_set):
    """Collect linear spring chains from ``root``, splitting into separate chains at fork nodes."""
    chains = []

    def dfs(node, prefix, seen):
        kids = [c for c in children.get(node, ()) if c not in stop_set and c not in seen]
        if not kids:
            chains.append(prefix)
            return
        if len(kids) == 1:
            dfs(kids[0], prefix + [kids[0]], seen | {kids[0]})
        else:
            # Primary chain follows first child; secondary branches start at the fork node or child.
            dfs(kids[0], prefix + [kids[0]], seen | {kids[0]})
            for extra in kids[1:]:
                dfs(extra, [extra], seen | {extra})

    dfs(root, [root], {root})
    return chains


# --- First-person mesh annotations -----------------------------------------------------------------------------------

_HEAD_MESH_TOKENS = ("head", "face", "hair", "bang", "brow", "lash", "eye", "sclera", "iris", "tooth", "teeth", "tongue", "hat", "glasses")


def auto_first_person_annotations(mesh_names):
    """Classify meshes into VRM 1.0 first-person annotation types ('auto', 'both', 'thirdPersonOnly')."""
    out = {}
    for name in mesh_names:
        low = (name or "").lower()
        if any(tok in low for tok in ("hair", "bang", "hat", "glasses")):
            out[name] = "thirdPersonOnly"
        elif any(tok in low for tok in _HEAD_MESH_TOKENS):
            out[name] = "auto"
        else:
            out[name] = "both"
    return out
