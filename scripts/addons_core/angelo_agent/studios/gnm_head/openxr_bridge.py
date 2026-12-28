# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Deterministic bidirectional OpenXR 68 (XR_ANDROID_face_tracking) <-> Apple ARKit 52 expression bridge (NO_NUMPY_OK)."""

from ...face_rig_spec import SHAPES as ARKIT_52_EXPRESSIONS

# Canonical 68 OpenXR XR_ANDROID_face_tracking (63 face + 5 intraoral tongue) expressions matching Google GNM v4.0.
OPENXR_68_EXPRESSIONS = (
    "BrowLowererL", "BrowLowererR",
    "CheekPuffL", "CheekPuffR",
    "CheekRaiserL", "CheekRaiserR",
    "CheekSuckL", "CheekSuckR",
    "ChinRaiserB", "ChinRaiserT",
    "DimplerL", "DimplerR",
    "EyesClosedL", "EyesClosedR",
    "EyesLookDownL", "EyesLookDownR",
    "EyesLookLeftL", "EyesLookLeftR",
    "EyesLookRightL", "EyesLookRightR",
    "EyesLookUpL", "EyesLookUpR",
    "InnerBrowRaiserL", "InnerBrowRaiserR",
    "JawDrop", "JawSidewaysLeft", "JawSidewaysRight", "JawThrust",
    "LidTightenerL", "LidTightenerR",
    "LipCornerDepressorL", "LipCornerDepressorR",
    "LipCornerPullerL", "LipCornerPullerR",
    "LipFunnelerLB", "LipFunnelerLT", "LipFunnelerRB", "LipFunnelerRT",
    "LipPressorL", "LipPressorR",
    "LipPuckerL", "LipPuckerR",
    "LipStretcherL", "LipStretcherR",
    "LipSuckLB", "LipSuckLT", "LipSuckRB", "LipSuckRT",
    "LipTightenerL", "LipTightenerR",
    "LipsToward",
    "LowerLipDepressorL", "LowerLipDepressorR",
    "MouthLeft", "MouthRight",
    "NoseWrinklerL", "NoseWrinklerR",
    "OuterBrowRaiserL", "OuterBrowRaiserR",
    "UpperLidRaiserL", "UpperLidRaiserR",
    "UpperLipRaiserL", "UpperLipRaiserR",
    # 5 XR_ANDROID_face_tracking tongue expressions (total = 68, matching google/gnm-v4 gnm_openxr_head.npz)
    "TongueOut", "TongueLeft", "TongueRight", "TongueUp", "TongueDown",
)

assert len(OPENXR_68_EXPRESSIONS) == 68
assert len(ARKIT_52_EXPRESSIONS) == 52

# Legacy XR_FB_face_tracking2 tongue aliases accepted on input and normalized cleanly.
OPENXR_LEGACY_ALIASES = {
    "TongueTipInterdental": "TongueOut",
    "TongueTipAlveolar": "TongueUp",
    "TongueFrontDorsalPalate": "TongueUp",
    "TongueMidDorsalPalate": "TongueDown",
}

_OPENXR_BY_LOWER = {name.lower(): name for name in OPENXR_68_EXPRESSIONS}
_OPENXR_BY_SNAKE = {
    "".join(f"_{c.lower()}" if c.isupper() else c for c in name).lstrip("_")
    .replace("_l_b", "_lb").replace("_l_t", "_lt").replace("_r_b", "_rb").replace("_r_t", "_rt"): name
    for name in OPENXR_68_EXPRESSIONS
}


def normalize_openxr_name(raw_name):
    """Map PascalCase, snake_case (``gnm_openxr_head.npz``), or legacy FB tongue alias -> canonical OpenXR 68 name."""
    s = str(raw_name or "").strip()
    if not s:
        return None
    if s in OPENXR_LEGACY_ALIASES:
        return OPENXR_LEGACY_ALIASES[s]
    low = s.lower()
    if low in _OPENXR_BY_LOWER:
        return _OPENXR_BY_LOWER[low]
    if low in _OPENXR_BY_SNAKE:
        return _OPENXR_BY_SNAKE[low]
    compact = low.replace("_", "").replace("-", "").replace(" ", "")
    for name in OPENXR_68_EXPRESSIONS:
        if name.lower() == compact:
            return name
    for alias, canon in OPENXR_LEGACY_ALIASES.items():
        if alias.lower() == compact:
            return canon
    return None


