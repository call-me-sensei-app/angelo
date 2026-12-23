# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: MIT
"""Clean-room Unity HLSL Custom-Function emitter and Three.js Physical/TSL descriptor (NO_NUMPY_OK).

Avoids fragile serialized Unity Shader Graph JSON internals: emits portable MIT-licensed HLSL
surface evaluation functions (``AngeloEvaluateSurface_float``) designed to slot cleanly into
maintained Built-in, URP (Lit / Complex Lit), and HDRP (Lit / StackLit / Fabric) templates.
Also emits structured Three.js ``MeshPhysicalMaterial`` / TSL specs for Angelo's Web preview.
"""

import re

from .engine_link_material_ir import linear_to_srgb, needs_custom_shader

_SAFE_IDENT = re.compile(r"[^A-Za-z0-9_]")

_HLSL_HELPERS = """// SPDX-License-Identifier: MIT
float3 AngeloHash3(float3 p) {
    p = frac(p * float3(0.1031, 0.1030, 0.0973));
    p += dot(p, p.yxz + 33.33);
    return frac((p.xxy + p.yxx) * p.zyx);
}
float AngeloVNoise(float3 p) {
    float3 i = floor(p);
    float3 f = frac(p);
    float3 u = f * f * (3.0 - 2.0 * f);
    float n000 = AngeloHash3(i + float3(0,0,0)).x;
    float n100 = AngeloHash3(i + float3(1,0,0)).x;
    float n010 = AngeloHash3(i + float3(0,1,0)).x;
    float n110 = AngeloHash3(i + float3(1,1,0)).x;
    float n001 = AngeloHash3(i + float3(0,0,1)).x;
    float n101 = AngeloHash3(i + float3(1,0,1)).x;
    float n011 = AngeloHash3(i + float3(0,1,1)).x;
    float n111 = AngeloHash3(i + float3(1,1,1)).x;
    return lerp(
        lerp(lerp(n000, n100, u.x), lerp(n010, n110, u.x), u.y),
        lerp(lerp(n001, n101, u.x), lerp(n011, n111, u.x), u.y),
        u.z);
}
float AngeloFbm(float3 p, float scale, float detail, float roughness) {
    float3 q = p * scale;
    float sum = 0.0, amp = 0.5, norm = 0.0;
    int octs = clamp((int)ceil(detail), 1, 8);
    [unroll] for (int i = 0; i < 8; i++) {
        if (i >= octs) break;
        sum += amp * AngeloVNoise(q);
        norm += amp;
        q *= 2.02;
        amp *= clamp(roughness, 0.05, 0.95);
    }
    return norm > 0.0 ? sum / norm : 0.5;
}
float3 AngeloThinFilm(float ndotv, float thicknessNm, float filmIor) {
    float cosT = sqrt(max(0.0, 1.0 - (1.0 - ndotv * ndotv) / max(filmIor * filmIor, 1.001)));
    float opd = 2.0 * filmIor * thicknessNm * cosT;
    float3 phase = (6.2831853 * opd) / float3(650.0, 510.0, 475.0);
    return saturate(0.5 + 0.5 * cos(phase));
}
"""


def _fn_name(uid):
    cleaned = _SAFE_IDENT.sub("_", str(uid or "mat")).strip("_") or "mat"
    return f"AngeloEval_{cleaned}_float"


def _f(v):
    return f"{float(v):.5f}"


def _v3(v):
    seq = list(v) if hasattr(v, "__len__") else [v, v, v]
    while len(seq) < 3:
        seq.append(seq[-1] if seq else 0.0)
    return f"float3({_f(seq[0])}, {_f(seq[1])}, {_f(seq[2])})"


