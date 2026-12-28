# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: MIT
"""Clean-room MIT runtime cornea eye shader orchestration & shared HLSL optics (NO_NUMPY_OK)."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import secrets

from .optics import UV_LIMBUS_RADIUS, eye_anatomy_meters, linear_to_srgb, pupil_half_axes
from .spec import EYE_RUNTIME_TARGETS, resolve_eye_params


def _f(v: float) -> str:
    return f"{float(v):.5f}"


def _rgb(c: tuple[float, float, float]) -> str:
    return f"{_f(c[0])}, {_f(c[1])}, {_f(c[2])}"


def _rgb_srgb(c: tuple[float, float, float]) -> str:
    return _rgb(linear_to_srgb(c))


def _shader_constants(params: dict) -> dict:
    p = resolve_eye_params(params)
    anat = eye_anatomy_meters(p)
    ha, hb = pupil_half_axes(p["pupil_dilation"], p["pupil_shape"])
    sh = str(p["pupil_shape"]).upper()
    return {
        "preset": p["preset"],
        "ior": float(p["ior"]),
        "inv_ior": 1.0 / max(float(p["ior"]), 1.0),
        "r_l": anat["r_l"],
        "r_c": anat["r_c"],
        "a_cc": anat["a_cc"],
        "a_i": anat["a_i"],
        "acd": anat["acd"],
        "tau_max": anat["tau_max"],
        "bowl_curvature": float(p["bowl_curvature"]),
        "bowl_depth": max(0.0, float(p["bowl_curvature"])) * 0.25 * anat["r_l"],
        "pupil_dilation": float(p["pupil_dilation"]),
        "pupil_softness": float(p.get("pupil_softness", 0.024)),
        "pupil_shape": sh,
        "pupil_shape_id": 0 if sh == "ROUND" else (1 if sh == "SLIT_V" else 2),
        "pupil_a": ha,
        "pupil_b": hb,
        "pupil_ref": float(p["iris_pupil_ref"]),
        "caustic_strength": float(p["caustic_strength"]),
        "eyeshine_strength": float(p["eyeshine_strength"]),
        "eyeshine_roughness": float(p["eyeshine_roughness"]),
        "cornea_roughness": float(p["cornea_roughness"]),
        "sclera_redness": float(p["sclera_redness"]),
        "iris_inner": p["iris_inner"],
        "iris_outer": p["iris_outer"],
        "limbal_color": p["limbal_color"],
        "tapetum_color": p["tapetum_color"],
        "sclera_color": p["sclera_color"],
        "uv_limbus_r": UV_LIMBUS_RADIUS,
    }


def _hlsl_shared_optics_body(c: dict, tier: str) -> str:
    """Single-pass HLSL cornea refraction + exact vesica SDF + radial stroma + Cook-Torrance GGX."""
    mobile = str(tier).upper() == "MOBILE"
    bowl_line = (
        "    float tau = clamp(h / max(-ta, 1e-4), 0.0, _TauMax);\n"
        if mobile
        else (
            "    float invR2 = 1.0 / max(_LimbusRadius * _LimbusRadius, 1e-8);\n"
            "    float A = _BowlDepth * dot(ts, ts) * invR2;\n"
            "    float Bq = -ta + 2.0 * _BowlDepth * dot(s, ts) * invR2;\n"
            "    float Cp = max(0.0, h + _BowlDepth * max(0.0, 1.0 - dot(s, s) * invR2));\n"
            "    float disc = sqrt(max(0.0, Bq * Bq + 4.0 * A * Cp));\n"
            "    float tauPos = 2.0 * Cp / max(Bq + disc, 1e-5);\n"
            "    float tauNeg = (A > 1e-9) ? ((-Bq + disc) / (2.0 * A)) : ((Cp > 1e-9) ? _TauMax : 0.0);\n"
            "    float tau = clamp((Bq >= 0.0) ? tauPos : tauNeg, 0.0, _TauMax);\n"
        )
    )
    stroma_line = (
        "    float fib = 0.5 + 0.5 * sin(24.0 * (dir.x * 0.866 - dir.y * 0.5) + 18.0 * (dir.x * 0.5 + dir.y * 0.866));\n"
        "    float coll = 0.0;\n"
        if mobile
        else (
            "    float f1 = sin(19.0 * dir.x + 23.0 * dir.y + q * 3.0);\n"
            "    float f2 = sin(41.0 * (dir.x * 0.8 - dir.y * 0.6) - 37.0 * (dir.x * 0.6 + dir.y * 0.8) + q * 5.0);\n"
            "    float f3 = sin(67.0 * dir.x * dir.y + 31.0 * (dir.x * dir.x - dir.y * dir.y));\n"
            "    float fib = saturate(0.5 + 0.24 * f1 + 0.16 * f2 + 0.12 * f3);\n"
            "    float qc = 0.32 + 0.05 * sin(7.0 * dir.x - 5.0 * dir.y);\n"
            "    float coll = 1.0 - smoothstep(0.0, 0.12, abs(q - qc));\n"
        )
    )
    return (
        "struct AngeloEyeSample {\n"
        "    float2 irisUV; float2 dir; float rho; float q; float pupilMask; float scleraMask;\n"
        "    float fresnel; float3 nEff; float3 baseColor;\n"
        "};\n"
        "float AngeloPupilRadius(float2 dir, float a, float b, float shapeId) {\n"
        "    if (shapeId < 0.5 || abs(b - a) < 1e-5) return b;\n"
        "    float2 d = (shapeId > 1.5) ? float2(abs(dir.y), abs(dir.x)) : abs(dir);\n"
        "    float aa = clamp(a, max(1e-3 * b, 1e-5), b);\n"
        "    float cc = (b * b - aa * aa) / (2.0 * aa);\n"
        "    float rp = cc + aa;\n"
        "    float rad = sqrt(max(0.0, rp * rp - (cc * d.y) * (cc * d.y)));\n"
        "    return (2.0 * cc * aa + aa * aa) / max(rad + cc * d.x, 1e-5);\n"
        "}\n"
        "float AngeloVesicaSDF(float2 sNorm, float a, float b, float shapeId) {\n"
        "    float rho = length(sNorm);\n"
        "    if (shapeId < 0.5 || abs(b - a) < 1e-5) return rho - b;\n"
        "    float2 p = (shapeId > 1.5) ? float2(abs(sNorm.y), abs(sNorm.x)) : abs(sNorm);\n"
        "    float aa = clamp(a, max(1e-3 * b, 1e-5), b);\n"
        "    float cc = (b * b - aa * aa) / (2.0 * aa);\n"
        "    float rp = cc + aa;\n"
        "    float dist = length(float2(p.x + cc, p.y));\n"
        "    return (p.x * p.x + p.y * p.y + 2.0 * cc * p.x - b * b) / max(dist + rp, 1e-5);\n"
        "}\n"
        "AngeloEyeSample AngeloRefractCornea(float2 uv0, float2 gazeUV1, float3 N, float3 T, float3 B, float3 V) {\n"
        "    AngeloEyeSample o;\n"
        "    float3 Np = normalize(N + V * max(0.0, 0.02 - dot(N, V)));\n"
        "    float eta = 1.0 / clamp(_CorneaIOR, 1.0, 1.6);\n"
        "    float3 t = refract(-V, Np, eta);\n"
        "    float2 gazeXY = clamp(gazeUV1 * 2.0 - 1.0, -0.998, 0.998);\n"
        "    float g2 = min(dot(gazeXY, gazeXY), 0.998);\n"
        "    float3 F = normalize(gazeXY.x * T + gazeXY.y * B + sqrt(max(0.0, 1.0 - g2)) * N);\n"
        "    float3 Eu = normalize(T - F * dot(F, T));\n"
        "    float3 fxe = cross(F, Eu);\n"
        "    float3 Ev = normalize(((dot(B, fxe) < 0.0) ? -1.0 : 1.0) * fxe);\n"
        f"    float2 s = (uv0 - 0.5) * (_LimbusRadius / {_f(c['uv_limbus_r'])});\n"
        "    float frontMask = step(-0.05, dot(N, F)) * step(length(s), _LimbusRadius * 1.16);\n"
        "    float h = max(0.0, _CorneaCenterA + sqrt(max(0.0, _CorneaRadius * _CorneaRadius - dot(s, s))) - _IrisPlaneA);\n"
        "    float ta = dot(t, F);\n"
        "    float2 ts = float2(dot(t, Eu), dot(t, Ev));\n"
        + bowl_line +
        "    float2 sHit = s + tau * ts;\n"
        "    float hitLen = length(sHit);\n"
        "    float rho = lerp(2.0, hitLen / max(_LimbusRadius, 1e-5), frontMask);\n"
        "    float2 dir = (hitLen > 1e-6) ? (sHit / hitLen) : float2(1.0, 0.0);\n"
        "    float rP = AngeloPupilRadius(dir, _PupilA, _PupilB, _PupilShape);\n"
        "    float q = saturate((rho - rP) / max(1.0 - rP, 1e-4));\n"
        "    float rhoTex = _PupilRef + q * (1.0 - _PupilRef);\n"
        "    float sdf = lerp(1.0, AngeloVesicaSDF(sHit / max(_LimbusRadius, 1e-5), _PupilA, _PupilB, _PupilShape), frontMask);\n"
        "    float pSoft = min(max(_PupilSoftness, 0.002), max(_PupilA * 0.32, 0.002));\n"
        "    o.irisUV = 0.5 + 0.5 * dir * rhoTex;\n"
        "    o.dir = dir; o.rho = rho; o.q = q;\n"
        "    o.pupilMask = 1.0 - smoothstep(-pSoft, pSoft, sdf);\n"
        "    o.scleraMask = smoothstep(0.96, 1.06, rho);\n"
        "    float f0 = pow((_CorneaIOR - 1.0) / (_CorneaIOR + 1.0), 2.0);\n"
        "    o.fresnel = f0 + (1.0 - f0) * pow(1.0 - saturate(dot(Np, V)), 5.0);\n"
        "    float kScale = (_BowlCurvature / max(_CorneaIOR, 1.0)) / max(_LimbusRadius, 1e-5);\n"
        "    o.nEff = normalize(F - (kScale * sHit.x) * Eu - (kScale * sHit.y) * Ev);\n"
        "    o.baseColor = float3(0, 0, 0);\n"
        "    return o;\n"
        "}\n"
        "void AngeloShadeIris(inout AngeloEyeSample o, float3 texCol, float texW) {\n"
        "    float2 dir = o.dir; float q = o.q; float rho = o.rho;\n"
        + stroma_line +
        "    float3 procIris = lerp(_IrisInner.rgb, _IrisOuter.rgb, saturate(q * 0.72 + (fib - 0.5) * 0.55));\n"
        "    procIris = lerp(procIris, _IrisInner.rgb, coll * 0.38);\n"
        "    float limbal = smoothstep(0.76, 0.99, rho) * (1.0 - o.scleraMask) * (1.0 - texW);\n"
        "    procIris = lerp(procIris, _LimbalColor.rgb, limbal * 0.88);\n"
        "    float3 irisCol = lerp(procIris, texCol, texW);\n"
        "    irisCol *= lerp(1.0, 0.004, o.pupilMask * lerp(0.996, 0.92, texW));\n"
        "    float3 sclera = lerp(_ScleraColor.rgb, float3(0.75, 0.20, 0.18), _ScleraRedness * smoothstep(1.15, 2.0, rho));\n"
        "    o.baseColor = lerp(irisCol, sclera, o.scleraMask);\n"
        "}\n"
        "float3 AngeloCorneaDirectLight(AngeloEyeSample e, float3 N, float3 V, float3 L, float3 lightCol) {\n"
        "    float invPI = 0.31830989;\n"
        "    float3 Nd = normalize(lerp(e.nEff, N, e.scleraMask));\n"
        "    float diff = saturate(dot(Nd, L)) * invPI;\n"
        "    float caustic = pow(saturate(dot(e.nEff, L)), 4.0) * _CausticStrength * (1.0 - e.pupilMask) * (1.0 - e.scleraMask) * invPI;\n"
        "    float retroP = lerp(48.0, 6.0, saturate(_EyeshineRoughness));\n"
        "    float retroNorm = (retroP + 2.0) * 0.15915494;\n"
        "    float retro = pow(saturate(dot(L, V)), retroP) * retroNorm * _EyeshineStrength * e.pupilMask * (1.0 - e.fresnel) * (1.0 - e.fresnel);\n"
        "    float3 H = normalize(L + V);\n"
        "    float a = max(_CorneaRoughness * _CorneaRoughness, 1e-4);\n"
        "    float a2 = a * a;\n"
        "    float ndh = saturate(dot(N, H));\n"
        "    float ndl = saturate(dot(N, L));\n"
        "    float ndv = max(saturate(dot(N, V)), 1e-4);\n"
        "    float dDen = ndh * ndh * (a2 - 1.0) + 1.0;\n"
        "    float D = a2 / max(3.14159265 * dDen * dDen, 1e-5);\n"
        "    float kG = (a + 1.0) * (a + 1.0) * 0.125;\n"
        "    float G = (ndv / (ndv * (1.0 - kG) + kG)) * (ndl / (ndl * (1.0 - kG) + kG));\n"
        "    float coatSpec = (D * G * e.fresnel) / max(4.0 * ndv, 1e-4);\n"
        "    return lightCol * (e.baseColor * (diff + caustic) * (1.0 - e.fresnel) + _TapetumColor.rgb * retro + coatSpec);\n"
        "}\n"
    )


def _hlsl_properties_block(c: dict) -> str:
    return (
        "    Properties {\n"
        "        _IrisTex (\"Iris Map (Cartesian)\", 2D) = \"white\" {}\n"
        "        _IrisTexWeight (\"Iris Texture Weight\", Range(0,1)) = 0.0\n"
        f"        _CorneaIOR (\"Cornea IOR\", Range(1.0,1.6)) = {_f(c['ior'])}\n"
        f"        _LimbusRadius (\"Limbus Radius (m)\", Float) = {_f(c['r_l'])}\n"
        f"        _CorneaRadius (\"Cornea Radius (m)\", Float) = {_f(c['r_c'])}\n"
        f"        _CorneaCenterA (\"Cornea Center Axial (m)\", Float) = {_f(c['a_cc'])}\n"
        f"        _IrisPlaneA (\"Iris Plane Axial (m)\", Float) = {_f(c['a_i'])}\n"
        f"        _BowlDepth (\"Bowl Depth (m)\", Float) = {_f(c['bowl_depth'])}\n"
        f"        _BowlCurvature (\"Bowl Curvature\", Range(0,1.5)) = {_f(c['bowl_curvature'])}\n"
        f"        _TauMax (\"Max Ray Distance (m)\", Float) = {_f(c['tau_max'])}\n"
        f"        _PupilA (\"Pupil Half-Width\", Range(0.01,0.92)) = {_f(c['pupil_a'])}\n"
        f"        _PupilB (\"Pupil Half-Height\", Range(0.01,0.92)) = {_f(c['pupil_b'])}\n"
        f"        _PupilShape (\"Pupil Shape (0=Round,1=SlitV,2=SlitH)\", Float) = {c['pupil_shape_id']}\n"
        f"        _PupilSoftness (\"Pupil Edge Softness\", Range(0.002,0.12)) = {_f(c['pupil_softness'])}\n"
        f"        _PupilRef (\"Reference Image Pupil Radius\", Range(0.05,0.75)) = {_f(c['pupil_ref'])}\n"
        f"        _CausticStrength (\"Caustic Strength\", Range(0,4)) = {_f(c['caustic_strength'])}\n"
        f"        _EyeshineStrength (\"Eyeshine Strength\", Range(0,4)) = {_f(c['eyeshine_strength'])}\n"
        f"        _EyeshineRoughness (\"Eyeshine Roughness\", Range(0.04,0.65)) = {_f(c['eyeshine_roughness'])}\n"
        f"        _CorneaRoughness (\"Cornea Roughness\", Range(0.005,0.25)) = {_f(c['cornea_roughness'])}\n"
        f"        _ScleraRedness (\"Sclera Redness\", Range(0,1)) = {_f(c['sclera_redness'])}\n"
        f"        _IrisInner (\"Iris Inner Color (sRGB)\", Color) = ({_rgb_srgb(c['iris_inner'])}, 1)\n"
        f"        _IrisOuter (\"Iris Outer Color (sRGB)\", Color) = ({_rgb_srgb(c['iris_outer'])}, 1)\n"
        f"        _LimbalColor (\"Limbal Ring Color (sRGB)\", Color) = ({_rgb_srgb(c['limbal_color'])}, 1)\n"
        f"        _TapetumColor (\"Tapetum Color (sRGB)\", Color) = ({_rgb_srgb(c['tapetum_color'])}, 1)\n"
        f"        _ScleraColor (\"Sclera Color (sRGB)\", Color) = ({_rgb_srgb(c['sclera_color'])}, 1)\n"
        "    }\n"
    )


def _assert_no_symlinks_under(root: Path, target: Path) -> None:
    """Refuse pre-existing symlinks on target or any intermediate directory under ``root``."""
    cur = root
    if cur.is_symlink():
        raise ValueError(f"Refusing symlinked output directory '{cur}'")
    for part in target.relative_to(root).parts:
        cur = cur / part
        if cur.is_symlink():
            raise ValueError(f"Refusing symlink inside export tree: '{cur}'")


def _write_atomic_text(root: Path, rel: str, text_data: str) -> str:
    path = root / rel
    _assert_no_symlinks_under(root, path)
    path.parent.mkdir(parents=True, exist_ok=True)
    _assert_no_symlinks_under(root, path)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{secrets.token_hex(4)}.tmp")
    raw = text_data.encode("utf-8")
    try:
        with open(tmp, "wb") as fh:
            fh.write(raw)
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass
    return hashlib.sha256(raw).hexdigest()


def generate_runtime_bundle(params: dict, targets: list[str] | tuple[str, ...] | None = None, tier: str = "DESKTOP") -> dict:
    """Build deterministic clean-room MIT runtime shaders for requested targets in memory (NO_NUMPY_OK)."""
    from .emit_engines import emit_godot4, emit_three_tsl, emit_ue5
    from .emit_unity import emit_unity_urp, emit_vrchat_builtin

    chosen = [str(t).upper() for t in (targets or EYE_RUNTIME_TARGETS) if str(t).upper() in EYE_RUNTIME_TARGETS]
    if not chosen:
        chosen = list(EYE_RUNTIME_TARGETS)
    t_norm = "MOBILE" if str(tier or "DESKTOP").upper() == "MOBILE" else "DESKTOP"

    dispatch = {
        "VRCHAT_BUILTIN": emit_vrchat_builtin,
        "UNITY_URP": emit_unity_urp,
        "GODOT_4": emit_godot4,
        "UE5": emit_ue5,
        "THREE_TSL": emit_three_tsl,
    }
    files: dict[str, str] = {}
    target_notes: dict[str, str] = {}
    for tgt in chosen:
        res = dispatch[tgt](params, tier=t_norm)
        files.update(res["files"])
        target_notes[tgt] = res["notes"]

    manifest = {
        "schema_version": 2,
        "generator": "angelo_cornea_eye_v4.0.0",
        "license": "MIT",
        "tier": t_norm,
        "targets": chosen,
        "uv_encoding": "AngeloEye UV0 planar-polar [0,1]; AngeloEyeGaze UV1 packed [0,1] (2*uv-1 OpenGL, V-flipped on glTF/DX targets).",
        "uv_channel_note": "BUILD_PAIR exports AngeloEye=UV0, AngeloEyeGaze=UV1. On multi-UV UPGRADE meshes (where UV0 is head skin), Godot 4 (2 UV channels max) requires splitting eyeballs or baking fallback.",
        "tangent_requirement": "Export explicit normals and MikkTSpace tangents; do not recompute tangents on import.",
        "files": {
            rel: {
                "bytes": len(content.encode("utf-8")),
                "sha256": hashlib.sha256(content.encode("utf-8")).hexdigest(),
            }
            for rel, content in sorted(files.items())
        },
        "notes": target_notes,
    }
    files["manifest.json"] = json.dumps(manifest, indent=2, sort_keys=True) + "\n"
    return {"manifest": manifest, "files": files, "targets": chosen, "tier": t_norm}


def write_runtime_bundle(output_dir: str | Path, params: dict, targets=None, tier: str = "DESKTOP") -> dict:
    """Atomically write MIT runtime shader bundle + SHA-256 verified ``manifest.json`` (symlink-safe)."""
    bundle = generate_runtime_bundle(params, targets=targets, tier=tier)
    out = Path(output_dir)
    if out.is_symlink():
        raise ValueError(f"Refusing symlinked output directory '{out}'")
    out.mkdir(parents=True, exist_ok=True)
    written = {}
    for rel, content in sorted(bundle["files"].items()):
        written[rel] = _write_atomic_text(out, rel, content)
    return {
        "output_dir": str(out),
        "targets": bundle["targets"],
        "tier": bundle["tier"],
        "file_count": len(written),
        "files": written,
        "manifest": bundle["manifest"],
    }


__all__ = (
    "_f",
    "_hlsl_properties_block",
    "_hlsl_shared_optics_body",
    "_rgb",
    "_rgb_srgb",
    "_shader_constants",
    "generate_runtime_bundle",
    "write_runtime_bundle",
)