# Exact ARKit 52 <- weighted sum of OpenXR 68 channels (for scalar weight conversion).
_ARKIT_FROM_OPENXR = {
    "eyeBlinkLeft": (("EyesClosedL", 1.0),),
    "eyeBlinkRight": (("EyesClosedR", 1.0),),
    "eyeLookDownLeft": (("EyesLookDownL", 1.0),),
    "eyeLookDownRight": (("EyesLookDownR", 1.0),),
    "eyeLookInLeft": (("EyesLookRightL", 1.0),),
    "eyeLookInRight": (("EyesLookLeftR", 1.0),),
    "eyeLookOutLeft": (("EyesLookLeftL", 1.0),),
    "eyeLookOutRight": (("EyesLookRightR", 1.0),),
    "eyeLookUpLeft": (("EyesLookUpL", 1.0),),
    "eyeLookUpRight": (("EyesLookUpR", 1.0),),
    "eyeSquintLeft": (("LidTightenerL", 1.0),),
    "eyeSquintRight": (("LidTightenerR", 1.0),),
    "eyeWideLeft": (("UpperLidRaiserL", 1.0),),
    "eyeWideRight": (("UpperLidRaiserR", 1.0),),
    "jawForward": (("JawThrust", 1.0),),
    "jawLeft": (("JawSidewaysLeft", 1.0),),
    "jawRight": (("JawSidewaysRight", 1.0),),
    "jawOpen": (("JawDrop", 1.0),),
    "mouthClose": (("LipsToward", 1.0),),
    "mouthFunnel": (("LipFunnelerLB", 0.25), ("LipFunnelerLT", 0.25), ("LipFunnelerRB", 0.25), ("LipFunnelerRT", 0.25)),
    "mouthPucker": (("LipPuckerL", 0.5), ("LipPuckerR", 0.5)),
    "mouthLeft": (("MouthLeft", 1.0),),
    "mouthRight": (("MouthRight", 1.0),),
    "mouthSmileLeft": (("LipCornerPullerL", 1.0),),
    "mouthSmileRight": (("LipCornerPullerR", 1.0),),
    "mouthFrownLeft": (("LipCornerDepressorL", 1.0),),
    "mouthFrownRight": (("LipCornerDepressorR", 1.0),),
    "mouthDimpleLeft": (("DimplerL", 1.0),),
    "mouthDimpleRight": (("DimplerR", 1.0),),
    "mouthStretchLeft": (("LipStretcherL", 1.0),),
    "mouthStretchRight": (("LipStretcherR", 1.0),),
    "mouthRollLower": (("LipSuckLB", 0.5), ("LipSuckRB", 0.5)),
    "mouthRollUpper": (("LipSuckLT", 0.5), ("LipSuckRT", 0.5)),
    "mouthShrugLower": (("ChinRaiserB", 1.0),),
    "mouthShrugUpper": (("ChinRaiserT", 1.0),),
    "mouthPressLeft": (("LipPressorL", 1.0),),
    "mouthPressRight": (("LipPressorR", 1.0),),
    "mouthLowerDownLeft": (("LowerLipDepressorL", 1.0),),
    "mouthLowerDownRight": (("LowerLipDepressorR", 1.0),),
    "mouthUpperUpLeft": (("UpperLipRaiserL", 1.0),),
    "mouthUpperUpRight": (("UpperLipRaiserR", 1.0),),
    "browDownLeft": (("BrowLowererL", 1.0),),
    "browDownRight": (("BrowLowererR", 1.0),),
    "browInnerUp": (("InnerBrowRaiserL", 0.5), ("InnerBrowRaiserR", 0.5)),
    "browOuterUpLeft": (("OuterBrowRaiserL", 1.0),),
    "browOuterUpRight": (("OuterBrowRaiserR", 1.0),),
    "cheekPuff": (("CheekPuffL", 0.5), ("CheekPuffR", 0.5)),
    "cheekSquintLeft": (("CheekRaiserL", 1.0),),
    "cheekSquintRight": (("CheekRaiserR", 1.0),),
    "noseSneerLeft": (("NoseWrinklerL", 1.0),),
    "noseSneerRight": (("NoseWrinklerR", 1.0),),
    "tongueOut": (("TongueOut", 1.0),),
}