def _eval_simple_hlsl(nodes, nid, out_socket, body, seen):
    if nid in seen or nid not in nodes:
        return "0.5", "float"
    seen.add(nid)
    nd = nodes[nid]
    t, p = nd["type"], nd["props"]
    var = f"h_{nid}"

    def _in(name, fb, want="float"):
        inp = nd["inputs"].get(name)
        if inp and inp.get("link"):
            e, et = _eval_simple_hlsl(nodes, inp["link"][0], inp["link"][1], body, seen)
            if want == "float" and et == "float3":
                return f"dot({e}, float3(0.2126, 0.7152, 0.0722))"
            if want == "float3" and et == "float":
                return f"float3({e}, {e}, {e})"
            return e
        v = inp["value"] if inp else fb
        return _f(v[0] if hasattr(v, "__len__") else v) if want == "float" else _v3(v)

    def _in_idx(idx, fb, want="float"):
        for inp in nd["inputs"].values():
            if inp.get("index") == idx:
                if inp.get("link"):
                    e, et = _eval_simple_hlsl(nodes, inp["link"][0], inp["link"][1], body, seen)
                    if want == "float" and et == "float3":
                        return f"dot({e}, float3(0.2126, 0.7152, 0.0722))"
                    if want == "float3" and et == "float":
                        return f"float3({e}, {e}, {e})"
                    return e
                v = inp["value"]
                return _f(v[0] if hasattr(v, "__len__") else v) if want == "float" else _v3(v)
        return _f(fb) if want == "float" else _v3(fb)

    if t == "VALUE":
        return _f(p.get("value", 0.0)), "float"
    if t == "RGB":
        return _v3(p.get("color", [1, 1, 1])), "float3"
    if t in {"TEX_COORD", "UVMAP"}:
        return "float3(uv, 0.0)", "float3"
    if t == "TEX_NOISE":
        sc, det, rgh = _in("Scale", 5.0), _in("Detail", 2.0), _in("Roughness", 0.5)
        vec = _in("Vector", [0, 0, 0], "float3") if nd["inputs"].get("Vector", {}).get("link") else "float3(uv, 0.0)"
        body.append(f"    float {var} = AngeloFbm({vec}, {sc}, {det}, {rgh});")
        return var, "float"
    if t == "MATH":
        a, b = _in_idx(0, 0.5), _in_idx(1, 0.5)
        ops = {"ADD": f"({a}+{b})", "SUBTRACT": f"({a}-{b})", "MULTIPLY": f"({a}*{b})",
               "DIVIDE": f"({a}/max(abs({b}),1e-5))", "POWER": f"pow(max({a},0.0),{b})",
               "MINIMUM": f"min({a},{b})", "MAXIMUM": f"max({a},{b})"}
        expr = ops.get(p.get("operation", "ADD"), f"({a}+{b})")
        if p.get("use_clamp"):
            expr = f"saturate({expr})"
        body.append(f"    float {var} = {expr};")
        return var, "float"
    if t in {"MIX", "MIX_RGB"}:
        dtype = "RGBA" if t == "MIX_RGB" else p.get("data_type", "FLOAT")
        fac = f"saturate({_in_idx(0, 0.5)})"
        if dtype == "FLOAT":
            a, b = _in_idx(2, 0.0), _in_idx(3, 1.0)
            body.append(f"    float {var} = lerp({a}, {b}, {fac});")
            return var, "float"
        ia, ib = (1, 2) if t == "MIX_RGB" else (6, 7)
        a, b = _in_idx(ia, [0.5, 0.5, 0.5], "float3"), _in_idx(ib, [0.5, 0.5, 0.5], "float3")
        body.append(f"    float3 {var} = lerp({a}, {b}, {fac});")
        return var, "float3"
    if t == "VALTORGB":
        fac = f"saturate({_in_idx(0, 0.5)})"
        stops = sorted(p.get("stops") or [{"pos": 0.0, "color": [0, 0, 0]}, {"pos": 1.0, "color": [1, 1, 1]}], key=lambda s: s["pos"])
        body.append(f"    float {var}_f = {fac};")
        body.append(f"    float3 {var} = {_v3(stops[0]['color'])};")
        for s0, s1 in zip(stops, stops[1:]):
            d = max(s1["pos"] - s0["pos"], 1e-5)
            body.append(f"    {var} = lerp({var}, {_v3(s1['color'])}, saturate(({var}_f - {_f(s0['pos'])}) / {_f(d)}));")
        return var, "float3"
    if t == "FRESNEL":
        ior = _in("IOR", 1.45)
        body.append(f"    float {var}_f0 = pow(({ior} - 1.0) / max({ior} + 1.0, 1.001), 2.0);")
        body.append(f"    float {var} = {var}_f0 + (1.0 - {var}_f0) * pow(1.0 - saturate(dot(normalWS, viewDirWS)), 5.0);")
        return var, "float"
    return "0.5", "float"


