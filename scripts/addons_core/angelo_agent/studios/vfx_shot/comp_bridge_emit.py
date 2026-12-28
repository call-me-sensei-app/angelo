# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python VFX AOV Presets, VRAM Budget Estimator, Beauty Parity Math, and Nuke .nk / Fusion .comp Bridge (NO_NUMPY_OK).

Uses exact Blender 5.3 ``RE_PASSNAME_*`` pass names, Foundry Nuke's exact OpenEXR channel mapping
(``ViewLayer_Diffuse_Direct``), strict TCL/Lua injection escaping, correct Nuke ``Copy`` input ordering
preserving rebuilt RGB + CG alpha, STMap redistortion on both CG and Shadow Catcher, and Fusion
``ChannelBooleans`` R/G -> U/V auxiliary mapping + per-pass beauty loaders.
"""

import re

# Canonical Blender 5.3 Cycles pass names matching source/blender/makesdna/DNA_scene_enums.h
# and intern/cycles/blender/addon/engine.py.
BLENDER_53_PASS_NAMES = {
    "combined": "Image",
    "diffuse_direct": "Diffuse Direct",
    "diffuse_indirect": "Diffuse Indirect",
    "diffuse_color": "Diffuse Color",
    "glossy_direct": "Glossy Direct",
    "glossy_indirect": "Glossy Indirect",
    "glossy_color": "Glossy Color",
    "transmission_direct": "Transmission Direct",
    "transmission_indirect": "Transmission Indirect",
    "transmission_color": "Transmission Color",
    "volume_direct": "Volume Direct",
    "volume_indirect": "Volume Indirect",
    "emission": "Emission",
    "environment": "Environment",
    "ambient_occlusion": "Ambient Occlusion",
    "shadow_catcher": "Shadow Catcher",
}

AOV_PRESET_PASSES = {
    "VFX_COMP_STANDARD": {
        "description": "Production CG comp: Diffuse/Glossy/Transmission/Volume/Emission + Shadow Catcher + CryptoObject/Material",
        "view_layer_flags": (
            "use_pass_combined",
            "use_pass_z",
            "use_pass_mist",
            "use_pass_normal",
            "use_pass_vector",
            "use_pass_ambient_occlusion",
            "use_pass_diffuse_direct",
            "use_pass_diffuse_indirect",
            "use_pass_diffuse_color",
            "use_pass_glossy_direct",
            "use_pass_glossy_indirect",
            "use_pass_glossy_color",
            "use_pass_transmission_direct",
            "use_pass_transmission_indirect",
            "use_pass_transmission_color",
            "use_pass_emit",
            "use_pass_environment",
            "use_pass_cryptomatte_object",
            "use_pass_cryptomatte_material",
        ),
        "cycles_flags": (
            "use_pass_shadow_catcher",
            "use_pass_volume_direct",
            "use_pass_volume_indirect",
        ),
        "crypto_levels": 6,
    },
    "VFX_RELIGHT_LIGHTGROUPS": {
        "description": "Interactive relighting in Nuke/Fusion: per-LightGroup EXRs + Cryptomatte + Shadow Catcher",
        "view_layer_flags": (
            "use_pass_combined",
            "use_pass_z",
            "use_pass_normal",
            "use_pass_position",
            "use_pass_diffuse_color",
            "use_pass_glossy_color",
            "use_pass_emit",
            "use_pass_cryptomatte_object",
            "use_pass_cryptomatte_material",
            "use_pass_cryptomatte_asset",
        ),
        "cycles_flags": (
            "use_pass_shadow_catcher",
        ),
        "crypto_levels": 6,
    },
    "VFX_CRYPTOMATTE_FULL": {
        "description": "High-precision matting: Object + Material + Asset Cryptomatte (depth 8) + Z/Position/Normal/Vector",
        "view_layer_flags": (
            "use_pass_combined",
            "use_pass_z",
            "use_pass_normal",
            "use_pass_position",
            "use_pass_vector",
            "use_pass_cryptomatte_object",
            "use_pass_cryptomatte_material",
            "use_pass_cryptomatte_asset",
        ),
        "cycles_flags": (
            "use_pass_shadow_catcher",
        ),
        "crypto_levels": 8,
    },
    "VFX_DATA_UTILITY": {
        "description": "Utility / relight / deep-mask data passes: Z, Position, Normal, UV, Vector, AO, Cryptomatte",
        "view_layer_flags": (
            "use_pass_combined",
            "use_pass_z",
            "use_pass_normal",
            "use_pass_position",
            "use_pass_uv",
            "use_pass_vector",
            "use_pass_ambient_occlusion",
            "use_pass_cryptomatte_object",
        ),
        "cycles_flags": (),
        "crypto_levels": 6,
    },
}

# Exact channel counts per pass (Cryptomatte depth D stores D id+coverage pairs = 2*D channels; depth 6 = 12).
PASS_CHANNEL_COUNTS = {
    "use_pass_combined": 4,
    "use_pass_z": 1,
    "use_pass_mist": 1,
    "use_pass_normal": 3,
    "use_pass_position": 3,
    "use_pass_uv": 3,
    "use_pass_vector": 4,
    "use_pass_ambient_occlusion": 3,
    "use_pass_diffuse_direct": 3,
    "use_pass_diffuse_indirect": 3,
    "use_pass_diffuse_color": 3,
    "use_pass_glossy_direct": 3,
    "use_pass_glossy_indirect": 3,
    "use_pass_glossy_color": 3,
    "use_pass_transmission_direct": 3,
    "use_pass_transmission_indirect": 3,
    "use_pass_transmission_color": 3,
    "use_pass_emit": 3,
    "use_pass_environment": 3,
    "use_pass_shadow_catcher": 3,
    "use_pass_volume_direct": 3,
    "use_pass_volume_indirect": 3,
    "use_pass_cryptomatte_object": 12,
    "use_pass_cryptomatte_material": 12,
    "use_pass_cryptomatte_asset": 12,
}

_CRYPTO_FLAGS = frozenset({
    "use_pass_cryptomatte_object",
    "use_pass_cryptomatte_material",
    "use_pass_cryptomatte_asset",
})


def estimate_aov_memory_mb(width, height, enabled_flags, *, light_groups=(), half_float=True, crypto_levels=6):
    """Estimate per-frame Cycles render-buffer RAM/VRAM (float32) and uncompressed EXR size (MB).

    Accepts either an iterable of flag names or a preset dict from ``AOV_PRESET_PASSES``.
    """
    if isinstance(enabled_flags, dict):
        flags = tuple(enabled_flags.get("view_layer_flags") or ()) + tuple(enabled_flags.get("cycles_flags") or ())
        crypto_levels = int(enabled_flags.get("crypto_levels", crypto_levels))
    else:
        flags = tuple(enabled_flags)
    pixels = max(1, int(width)) * max(1, int(height))
    c_ch = max(2, int(crypto_levels)) * 2
    ch_count = sum(c_ch if f in _CRYPTO_FLAGS else PASS_CHANNEL_COUNTS.get(f, 3) for f in flags)
    ch_count += 3 * len(light_groups)
    cycles_ram_mb = (pixels * ch_count * 4) / (1024.0 * 1024.0)
    data_flags = {"use_pass_z", "use_pass_position", "use_pass_normal", "use_pass_vector"} | _CRYPTO_FLAGS
    data_ch = sum(c_ch if f in _CRYPTO_FLAGS else PASS_CHANNEL_COUNTS.get(f, 3) for f in flags if f in data_flags)
    color_ch = max(0, ch_count - data_ch)
    exr_bytes = pixels * (data_ch * 4 + color_ch * (2 if half_float else 4))
    exr_mb = exr_bytes / (1024.0 * 1024.0)
    return {
        "total_channels": int(ch_count),
        "cycles_buffer_mb": round(cycles_ram_mb, 2),
        "uncompressed_exr_mb": round(exr_mb, 2),
        "estimated_dwaa_exr_mb": round(exr_mb * 0.28, 2),
    }


_PASS_KEY_ALIASES = {
    "combined": ("Combined", "Image", "combined", "beauty"),
    "diff_dir": ("Diffuse Direct", "DiffDir", "diffuse_direct"),
    "diff_ind": ("Diffuse Indirect", "DiffInd", "diffuse_indirect"),
    "diff_col": ("Diffuse Color", "DiffCol", "diffuse_color"),
    "gloss_dir": ("Glossy Direct", "GlossDir", "glossy_direct"),
    "gloss_ind": ("Glossy Indirect", "GlossInd", "glossy_indirect"),
    "gloss_col": ("Glossy Color", "GlossCol", "glossy_color"),
    "trans_dir": ("Transmission Direct", "TransDir", "transmission_direct"),
    "trans_ind": ("Transmission Indirect", "TransInd", "transmission_indirect"),
    "trans_col": ("Transmission Color", "TransCol", "transmission_color"),
    "vol_dir": ("Volume Direct", "VolumeDir", "volume_direct"),
    "vol_ind": ("Volume Indirect", "VolumeInd", "volume_indirect"),
    "emit": ("Emission", "Emit", "emission"),
    "env": ("Environment", "Env", "environment"),
}


def verify_aov_beauty_parity(passes_rgb):
    """Verify mathematically that Cycles AOV decomposition reconstructs ``Combined`` beauty pass.

    Supports Blender 5.3 pass names (``Diffuse Direct``, ``Emission``, ...), legacy names, and
    snake_case keys, accepting either scalar 3-tuples or NumPy ``(H, W, 3)`` arrays (NO_NUMPY_OK).
    """
    if not isinstance(passes_rgb, dict):
        raise ValueError("passes_rgb must be a dict")

    def _lookup(slot):
        for k in _PASS_KEY_ALIASES[slot]:
            if k in passes_rgb and passes_rgb[k] is not None:
                return passes_rgb[k]
        return None

    combined = _lookup("combined")
    if combined is None:
        raise ValueError("passes_rgb must include a 'Combined' / 'Image' beauty pass")

    # Fast NumPy path when caller passes ndarray buffers (duck-typed without importing numpy).
    if hasattr(combined, "shape") and hasattr(combined, "dtype") and len(combined.shape) >= 2:
        zeros = combined * 0.0

        def _arr(slot):
            v = _lookup(slot)
            return zeros if v is None else v

        diff = (_arr("diff_dir") + _arr("diff_ind")) * _arr("diff_col")
        gloss = (_arr("gloss_dir") + _arr("gloss_ind")) * _arr("gloss_col")
        trans = (_arr("trans_dir") + _arr("trans_ind")) * _arr("trans_col")
        vol = _arr("vol_dir") + _arr("vol_ind")
        rebuilt = diff + gloss + trans + vol + _arr("emit") + _arr("env")
        err = abs(rebuilt - combined)
        max_err = float(err.max())
        mean_err = float(err.mean())
        return {
            "passed": bool(max_err <= 1e-4),
            "max_abs_error": round(max_err, 7),
            "mean_abs_error": round(mean_err, 7),
        }

    # Pure-Python scalar RGB 3-tuple path (NO_NUMPY_OK).
    def _vec(slot):
        val = _lookup(slot)
        if val is None:
            return (0.0, 0.0, 0.0)
        return (float(val[0]), float(val[1]), float(val[2]))

    def _add(a, b):
        return (a[0] + b[0], a[1] + b[1], a[2] + b[2])

    def _mul(a, b):
        return (a[0] * b[0], a[1] * b[1], a[2] * b[2])

    diff = _mul(_add(_vec("diff_dir"), _vec("diff_ind")), _vec("diff_col"))
    gloss = _mul(_add(_vec("gloss_dir"), _vec("gloss_ind")), _vec("gloss_col"))
    trans = _mul(_add(_vec("trans_dir"), _vec("trans_ind")), _vec("trans_col"))
    vol = _add(_vec("vol_dir"), _vec("vol_ind"))
    rebuilt = _add(_add(_add(diff, gloss), _add(trans, vol)), _add(_vec("emit"), _vec("env")))
    comb_v = _vec("combined")
    max_err = max(abs(rebuilt[c] - comb_v[c]) for c in range(3))
    return {
        "passed": bool(max_err <= 1e-4),
        "max_abs_error": round(max_err, 7),
        "rebuilt_rgb": [round(v, 6) for v in rebuilt],
        "combined_rgb": [round(v, 6) for v in comb_v],
    }


_FORBIDDEN_SCRIPT_CHARS = ("\x00", "\n", "\r")
_FORBIDDEN_NUKE_TCL_CHARS = frozenset("[]{}$")


def _nuke_escape(text_val, *, field="value"):
    """Strictly validate & escape a string for Foundry Nuke ``.nk`` (TCL) double-quoted knobs.

    Refuses NUL, newlines, and TCL command/variable interpolation characters (``[ ] { } $``) so an
    untrusted path, view-layer name, or light-group name can NEVER execute TCL/Python code in Nuke.
    """
    s = str(text_val or "")
    for bad in _FORBIDDEN_SCRIPT_CHARS:
        if bad in s:
            raise ValueError(f"Unsafe control character in Nuke {field}: {s!r}")
    if any(ch in _FORBIDDEN_NUKE_TCL_CHARS for ch in s):
        raise ValueError(f"Unsafe TCL metacharacter ([ ] {{ }} $) refused in Nuke {field}: {s!r}")
    return s.replace("\\", "/").replace('"', '\\"')


def _lua_escape(text_val, *, field="value"):
    """Strictly validate & escape a string for DaVinci Resolve Fusion ``.comp`` Lua string literals."""
    s = str(text_val or "")
    if "\x00" in s:
        raise ValueError(f"Unsafe NUL byte in Fusion {field}")
    s = s.replace("\\", "/")
    s = s.replace('"', '\\"').replace("\r", " ").replace("\n", " ")
    return s


def _nuke_exr_layer(view_layer, pass_name):
    """Map Blender MultiLayer EXR ``ViewLayer.Pass Name`` -> Foundry Nuke sanitized layer name.

    Foundry's ``ExrChannelNameToNuke`` joins view layer and pass with underscores and replaces
    non-alphanumeric characters (including spaces) with ``_`` (e.g. ``ViewLayer_Diffuse_Direct``).
    """
    raw = f"{view_layer}_{pass_name}"
    cleaned = re.sub(r"[^A-Za-z0-9_]+", "_", raw).strip("_")
    return cleaned or "rgba"


def _fusion_first_frame_path(pattern, frame_start):
    """Convert printf frame tokens (``%04d`` / ``####``) to an explicit first-frame filename for Fusion Loaders."""
    s = str(pattern or "")
    m = re.search(r"%0(\d+)d", s)
    if m:
        pad = int(m.group(1))
        s = s[:m.start()] + f"{int(frame_start):0{pad}d}" + s[m.end():]
    elif "%d" in s:
        s = s.replace("%d", str(int(frame_start)), 1)
    elif "####" in s:
        s = s.replace("####", f"{int(frame_start):04d}", 1)
    return s


def emit_nuke_script(*, exr_path, out_path, view_layer="ViewLayer", width=1920, height=1080,
                     fps=24.0, frame_start=1, frame_end=100, light_groups=(),
                     has_aov_split=True, has_shadow_catcher=True, has_cryptomatte=True,
                     has_volume=True, has_environment=True,
                     plate_path="", plate_colorspace="", redistort_stmap_path="",
                     ocio_colorspace="Linear Rec.709"):
    """Generate a hardened, backdrop-organized Foundry Nuke (``.nk``) AOV beauty-rebuild script."""
    vl = _nuke_escape(view_layer, field="view_layer")
    exr = _nuke_escape(exr_path, field="exr_path")
    out = _nuke_escape(out_path, field="out_path")
    plate = _nuke_escape(plate_path, field="plate_path") if plate_path else ""
    plate_cs = _nuke_escape(plate_colorspace, field="plate_colorspace") if plate_colorspace else ""
    stmap = _nuke_escape(redistort_stmap_path, field="redistort_stmap_path") if redistort_stmap_path else ""
    cs = _nuke_escape(ocio_colorspace, field="ocio_colorspace")
    safe_lgs = [_nuke_escape(lg, field="light_group") for lg in (light_groups or ())]

    lines = [
        "# Angelo v4.0.0 VFX Shot Studio — Auto-Generated Nuke AOV Beauty Rebuild Script",
        "Root {",
        f" first_frame {int(frame_start)}",
        f" last_frame {int(frame_end)}",
        f" fps {float(fps):.3f}",
        f' format "{int(width)} {int(height)} 0 0 {int(width)} {int(height)} 1 Angelo_Shot"',
        " colorManagement OCIO",
        f' workingSpaceLUT "{cs}"',
        "}",
        "BackdropNode {",
        " name Backdrop_Angelo_CG_AOVs",
        ' label "Angelo Cycles AOV Beauty Rebuild"',
        " xpos -440 ypos -240 bdwidth 1140 bdheight 660",
        "}",
        "Read {",
        " inputs 0",
        f' file "{exr}"',
        f" first {int(frame_start)}",
        f" last {int(frame_end)}",
        f' colorspace "{cs}"',
        " origset true",
        " name Read_Angelo_CG",
        " xpos 0 ypos -180",
        "}",
        "Dot {",
        " name Dot_CG_Main",
        " xpos 34 ypos -80",
        "}",
        "set N_CG_MAIN [stack 0]",
    ]

    if safe_lgs:
        # Relightable Light Group additive stack + exact CG alpha restoration!
        for idx, lg in enumerate(safe_lgs):
            safe_id = re.sub(r"[^A-Za-z0-9_]+", "_", lg) or f"LG_{idx}"
            layer_name = _nuke_exr_layer(vl, f"Combined_{lg}")
            x = -340 + idx * 180
            lines += [
                "push $N_CG_MAIN",
                f'Shuffle2 {{ in1 "{layer_name}" name Shuffle_LG_{safe_id} xpos {x} ypos 0 }}',
                f"Grade {{ name Grade_LG_{safe_id} xpos {x} ypos 60 }}",
                f"set N_LG_{idx} [stack 0]",
            ]
        lines += ["push $N_LG_0"]
        for idx in range(1, len(safe_lgs)):
            lines += [
                f"push $N_LG_{idx}",
                f"Merge2 {{ inputs 2 operation plus name Merge_LG_Plus_{idx} xpos {-160 + idx * 140} ypos 150 }}",
            ]
        # Nuke Copy: input 0 (top of stack = B) keeps RGB, input 1 (A) supplies rgba.alpha.
        lines += [
            "set N_LG_RGB [stack 0]",
            "push $N_CG_MAIN",
            "push $N_LG_RGB",
            "Copy { inputs 2 from0 rgba.alpha to0 rgba.alpha name Copy_LG_Alpha xpos 120 ypos 240 }",
            "set N_BEAUTY_REBUILT [stack 0]",
        ]
    elif has_aov_split:
        # Exact Blender 5.3 Cycles PBR AOV decomposition:
        # (Diffuse Direct + Indirect)*Color + (Glossy Direct + Indirect)*Color + (Transmission Direct + Indirect)*Color
        # + Volume Direct + Volume Indirect + Emission + Environment, plus CG alpha on B!
        branches = [
            ("Diff", _nuke_exr_layer(vl, "Diffuse Direct"), _nuke_exr_layer(vl, "Diffuse Indirect"), _nuke_exr_layer(vl, "Diffuse Color"), -380),
            ("Gloss", _nuke_exr_layer(vl, "Glossy Direct"), _nuke_exr_layer(vl, "Glossy Indirect"), _nuke_exr_layer(vl, "Glossy Color"), -140),
            ("Trans", _nuke_exr_layer(vl, "Transmission Direct"), _nuke_exr_layer(vl, "Transmission Indirect"), _nuke_exr_layer(vl, "Transmission Color"), 100),
        ]
        for bname, p_dir, p_ind, p_col, bx in branches:
            lines += [
                "push $N_CG_MAIN",
                f'Shuffle2 {{ in1 "{p_dir}" name Shuffle_{bname}Dir xpos {bx - 40} ypos 0 }}',
                f"set N_{bname}_DIR [stack 0]",
                "push $N_CG_MAIN",
                f'Shuffle2 {{ in1 "{p_ind}" name Shuffle_{bname}Ind xpos {bx + 40} ypos 0 }}',
                f"push $N_{bname}_DIR",
                f"Merge2 {{ inputs 2 operation plus name Merge_{bname}_Sum xpos {bx} ypos 60 }}",
                f"set N_{bname}_SUM [stack 0]",
                "push $N_CG_MAIN",
                f'Shuffle2 {{ in1 "{p_col}" name Shuffle_{bname}Col xpos {bx + 80} ypos 60 }}',
                f"push $N_{bname}_SUM",
                f"Merge2 {{ inputs 2 operation multiply name Merge_{bname}_Mul xpos {bx} ypos 120 }}",
                f"Grade {{ name Grade_{bname} xpos {bx} ypos 170 }}",
                f"set N_BR_{bname} [stack 0]",
            ]
        vol_dir_l = _nuke_exr_layer(vl, "Volume Direct")
        vol_ind_l = _nuke_exr_layer(vl, "Volume Indirect")
        emit_l = _nuke_exr_layer(vl, "Emission")
        env_l = _nuke_exr_layer(vl, "Environment")
        if has_volume:
            lines += [
                "push $N_CG_MAIN",
                f'Shuffle2 {{ in1 "{vol_dir_l}" name Shuffle_VolDir xpos 300 ypos 0 }}',
                "set N_VOL_DIR [stack 0]",
                "push $N_CG_MAIN",
                f'Shuffle2 {{ in1 "{vol_ind_l}" name Shuffle_VolInd xpos 380 ypos 0 }}',
                "push $N_VOL_DIR",
                "Merge2 { inputs 2 operation plus name Merge_Vol_Sum xpos 340 ypos 120 }",
                "Grade { name Grade_Vol xpos 340 ypos 170 }",
                "set N_BR_Vol [stack 0]",
            ]
        lines += [
            "push $N_CG_MAIN",
            f'Shuffle2 {{ in1 "{emit_l}" name Shuffle_Emit xpos 460 ypos 0 }}',
            "Grade { name Grade_Emit xpos 460 ypos 170 }",
            "set N_BR_Emit [stack 0]",
        ]
        if has_environment:
            lines += [
                "push $N_CG_MAIN",
                f'Shuffle2 {{ in1 "{env_l}" name Shuffle_Env xpos 560 ypos 0 }}',
                "Grade { name Grade_Env xpos 560 ypos 170 }",
                "set N_BR_Env [stack 0]",
            ]
        lines += [
            "push $N_BR_Diff",
            "push $N_BR_Gloss",
            "Merge2 { inputs 2 operation plus name Merge_Diff_Gloss xpos -140 ypos 240 }",
            "push $N_BR_Trans",
            "Merge2 { inputs 2 operation plus name Merge_Plus_Trans xpos 100 ypos 240 }",
        ]
        if has_volume:
            lines += [
                "push $N_BR_Vol",
                "Merge2 { inputs 2 operation plus name Merge_Plus_Vol xpos 240 ypos 240 }",
            ]
        lines += [
            "push $N_BR_Emit",
            "Merge2 { inputs 2 operation plus name Merge_Plus_Emit xpos 360 ypos 240 }",
        ]
        if has_environment:
            lines += [
                "push $N_BR_Env",
                "Merge2 { inputs 2 operation plus name Merge_Beauty_RGB xpos 460 ypos 280 }",
            ]
        lines += [
            "set N_BEAUTY_RGB [stack 0]",
            # CRITICAL: Push $N_CG_MAIN first (A = input 1), then $N_BEAUTY_RGB on top of stack (B = input 0)
            # so Copy preserves the rebuilt AOV RGB and copies CG rgba.alpha onto it!
            "push $N_CG_MAIN",
            "push $N_BEAUTY_RGB",
            "Copy { inputs 2 from0 rgba.alpha to0 rgba.alpha name Copy_CG_Alpha xpos 240 ypos 340 }",
            "set N_BEAUTY_REBUILT [stack 0]",
        ]
    else:
        lines += ["push $N_CG_MAIN", "set N_BEAUTY_REBUILT [stack 0]"]

    if has_cryptomatte:
        lines += [
            "push $N_CG_MAIN",
            "Cryptomatte {",
            f' cryptoLayer "{_nuke_exr_layer(vl, "CryptoObject")}"',
            " name Cryptomatte_Object",
            " xpos 660 ypos 60",
            "}",
            "push $N_CG_MAIN",
            "Cryptomatte {",
            f' cryptoLayer "{_nuke_exr_layer(vl, "CryptoMaterial")}"',
            " name Cryptomatte_Material",
            " xpos 660 ypos 130",
            "}",
        ]

    # Optional STMap redistort on overscanned CG (and Shadow Catcher below) before merging onto distorted plate.
    if stmap:
        lines += [
            "Read {",
            " inputs 0",
            f' file "{stmap}"',
            " raw true",
            " name Read_Redistort_STMap",
            " xpos 460 ypos 400",
            "}",
            "set N_STMAP [stack 0]",
            "push $N_STMAP",
            "push $N_BEAUTY_REBUILT",
            "STMap { inputs 2 uv rgb filter Lanczos4 name STMap_Redistort_CG xpos 240 ypos 420 }",
            "set N_CG_FINAL [stack 0]",
        ]
    else:
        lines += ["push $N_BEAUTY_REBUILT", "set N_CG_FINAL [stack 0]"]

    if plate:
        plate_cs_line = f' colorspace "{plate_cs}"' if plate_cs else f' colorspace "{cs}"'
        lines += [
            "Read {",
            " inputs 0",
            f' file "{plate}"',
            f" first {int(frame_start)}",
            f" last {int(frame_end)}",
            plate_cs_line,
            " name Read_Live_Plate",
            " xpos -260 ypos 440",
            "}",
            "set N_PLATE [stack 0]",
        ]
        if has_shadow_catcher:
            sc_layer = _nuke_exr_layer(vl, "Shadow Catcher")
            lines += [
                "push $N_CG_MAIN",
                f'Shuffle2 {{ in1 "{sc_layer}" name Shuffle_ShadowCatcher xpos -40 ypos 440 }}',
            ]
            if stmap:
                lines += [
                    "set N_SC_RAW [stack 0]",
                    "push $N_STMAP",
                    "push $N_SC_RAW",
                    "STMap { inputs 2 uv rgb filter Lanczos4 name STMap_Redistort_SC xpos -40 ypos 480 }",
                ]
            # Clamp Shadow Catcher ratio <= 1.0 before multiply (zero Cycles background brightening in Nuke!).
            lines += [
                "Clamp { minimum 0 maximum 1 name Clamp_Shadow_NoBrighten xpos -40 ypos 520 }",
                "Grade { name Grade_ShadowCatcher xpos -40 ypos 560 }",
                "push $N_PLATE",
                "Merge2 { inputs 2 operation multiply name Merge_Shadow_Over_Plate xpos -160 ypos 600 }",
                "set N_PLATE_SHADOWED [stack 0]",
            ]
        else:
            lines += ["push $N_PLATE", "set N_PLATE_SHADOWED [stack 0]"]
        lines += [
            "push $N_CG_FINAL",
            "push $N_PLATE_SHADOWED",
            "Merge2 { inputs 2 operation over name Merge_CG_Over_Plate xpos 0 ypos 660 }",
        ]
    else:
        lines += ["push $N_CG_FINAL"]

    lines += [
        "Write {",
        f' file "{out}"',
        " file_type exr",
        ' datatype "16 bit half"',
        " compression DWAA",
        " name Write_Angelo_Comp",
        " xpos 0 ypos 740",
        "}",
    ]
    return "\n".join(lines) + "\n"


def emit_fusion_comp(*, exr_path, out_path, view_layer="ViewLayer", width=1920, height=1080,
                     fps=24.0, frame_start=1, frame_end=100, light_groups=(),
                     has_shadow_catcher=True, plate_path="", redistort_stmap_path=""):
    """Generate a hardened DaVinci Resolve Fusion (``.comp``) Lua flow with AOV/LG rebuild & U/V STMap mapping."""
    exr = _lua_escape(_fusion_first_frame_path(exr_path, frame_start), field="exr_path")
    out = _lua_escape(_fusion_first_frame_path(out_path, frame_start), field="out_path")
    plate = _lua_escape(_fusion_first_frame_path(plate_path, frame_start), field="plate_path") if plate_path else ""
    stmap = _lua_escape(redistort_stmap_path, field="redistort_stmap_path") if redistort_stmap_path else ""
    vl = _lua_escape(view_layer, field="view_layer")
    safe_lgs = [_lua_escape(g, field="light_group") for g in (light_groups or ())]
    lg_comment = _lua_escape(", ".join(safe_lgs) if safe_lgs else "Diffuse/Glossy/Transmission/Emission", field="comments")
    length = max(1, int(frame_end) - int(frame_start) + 1)

    tools = [
        f"""\t\tLoader_Angelo_CG = Loader {{
\t\t\tClips = {{ Clip {{ ID = "Clip1", Filename = "{exr}", FormatID = "OpenEXRFormat", StartFrame = {int(frame_start)}, Length = {length} }} }},
\t\t\tNameSet = true,
\t\t\tViewInfo = OperatorInfo {{ Pos = {{ 110, 82.5 }} }},
\t\t}},""",
    ]

    if safe_lgs:
        # Per-LightGroup Loaders summed additively (Gain = 0 in Fusion Merge) + CG alpha preserved.
        prev_node = None
        for idx, lg in enumerate(safe_lgs):
            safe_id = re.sub(r"[^A-Za-z0-9_]+", "_", lg) or f"LG_{idx}"
            y_pos = 82.5 + idx * 80.0
            part_base = _lua_escape(f"{view_layer}.Combined_{lg}", field="exr_part")
            tools.append(
                f"""\t\tLoader_LG_{safe_id} = Loader {{
\t\t\tClips = {{ Clip {{ ID = "Clip1", Filename = "{exr}", FormatID = "OpenEXRFormat", StartFrame = {int(frame_start)}, Length = {length} }} }},
\t\t\tInputs = {{
\t\t\t\t["Clip1.OpenEXRFormat.RedName"] = Input {{ Value = FuID {{ "{part_base}.R" }} }},
\t\t\t\t["Clip1.OpenEXRFormat.GreenName"] = Input {{ Value = FuID {{ "{part_base}.G" }} }},
\t\t\t\t["Clip1.OpenEXRFormat.BlueName"] = Input {{ Value = FuID {{ "{part_base}.B" }} }},
\t\t\t}},
\t\t\tNameSet = true,
\t\t\tViewInfo = OperatorInfo {{ Pos = {{ 110, {y_pos:.1f} }} }},
\t\t}},"""
            )
            if prev_node is None:
                prev_node = f"Loader_LG_{safe_id}"
            else:
                mname = f"Merge_LG_Plus_{idx}"
                tools.append(
                    f"""\t\t{mname} = Merge {{
\t\t\tInputs = {{
\t\t\t\tBackground = Input {{ SourceOp = "{prev_node}", Source = "Output" }},
\t\t\t\tForeground = Input {{ SourceOp = "Loader_LG_{safe_id}", Source = "Output" }},
\t\t\t\tGain = Input {{ Value = 0 }},
\t\t\t}},
\t\t\tNameSet = true,
\t\t\tViewInfo = OperatorInfo {{ Pos = {{ 275, {y_pos:.1f} }} }},
\t\t}},"""
                )
                prev_node = mname
        tools.append(
            f"""\t\tChannelBooleans_CG_Alpha = ChannelBoolean {{
\t\t\tInputs = {{
\t\t\t\tToRed = Input {{ Value = 5 }},
\t\t\t\tToGreen = Input {{ Value = 6 }},
\t\t\t\tToBlue = Input {{ Value = 7 }},
\t\t\t\tToAlpha = Input {{ Value = 3 }},
\t\t\t\tBackground = Input {{ SourceOp = "{prev_node}", Source = "Output" }},
\t\t\t\tForeground = Input {{ SourceOp = "Loader_Angelo_CG", Source = "Output" }},
\t\t\t}},
\t\t\tNameSet = true,
\t\t\tViewInfo = OperatorInfo {{ Pos = {{ 360, 82.5 }} }},
\t\t}},"""
        )
        beauty_src = "ChannelBooleans_CG_Alpha"
    else:
        beauty_src = "Loader_Angelo_CG"

    tools.append(
        f"""\t\tGrade_CG_Beauty = ColorCorrector {{
\t\t\tInputs = {{ Input = Input {{ SourceOp = "{beauty_src}", Source = "Output" }} }},
\t\t\tNameSet = true,
\t\t\tComments = Input {{ Value = "ViewLayer: {vl} | Passes: {lg_comment}" }},
\t\t\tViewInfo = OperatorInfo {{ Pos = {{ 440, 82.5 }} }},
\t\t}},"""
    )
    cg_tail = "Grade_CG_Beauty"

    if stmap:
        # Fusion's Texture tool reads auxiliary U/V channels -> map R -> U (ToU = 0) and G -> V (ToV = 1) via ChannelBoolean!
        tools.append(
            f"""\t\tLoader_Redistort_STMap = Loader {{
\t\t\tClips = {{ Clip {{ ID = "Clip1", Filename = "{stmap}", FormatID = "OpenEXRFormat" }} }},
\t\t\tNameSet = true,
\t\t\tViewInfo = OperatorInfo {{ Pos = {{ 440, 200 }} }},
\t\t}},"""
        )
        tools.append(
            """\t\tChannelBooleans_STMap_UV = ChannelBoolean {
\t\t\tInputs = {
\t\t\t\tEnableExtraChannels = Input { Value = 1 },
\t\t\t\tToU = Input { Value = 0 },
\t\t\t\tToV = Input { Value = 1 },
\t\t\t\tBackground = Input { SourceOp = "Loader_Redistort_STMap", Source = "Output" },
\t\t\t},
\t\t\tNameSet = true,
\t\t\tViewInfo = OperatorInfo { Pos = { 560, 200 } },
\t\t},"""
        )
        tools.append(
            """\t\tTexture_Redistort_CG = Texture {
\t\t\tInputs = {
\t\t\t\tInput = Input { SourceOp = "ChannelBooleans_STMap_UV", Source = "Output" },
\t\t\t\tTexture = Input { SourceOp = "Grade_CG_Beauty", Source = "Output" },
\t\t\t},
\t\t\tNameSet = true,
\t\t\tViewInfo = OperatorInfo { Pos = { 660, 82.5 } },
\t\t},"""
        )
        cg_tail = "Texture_Redistort_CG"

    final_node = cg_tail
    if plate:
        tools.append(
            f"""\t\tLoader_Live_Plate = Loader {{
\t\t\tClips = {{ Clip {{ ID = "Clip1", Filename = "{plate}", StartFrame = {int(frame_start)}, Length = {length} }} }},
\t\t\tNameSet = true,
\t\t\tViewInfo = OperatorInfo {{ Pos = {{ 660, 260 }} }},
\t\t}},"""
        )
        plate_tail = "Loader_Live_Plate"
        if has_shadow_catcher:
            sc_part = _lua_escape(f"{view_layer}.Shadow Catcher", field="shadow_catcher_part")
            tools.append(
                f"""\t\tLoader_ShadowCatcher = Loader {{
\t\t\tClips = {{ Clip {{ ID = "Clip1", Filename = "{exr}", FormatID = "OpenEXRFormat", StartFrame = {int(frame_start)}, Length = {length} }} }},
\t\t\tInputs = {{
\t\t\t\t["Clip1.OpenEXRFormat.RedName"] = Input {{ Value = FuID {{ "{sc_part}.R" }} }},
\t\t\t\t["Clip1.OpenEXRFormat.GreenName"] = Input {{ Value = FuID {{ "{sc_part}.G" }} }},
\t\t\t\t["Clip1.OpenEXRFormat.BlueName"] = Input {{ Value = FuID {{ "{sc_part}.B" }} }},
\t\t\t}},
\t\t\tNameSet = true,
\t\t\tViewInfo = OperatorInfo {{ Pos = {{ 660, 340 }} }},
\t\t}},"""
            )
            tools.append(
                """\t\tMerge_Shadow_Over_Plate = Merge {
\t\t\tInputs = {
\t\t\t\tBackground = Input { SourceOp = "Loader_Live_Plate", Source = "Output" },
\t\t\t\tForeground = Input { SourceOp = "Loader_ShadowCatcher", Source = "Output" },
\t\t\t\tApplyMode = Input { Value = FuID { "Multiply" } },
\t\t\t},
\t\t\tNameSet = true,
\t\t\tViewInfo = OperatorInfo { Pos = { 780, 260 } },
\t\t},"""
            )
            plate_tail = "Merge_Shadow_Over_Plate"
        tools.append(
            f"""\t\tMerge_CG_Over_Plate = Merge {{
\t\t\tInputs = {{
\t\t\t\tBackground = Input {{ SourceOp = "{plate_tail}", Source = "Output" }},
\t\t\t\tForeground = Input {{ SourceOp = "{cg_tail}", Source = "Output" }},
\t\t\t}},
\t\t\tNameSet = true,
\t\t\tViewInfo = OperatorInfo {{ Pos = {{ 900, 148.5 }} }},
\t\t}},"""
        )
        final_node = "Merge_CG_Over_Plate"

    tools.append(
        f"""\t\tSaver_Angelo_Comp = Saver {{
\t\t\tInputs = {{
\t\t\t\tClip = Input {{ Value = Clip {{ Filename = "{out}", FormatID = "OpenEXRFormat" }} }},
\t\t\t\tInput = Input {{ SourceOp = "{final_node}", Source = "Output" }},
\t\t\t}},
\t\t\tNameSet = true,
\t\t\tViewInfo = OperatorInfo {{ Pos = {{ 1060, 148.5 }} }},
\t\t}},"""
    )

    body = "\n".join(tools)
    return (
        "Composition {\n"
        f"\tCurrentTime = {int(frame_start)},\n"
        f"\tRenderRange = {{ {int(frame_start)}, {int(frame_end)} }},\n"
        f"\tGlobalRange = {{ {int(frame_start)}, {int(frame_end)} }},\n"
        "\tPrefs = {\n"
        "\t\tComp = {\n"
        f"\t\t\tFrameFormat = {{ Width = {int(width)}, Height = {int(height)}, Rate = {float(fps):.3f} }},\n"
        "\t\t},\n"
        "\t},\n"
        "\tTools = ordered() {\n"
        f"{body}\n"
        "\t},\n"
        "}\n"
    )