# Exact OpenXR 68 <- primary (1.0) ARKit 52 weights (no heuristic cross-talk).
_OPENXR_FROM_ARKIT = {
    "BrowLowererL": (("browDownLeft", 1.0),),
    "BrowLowererR": (("browDownRight", 1.0),),
    "CheekPuffL": (("cheekPuff", 1.0),),
    "CheekPuffR": (("cheekPuff", 1.0),),
    "CheekRaiserL": (("cheekSquintLeft", 1.0),),
    "CheekRaiserR": (("cheekSquintRight", 1.0),),
    "CheekSuckL": (),
    "CheekSuckR": (),
    "ChinRaiserB": (("mouthShrugLower", 1.0),),
    "ChinRaiserT": (("mouthShrugUpper", 1.0),),
    "DimplerL": (("mouthDimpleLeft", 1.0),),
    "DimplerR": (("mouthDimpleRight", 1.0),),
    "EyesClosedL": (("eyeBlinkLeft", 1.0),),
    "EyesClosedR": (("eyeBlinkRight", 1.0),),
    "EyesLookDownL": (("eyeLookDownLeft", 1.0),),
    "EyesLookDownR": (("eyeLookDownRight", 1.0),),
    "EyesLookLeftL": (("eyeLookOutLeft", 1.0),),
    "EyesLookLeftR": (("eyeLookInRight", 1.0),),
    "EyesLookRightL": (("eyeLookInLeft", 1.0),),
    "EyesLookRightR": (("eyeLookOutRight", 1.0),),
    "EyesLookUpL": (("eyeLookUpLeft", 1.0),),
    "EyesLookUpR": (("eyeLookUpRight", 1.0),),
    "InnerBrowRaiserL": (("browInnerUp", 1.0),),
    "InnerBrowRaiserR": (("browInnerUp", 1.0),),
    "JawDrop": (("jawOpen", 1.0),),
    "JawSidewaysLeft": (("jawLeft", 1.0),),
    "JawSidewaysRight": (("jawRight", 1.0),),
    "JawThrust": (("jawForward", 1.0),),
    "LidTightenerL": (("eyeSquintLeft", 1.0),),
    "LidTightenerR": (("eyeSquintRight", 1.0),),
    "LipCornerDepressorL": (("mouthFrownLeft", 1.0),),
    "LipCornerDepressorR": (("mouthFrownRight", 1.0),),
    "LipCornerPullerL": (("mouthSmileLeft", 1.0),),
    "LipCornerPullerR": (("mouthSmileRight", 1.0),),
    "LipFunnelerLB": (("mouthFunnel", 1.0),),
    "LipFunnelerLT": (("mouthFunnel", 1.0),),
    "LipFunnelerRB": (("mouthFunnel", 1.0),),
    "LipFunnelerRT": (("mouthFunnel", 1.0),),
    "LipPressorL": (("mouthPressLeft", 1.0),),
    "LipPressorR": (("mouthPressRight", 1.0),),
    "LipPuckerL": (("mouthPucker", 1.0),),
    "LipPuckerR": (("mouthPucker", 1.0),),
    "LipStretcherL": (("mouthStretchLeft", 1.0),),
    "LipStretcherR": (("mouthStretchRight", 1.0),),
    "LipSuckLB": (("mouthRollLower", 1.0),),
    "LipSuckLT": (("mouthRollUpper", 1.0),),
    "LipSuckRB": (("mouthRollLower", 1.0),),
    "LipSuckRT": (("mouthRollUpper", 1.0),),
    "LipTightenerL": (),
    "LipTightenerR": (),
    "LipsToward": (("mouthClose", 1.0),),
    "LowerLipDepressorL": (("mouthLowerDownLeft", 1.0),),
    "LowerLipDepressorR": (("mouthLowerDownRight", 1.0),),
    "MouthLeft": (("mouthLeft", 1.0),),
    "MouthRight": (("mouthRight", 1.0),),
    "NoseWrinklerL": (("noseSneerLeft", 1.0),),
    "NoseWrinklerR": (("noseSneerRight", 1.0),),
    "OuterBrowRaiserL": (("browOuterUpLeft", 1.0),),
    "OuterBrowRaiserR": (("browOuterUpRight", 1.0),),
    "UpperLidRaiserL": (("eyeWideLeft", 1.0),),
    "UpperLidRaiserR": (("eyeWideRight", 1.0),),
    "UpperLipRaiserL": (("mouthUpperUpLeft", 1.0),),
    "UpperLipRaiserR": (("mouthUpperUpRight", 1.0),),
    "TongueOut": (("tongueOut", 1.0),),
    "TongueLeft": (),
    "TongueRight": (),
    "TongueUp": (),
    "TongueDown": (),
}