def emit_unity_hlsl(ir, *, force=False):
    """Emit shared MIT HLSL surface evaluator for Unity Built-in / URP / HDRP maintained templates."""
    if not force and not needs_custom_shader(ir, "unity"):
        return None
    params = ir.get("parameters") or {}
    bindings = ir.get("bindings") or {}
    nodes = ir.get("nodes") or {}
    lobes = set(ir.get("advanced_lobes") or ())
    fn = _fn_name(ir["uid"])
    body = []

    def _ch(key, fallback, want):
        if key in bindings and ir.get("socket_fidelity", {}).get(key) in {"compiled", "native"}:
            e, et = _eval_simple_hlsl(nodes, bindings[key]["node"], bindings[key]["output"], body, set())
            if want == "float" and et == "float3":
                return f"dot({e}, float3(0.2126, 0.7152, 0.0722))"
            if want == "float3" and et == "float":
                return f"float3({e}, {e}, {e})"
            return e
        return fallback

    alb = _ch("base_color", "baseColorIn", "float3")
    rgh = _ch("roughness", "roughnessIn", "float")
    met = _ch("metallic", "metallicIn", "float")
    coat = _ch("coat_weight", "coatWeightIn", "float")

    lines = [
        _HLSL_HELPERS.strip(),
        "",
        f"// Unity Built-in / URP / HDRP Custom Function (uid={ir['uid']}, topo={ir['topology_hash']})",
        f"void {fn}(",
        "    float2 uv, float3 normalWS, float3 viewDirWS,",
        "    float3 baseColorIn, float roughnessIn, float metallicIn, float coatWeightIn,",
        "    float thinFilmThickness, float thinFilmIor,",
        "    out float3 outBaseColor, out float outSmoothness, out float outMetallic, out float outCoatMask)",
        "{",
    ]
    lines.extend(body)
    lines.append(f"    float3 col = {alb};")
    if "thin_film" in lobes:
        lines.append("    float3 film = AngeloThinFilm(saturate(dot(normalWS, viewDirWS)), thinFilmThickness, thinFilmIor);")
        lines.append("    col = lerp(col, col * (0.65 + 0.70 * film), saturate(thinFilmThickness / 400.0));")
    lines.append("    outBaseColor = col;")
    lines.append(f"    outSmoothness = 1.0 - saturate({rgh});")
    lines.append(f"    outMetallic = saturate({met});")
    lines.append(f"    outCoatMask = saturate({coat});")
    lines.append("}")
    return {
        "language": "hlsl",
        "function": fn,
        "material_uid": ir["uid"],
        "material_name": ir["name"],
        "topology_hash": ir["topology_hash"],
        "code": "\n".join(lines) + "\n",
        "defaults": {
            "base_color_srgb": linear_to_srgb(params.get("base_color", [0.8, 0.8, 0.8, 1.0])),
            "roughness": float(params.get("roughness", 0.5)),
            "metallic": float(params.get("metallic", 0.0)),
            "coat_weight": float(params.get("coat_weight", 0.0)),
            "thin_film_thickness": float(params.get("thin_film_thickness", 0.0)),
            "thin_film_ior": float(params.get("thin_film_ior", 1.5)),
        },
    }


def emit_threejs_material_spec(ir):
    """Emit Three.js ``MeshPhysicalMaterial`` uniform patch + TSL/OpenPBR feature flags for Web preview."""
    p = ir.get("parameters") or {}
    out = {
        "uid": ir["uid"],
        "material": ir["name"],
        "topology_hash": ir["topology_hash"],
        "fidelity": ir["fidelity"],
        "properties": {},
    }
    props = out["properties"]
    if "base_color" in p:
        props["color"] = p["base_color"][:3]
    if "roughness" in p:
        props["roughness"] = max(0.0, min(1.0, float(p["roughness"])))
    if "metallic" in p:
        props["metalness"] = max(0.0, min(1.0, float(p["metallic"])))
    if "ior" in p:
        props["ior"] = max(1.0, min(2.333, float(p["ior"])))
    if "specular_ior_level" in p:
        props["specularIntensity"] = max(0.0, min(1.0, float(p["specular_ior_level"]) * 2.0))
    if "coat_weight" in p:
        props["clearcoat"] = max(0.0, min(1.0, float(p["coat_weight"])))
    if "coat_roughness" in p:
        props["clearcoatRoughness"] = max(0.0, min(1.0, float(p["coat_roughness"])))
    if "sheen_weight" in p:
        props["sheen"] = max(0.0, min(1.0, float(p["sheen_weight"])))
    if "sheen_roughness" in p:
        props["sheenRoughness"] = max(0.0, min(1.0, float(p["sheen_roughness"])))
    if "sheen_tint" in p:
        props["sheenColor"] = p["sheen_tint"][:3]
    if "transmission_weight" in p:
        props["transmission"] = max(0.0, min(1.0, float(p["transmission_weight"])))
    if "specular_anisotropy" in p:
        props["anisotropy"] = max(0.0, min(1.0, float(p["specular_anisotropy"])))
    if "thin_film_thickness" in p:
        tf = max(0.0, float(p["thin_film_thickness"]))
        props["iridescence"] = 1.0 if tf > 1e-4 else 0.0
        props["iridescenceThicknessRange"] = [0.0, tf]
    if "thin_film_ior" in p:
        props["iridescenceIOR"] = max(1.0, min(2.333, float(p["thin_film_ior"])))
    if "emission_color" in p:
        props["emissive"] = p["emission_color"][:3]
    if "emission_strength" in p:
        props["emissiveIntensity"] = max(0.0, float(p["emission_strength"]))
    if "alpha" in p:
        props["opacity"] = max(0.0, min(1.0, float(p["alpha"])))
    return out