# Transpose of _OPENXR_FROM_ARKIT: D_ark[a] = sum_o M[o, a] * D_oxr[o] (full amplitude, no 0.25/0.5 under-displacement!).
_ARKIT_DELTA_FROM_OPENXR = {ark: [] for ark in ARKIT_52_EXPRESSIONS}
for _oxr_name, _ark_terms in _OPENXR_FROM_ARKIT.items():
    for _ark_name, _w in _ark_terms:
        if _ark_name in _ARKIT_DELTA_FROM_OPENXR and abs(float(_w)) > 1e-9:
            _ARKIT_DELTA_FROM_OPENXR[_ark_name].append((_oxr_name, float(_w)))
_ARKIT_DELTA_FROM_OPENXR = {k: tuple(v) for k, v in _ARKIT_DELTA_FROM_OPENXR.items()}


def _clamp01(v):
    fv = float(v)
    if not (fv == fv):  # NaN guard
        return 0.0
    return max(0.0, min(1.0, fv))


_MAX_POOLED_ARKIT = frozenset({
    "mouthFunnel",
    "mouthPucker",
    "mouthRollLower",
    "mouthRollUpper",
    "browInnerUp",
    "cheekPuff",
    "tongueOut",
})


def openxr68_to_arkit52(weights):
    """Deterministically convert a dict of OpenXR 68 expression weights into all 52 ARKit weights."""
    raw = weights or {}
    src = {}
    for k, v in raw.items():
        canon = normalize_openxr_name(k)
        if canon is not None:
            fv = float(v)
            src[canon] = max(src.get(canon, 0.0), fv)
    out = {}
    for ark in ARKIT_52_EXPRESSIONS:
        terms = _ARKIT_FROM_OPENXR.get(ark, ())
        if ark in _MAX_POOLED_ARKIT and terms:
            val = max(float(src.get(k, 0.0)) for k, _w in terms)
        else:
            val = sum(float(src.get(k, 0.0)) * w for k, w in terms)
        out[ark] = round(_clamp01(val), 6)
    return out


def arkit52_to_openxr68(weights):
    """Deterministically convert a dict of ARKit 52 expression weights into all 68 OpenXR weights."""
    src = weights or {}
    out = {}
    for oxr in OPENXR_68_EXPRESSIONS:
        terms = _OPENXR_FROM_ARKIT.get(oxr, ())
        val = sum(float(src.get(k, 0.0)) * w for k, w in terms)
        out[oxr] = round(_clamp01(val), 6)
    return out
