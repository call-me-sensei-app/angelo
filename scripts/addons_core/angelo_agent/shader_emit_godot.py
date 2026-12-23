# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: MIT
"""Clean-room Godot 4.4-4.7 ``shader_type spatial;`` compiler from Angelo Material IR (NO_NUMPY_OK).

Emits MIT-licensed surface-input expressions inside Godot's ``fragment()`` function (ALBEDO,
ROUGHNESS, METALLIC, NORMAL_MAP, CLEARCOAT, CLEARCOAT_ROUGHNESS, EMISSION, ALPHA, SSS_STRENGTH,
ANISOTROPY) while keeping Godot's native lighting, shadows, SDFGI/VoxelGI/LightmapGI, and
Forward+/Mobile/Compatibility backends completely intact.

Every unlinked BSDF parameter and exposed graph leaf is declared as a typed ``uniform`` so live
slider tweaks update via ``ShaderMaterial.set_shader_parameter()`` with zero shader recompile.
Procedural noise/Voronoi helpers are clean-room MIT implementations (never Blender GPL GLSL).
"""

import re

from .engine_link_material_ir import linear_to_srgb, needs_custom_shader
from .shader_emit_godot_lib import HELPERS as _HELPERS

_SAFE_IDENT = re.compile(r"[^A-Za-z0-9_]")


def _ident(text, prefix="u_"):
    cleaned = _SAFE_IDENT.sub("_", str(text or "p")).strip("_") or "p"
    return f"{prefix}{cleaned}"


def _fmt_f(v):
    return f"{float(v):.5f}"


def _fmt_v3(v):
    seq = list(v) if hasattr(v, "__len__") else [v, v, v]
    while len(seq) < 3:
        seq.append(seq[-1] if seq else 0.0)
    return f"vec3({_fmt_f(seq[0])}, {_fmt_f(seq[1])}, {_fmt_f(seq[2])})"


def _fmt_v4(v):
    seq = list(v) if hasattr(v, "__len__") else [v, v, v, 1.0]
    while len(seq) < 4:
        seq.append(1.0 if len(seq) == 3 else 0.0)
    return f"vec4({_fmt_f(seq[0])}, {_fmt_f(seq[1])}, {_fmt_f(seq[2])}, {_fmt_f(seq[3])})"


def _as_float(expr, etype):
    if etype == "float":
        return expr
    if etype == "vec3":
        return f"dot({expr}, vec3(0.2126, 0.7152, 0.0722))"
    if etype == "vec4":
        return f"dot(({expr}).rgb, vec3(0.2126, 0.7152, 0.0722))"
    return f"float({expr})"


def _as_vec3(expr, etype):
    if etype == "vec3":
        return expr
    if etype == "vec4":
        return f"({expr}).rgb"
    return f"vec3({expr})"


class _GodotEmitter:
    def __init__(self, ir):
        self.ir = ir
        self.nodes = ir.get("nodes") or {}
        self.helpers = set()
        self.uniforms = []
        self.uniform_seen = set()
        self.uniform_values = {}
        self.body = []
        self.emitted = {}
        self.tex_counter = 0

    def _add_uniform(self, decl, name, default_val):
        if name not in self.uniform_seen:
            self.uniform_seen.add(name)
            self.uniforms.append(decl)
            self.uniform_values[name] = default_val

    def _eval_input(self, node, name, fallback_val, want="float"):
        inp = node["inputs"].get(name)
        if inp is None:
            for k, v in node["inputs"].items():
                if k == name or k.startswith(name + "_"):
                    inp = v
                    break
        if inp is not None and inp.get("link"):
            src_id, src_out = inp["link"]
            expr, etype = self.emit_node(src_id, src_out)
            return _as_float(expr, etype) if want == "float" else _as_vec3(expr, etype)
        val = inp["value"] if inp is not None else fallback_val
        if want == "float":
            if hasattr(val, "__len__"):
                val = val[0] if val else fallback_val
            return _fmt_f(val)
        return _fmt_v3(val)

    def _eval_input_idx(self, node, idx, fallback_val, want="float"):
        for inp in node["inputs"].values():
            if inp.get("index") == idx:
                if inp.get("link"):
                    src_id, src_out = inp["link"]
                    expr, etype = self.emit_node(src_id, src_out)
                    return _as_float(expr, etype) if want == "float" else _as_vec3(expr, etype)
                val = inp["value"]
                return _fmt_f(val[0] if hasattr(val, "__len__") else val) if want == "float" else _fmt_v3(val)
        return _fmt_f(fallback_val) if want == "float" else _fmt_v3(fallback_val)

    def emit_node(self, nid, out_socket=""):
        cache_key = (nid, out_socket)
        if cache_key in self.emitted:
            return self.emitted[cache_key]
        nd = self.nodes.get(nid)
        if nd is None:
            return "0.5", "float"
        ntype = nd["type"]
        props = nd["props"]
        var = f"v_{nid}_{len(self.emitted)}"

        if ntype == "VALUE":
            uname = _ident(nd["name"], "u_val_")
            val = float(props.get("value", 0.0))
            self._add_uniform(f"uniform float {uname} = {_fmt_f(val)};", uname, val)
            res = (uname, "float")
        elif ntype == "RGB":
            uname = _ident(nd["name"], "u_col_")
            col = linear_to_srgb(props.get("color", [1, 1, 1, 1]))
            self._add_uniform(f"uniform vec4 {uname} : source_color = {_fmt_v4(col)};", uname, col)
            res = (f"{uname}.rgb", "vec3")
        elif ntype in {"TEX_COORD", "UVMAP"}:
            if out_socket.lower() in {"object", "generated"}:
                res = ("(INV_VIEW_MATRIX * vec4(VERTEX, 1.0)).xyz", "vec3")
            elif out_socket.lower() == "normal":
                res = ("NORMAL", "vec3")
            else:
                res = ("vec3(ang_uv, 0.0)", "vec3")
        elif ntype == "NEW_GEOMETRY":
            lo = out_socket.lower()
            if lo == "normal":
                res = ("NORMAL", "vec3")
            elif lo == "incoming":
                res = ("VIEW", "vec3")
            else:
                res = ("(INV_VIEW_MATRIX * vec4(VERTEX, 1.0)).xyz", "vec3")
        elif ntype == "MAPPING":
            vec = self._eval_input(nd, "Vector", [0, 0, 0], "vec3")
            loc = self._eval_input(nd, "Location", [0, 0, 0], "vec3")
            scl = self._eval_input(nd, "Scale", [1, 1, 1], "vec3")
            self.body.append(f"\tvec3 {var} = ({vec} * {scl}) + {loc};")
            res = (var, "vec3")
        elif ntype == "TEX_IMAGE":
            self.tex_counter += 1
            uname = _ident(props.get("image_name") or f"tex_{self.tex_counter}", "u_tex_")
            hint = ": source_color" if props.get("color_space") == "srgb" else ": hint_default_white"
            self._add_uniform(f"uniform sampler2D {uname} {hint};", uname, props.get("image_name", ""))
            uv = self._eval_input(nd, "Vector", [0, 0, 0], "vec3")
            uv_expr = f"({uv}).xy" if nd["inputs"].get("Vector", {}).get("link") else "ang_uv"
            self.body.append(f"\tvec4 {var} = texture({uname}, {uv_expr});")
            res = (f"{var}.a", "float") if out_socket.lower() == "alpha" else (f"{var}.rgb", "vec3")
        elif ntype == "TEX_NOISE":
            self.helpers.update({"hash", "fbm"})
            vec = self._eval_input(nd, "Vector", [0, 0, 0], "vec3")
            p_expr = vec if nd["inputs"].get("Vector", {}).get("link") else "vec3(ang_uv, 0.0)"
            sc = self._eval_input(nd, "Scale", 5.0, "float")
            det = self._eval_input(nd, "Detail", 2.0, "float")
            rgh = self._eval_input(nd, "Roughness", 0.5, "float")
            self.body.append(f"\tfloat {var} = _ang_fbm({p_expr}, {sc}, {det}, {rgh});")
            res = (f"vec3({var})", "vec3") if out_socket.lower() == "color" else (var, "float")
        elif ntype == "TEX_VORONOI":
            self.helpers.update({"hash", "voronoi"})
            vec = self._eval_input(nd, "Vector", [0, 0, 0], "vec3")
            p_expr = vec if nd["inputs"].get("Vector", {}).get("link") else "vec3(ang_uv, 0.0)"
            sc = self._eval_input(nd, "Scale", 5.0, "float")
            rnd = self._eval_input(nd, "Randomness", 1.0, "float")
            self.body.append(f"\tvec2 {var} = _ang_voronoi({p_expr}, {sc}, {rnd});")
            res = (f"vec3({var}.y)", "vec3") if out_socket.lower() == "color" else (f"{var}.x", "float")
        elif ntype == "TEX_WAVE":
            vec = self._eval_input(nd, "Vector", [0, 0, 0], "vec3")
            p_expr = vec if nd["inputs"].get("Vector", {}).get("link") else "vec3(ang_uv, 0.0)"
            sc = self._eval_input(nd, "Scale", 5.0, "float")
            axis = {"X": "x", "Y": "y", "Z": "z"}.get(props.get("bands_direction", "X"), "x")
            self.body.append(f"\tfloat {var} = 0.5 + 0.5 * sin(({p_expr}).{axis} * {sc} * 6.2831853);")
            res = (var, "float")
        elif ntype == "TEX_CHECKER":
            vec = self._eval_input(nd, "Vector", [0, 0, 0], "vec3")
            p_expr = vec if nd["inputs"].get("Vector", {}).get("link") else "vec3(ang_uv, 0.0)"
            sc = self._eval_input(nd, "Scale", 5.0, "float")
            c1 = self._eval_input(nd, "Color1", [0.8, 0.8, 0.8], "vec3")
            c2 = self._eval_input(nd, "Color2", [0.2, 0.2, 0.2], "vec3")
            self.body.append(f"\tvec3 {var}_q = floor(({p_expr}) * {sc});")
            self.body.append(f"\tfloat {var}_m = mod({var}_q.x + {var}_q.y + {var}_q.z, 2.0);")
            res = (f"{var}_m", "float") if out_socket.lower() == "fac" else (f"mix({c1}, {c2}, {var}_m)", "vec3")
        elif ntype == "MATH":
            a = self._eval_input_idx(nd, 0, 0.5, "float")
            b = self._eval_input_idx(nd, 1, 0.5, "float")
            c = self._eval_input_idx(nd, 2, 0.5, "float")
            op = props.get("operation", "ADD")
            expr_map = {
                "ADD": f"({a} + {b})", "SUBTRACT": f"({a} - {b})", "MULTIPLY": f"({a} * {b})",
                "DIVIDE": f"({a} / max(abs({b}), 1e-5))", "POWER": f"pow(max({a}, 0.0), {b})",
                "SQRT": f"sqrt(max({a}, 0.0))", "ABSOLUTE": f"abs({a})", "MINIMUM": f"min({a}, {b})",
                "MAXIMUM": f"max({a}, {b})", "MODULO": f"mod({a}, max(abs({b}), 1e-5))",
                "SINE": f"sin({a})", "COSINE": f"cos({a})", "LESS_THAN": f"step({a}, {b})",
                "GREATER_THAN": f"step({b}, {a})", "MULTIPLY_ADD": f"({a} * {b} + {c})",
            }
            expr = expr_map.get(op, f"({a} + {b})")
            if props.get("use_clamp"):
                expr = f"clamp({expr}, 0.0, 1.0)"
            self.body.append(f"\tfloat {var} = {expr};")
            res = (var, "float")
        elif ntype == "VECT_MATH":
            a = self._eval_input_idx(nd, 0, [0, 0, 0], "vec3")
            b = self._eval_input_idx(nd, 1, [0, 0, 0], "vec3")
            s = self._eval_input(nd, "Scale", 1.0, "float")
            op = props.get("operation", "ADD")
            if op == "DOT_PRODUCT":
                self.body.append(f"\tfloat {var} = dot({a}, {b});")
                res = (var, "float")
            elif op == "LENGTH":
                self.body.append(f"\tfloat {var} = length({a});")
                res = (var, "float")
            elif op == "DISTANCE":
                self.body.append(f"\tfloat {var} = distance({a}, {b});")
                res = (var, "float")
            else:
                vmap = {
                    "ADD": f"({a} + {b})", "SUBTRACT": f"({a} - {b})", "MULTIPLY": f"({a} * {b})",
                    "SCALE": f"({a} * {s})", "CROSS_PRODUCT": f"cross({a}, {b})",
                    "NORMALIZE": f"normalize({a})", "REFLECT": f"reflect({a}, {b})",
                    "FRACTION": f"fract({a})", "FLOOR": f"floor({a})", "CEIL": f"ceil({a})",
                }
                self.body.append(f"\tvec3 {var} = {vmap.get(op, f'({a} + {b})')};")
                res = (var, "vec3")
        elif ntype == "MAP_RANGE":
            v = self._eval_input_idx(nd, 0, 0.5, "float")
            fmin = self._eval_input_idx(nd, 1, 0.0, "float")
            fmax = self._eval_input_idx(nd, 2, 1.0, "float")
            tmin = self._eval_input_idx(nd, 3, 0.0, "float")
            tmax = self._eval_input_idx(nd, 4, 1.0, "float")
            self.body.append(f"\tfloat {var}_t = ({v} - {fmin}) / max(abs({fmax} - {fmin}), 1e-5);")
            if props.get("clamp", True):
                self.body.append(f"\t{var}_t = clamp({var}_t, 0.0, 1.0);")
            if props.get("interpolation_type") == "SMOOTHSTEP":
                self.body.append(f"\t{var}_t = {var}_t * {var}_t * (3.0 - 2.0 * {var}_t);")
            self.body.append(f"\tfloat {var} = mix({tmin}, {tmax}, {var}_t);")
            res = (var, "float")
        elif ntype == "CLAMP":
            v = self._eval_input_idx(nd, 0, 0.5, "float")
            lo = self._eval_input_idx(nd, 1, 0.0, "float")
            hi = self._eval_input_idx(nd, 2, 1.0, "float")
            self.body.append(f"\tfloat {var} = clamp({v}, min({lo}, {hi}), max({lo}, {hi}));")
            res = (var, "float")
        elif ntype in {"MIX", "MIX_RGB"}:
            dtype = "RGBA" if ntype == "MIX_RGB" else props.get("data_type", "FLOAT")
            fac = self._eval_input_idx(nd, 0, 0.5, "float")
            fac_e = f"clamp({fac}, 0.0, 1.0)" if props.get("clamp_factor", True) else fac
            if dtype == "FLOAT":
                a, b = self._eval_input_idx(nd, 2, 0.0, "float"), self._eval_input_idx(nd, 3, 1.0, "float")
                self.body.append(f"\tfloat {var} = mix({a}, {b}, {fac_e});")
                res = (var, "float")
            elif dtype == "VECTOR":
                a, b = self._eval_input_idx(nd, 4, [0, 0, 0], "vec3"), self._eval_input_idx(nd, 5, [1, 1, 1], "vec3")
                self.body.append(f"\tvec3 {var} = mix({a}, {b}, {fac_e});")
                res = (var, "vec3")
            else:
                idx_a, idx_b = (1, 2) if ntype == "MIX_RGB" else (6, 7)
                a, b = self._eval_input_idx(nd, idx_a, [0.5, 0.5, 0.5], "vec3"), self._eval_input_idx(nd, idx_b, [0.5, 0.5, 0.5], "vec3")
                bt = props.get("blend_type", "MIX")
                if bt == "MULTIPLY":
                    expr = f"mix({a}, {a} * {b}, {fac_e})"
                elif bt == "ADD":
                    expr = f"({a} + {b} * {fac_e})"
                elif bt == "SUBTRACT":
                    expr = f"({a} - {b} * {fac_e})"
                elif bt == "SCREEN":
                    expr = f"mix({a}, vec3(1.0) - (vec3(1.0) - {a}) * (vec3(1.0) - {b}), {fac_e})"
                elif bt == "DARKEN":
                    expr = f"mix({a}, min({a}, {b}), {fac_e})"
                elif bt == "LIGHTEN":
                    expr = f"mix({a}, max({a}, {b}), {fac_e})"
                elif bt == "DIFFERENCE":
                    expr = f"mix({a}, abs({a} - {b}), {fac_e})"
                else:
                    expr = f"mix({a}, {b}, {fac_e})"
                if props.get("clamp_result") or props.get("use_clamp"):
                    expr = f"clamp({expr}, vec3(0.0), vec3(1.0))"
                self.body.append(f"\tvec3 {var} = {expr};")
                res = (var, "vec3")
        elif ntype == "VALTORGB":
            fac = self._eval_input_idx(nd, 0, 0.5, "float")
            stops = sorted(props.get("stops") or [{"pos": 0.0, "color": [0, 0, 0, 1]}, {"pos": 1.0, "color": [1, 1, 1, 1]}], key=lambda s: s["pos"])
            self.body.append(f"\tfloat {var}_f = clamp({fac}, 0.0, 1.0);")
            self.body.append(f"\tvec3 {var} = {_fmt_v3(stops[0]['color'])};")
            const_mode = props.get("interpolation") == "CONSTANT"
            for prev, nxt in zip(stops, stops[1:]):
                p0, p1 = prev["pos"], max(nxt["pos"], prev["pos"] + 1e-5)
                c1 = _fmt_v3(nxt["color"])
                if const_mode:
                    self.body.append(f"\t{var} = mix({var}, {c1}, step({_fmt_f(nxt['pos'])}, {var}_f));")
                else:
                    self.body.append(f"\t{var} = mix({var}, {c1}, clamp(({var}_f - {_fmt_f(p0)}) / {_fmt_f(p1 - p0)}, 0.0, 1.0));")
            res = (var, "vec3")
        elif ntype == "INVERT":
            fac = self._eval_input_idx(nd, 0, 1.0, "float")
            col = self._eval_input_idx(nd, 1, [0.5, 0.5, 0.5], "vec3")
            self.body.append(f"\tvec3 {var} = mix({col}, vec3(1.0) - {col}, clamp({fac}, 0.0, 1.0));")
            res = (var, "vec3")
        elif ntype == "HUE_SAT":
            self.helpers.add("hsv")
            h = self._eval_input(nd, "Hue", 0.5, "float")
            s = self._eval_input(nd, "Saturation", 1.0, "float")
            v = self._eval_input(nd, "Value", 1.0, "float")
            fac = self._eval_input_idx(nd, 3, 1.0, "float")
            col = self._eval_input(nd, "Color", [0.8, 0.8, 0.8], "vec3")
            self.body.append(f"\tvec3 {var}_h = _ang_rgb2hsv({col});")
            self.body.append(f"\tvec3 {var} = mix({col}, _ang_hsv2rgb(vec3(fract({var}_h.x + {h} - 0.5), clamp({var}_h.y * {s}, 0.0, 1.0), max(0.0, {var}_h.z * {v}))), clamp({fac}, 0.0, 1.0));")
            res = (var, "vec3")
        elif ntype == "BRIGHTCONTRAST":
            col = self._eval_input(nd, "Color", [0.8, 0.8, 0.8], "vec3")
            br = self._eval_input(nd, "Bright", 0.0, "float")
            ct = self._eval_input(nd, "Contrast", 0.0, "float")
            self.body.append(f"\tvec3 {var} = max(vec3(0.0), ({col} - 0.5) * (1.0 + {ct}) + 0.5 + {br});")
            res = (var, "vec3")
        elif ntype == "GAMMA":
            col = self._eval_input(nd, "Color", [0.8, 0.8, 0.8], "vec3")
            g = self._eval_input(nd, "Gamma", 1.0, "float")
            self.body.append(f"\tvec3 {var} = pow(max({col}, vec3(0.0)), vec3(max({g}, 1e-4)));")
            res = (var, "vec3")
        elif ntype in {"SEPXYZ", "SEPARATE_COLOR", "SEPRGB"}:
            src = self._eval_input_idx(nd, 0, [0, 0, 0], "vec3")
            comp = {"x": "x", "r": "x", "red": "x", "y": "y", "g": "y", "green": "y", "z": "z", "b": "z", "blue": "z"}.get(out_socket.lower(), "x")
            res = (f"({src}).{comp}", "float")
        elif ntype in {"COMBXYZ", "COMBINE_COLOR", "COMBRGB"}:
            x = self._eval_input_idx(nd, 0, 0.0, "float")
            y = self._eval_input_idx(nd, 1, 0.0, "float")
            z = self._eval_input_idx(nd, 2, 0.0, "float")
            res = (f"vec3({x}, {y}, {z})", "vec3")
        elif ntype == "FRESNEL":
            ior = self._eval_input(nd, "IOR", 1.45, "float")
            self.body.append(f"\tfloat {var}_f0 = pow(({ior} - 1.0) / max({ior} + 1.0, 1.001), 2.0);")
            self.body.append(f"\tfloat {var} = {var}_f0 + (1.0 - {var}_f0) * pow(1.0 - clamp(dot(NORMAL, VIEW), 0.0, 1.0), 5.0);")
            res = (var, "float")
        elif ntype == "LAYER_WEIGHT":
            blend = self._eval_input(nd, "Blend", 0.5, "float")
            self.body.append(f"\tfloat {var} = pow(1.0 - clamp(dot(NORMAL, VIEW), 0.0, 1.0), mix(5.0, 0.2, clamp({blend}, 0.0, 1.0)));")
            res = (var, "float")
        elif ntype == "NORMAL_MAP":
            col = self._eval_input(nd, "Color", [0.5, 0.5, 1.0], "vec3")
            st = self._eval_input(nd, "Strength", 1.0, "float")
            self.body.append(f"\tvec3 {var} = {col};")
            self.body.append(f"\tfloat {var}_str = {st};")
            res = (var, "vec3")
        elif ntype == "BUMP":
            h = self._eval_input(nd, "Height", 0.5, "float")
            st = self._eval_input(nd, "Strength", 1.0, "float")
            sign = "-1.0" if props.get("invert") else "1.0"
            self.body.append(f"\tfloat {var}_h = {h};")
            self.body.append(f"\tvec3 {var} = normalize(vec3(-dFdx({var}_h) * {st} * {sign}, -dFdy({var}_h) * {st} * {sign}, 1.0)) * 0.5 + 0.5;")
            res = (var, "vec3")
        else:
            res = ("0.5", "float")

        self.emitted[cache_key] = res
        return res


def emit_godot_spatial_shader(ir, *, force=False):
    """Compile Material IR into ``{"code", "uniforms", "topology_hash", "material_uid"}`` or None."""
    if not force and not needs_custom_shader(ir, "godot"):
        return None
    emitter = _GodotEmitter(ir)
    params = ir.get("parameters") or {}
    bindings = ir.get("bindings") or {}
    lobes = set(ir.get("advanced_lobes") or ())

    # Base uniforms for all unlinked Principled/OpenPBR parameters.
    bc_srgb = linear_to_srgb(params.get("base_color", [0.8, 0.8, 0.8, 1.0]))
    emitter._add_uniform(f"uniform vec4 u_base_color : source_color = {_fmt_v4(bc_srgb)};", "u_base_color", bc_srgb)
    for key, u_name, default in (
        ("roughness", "u_roughness", 0.5),
        ("metallic", "u_metallic", 0.0),
        ("specular_ior_level", "u_specular", 0.5),
        ("coat_weight", "u_coat_weight", 0.0),
        ("coat_roughness", "u_coat_roughness", 0.05),
        ("emission_strength", "u_emission_strength", 0.0),
        ("alpha", "u_alpha", 1.0),
        ("subsurface_weight", "u_sss_strength", 0.0),
        ("specular_anisotropy", "u_anisotropy", 0.0),
    ):
        val = float(params.get(key, default) or 0.0) if key in params else default
        emitter._add_uniform(f"uniform float {u_name} = {_fmt_f(val)};", u_name, val)

    em_srgb = linear_to_srgb(params.get("emission_color", [1.0, 1.0, 1.0, 1.0]))
    emitter._add_uniform(f"uniform vec4 u_emission_color : source_color = {_fmt_v4(em_srgb)};", "u_emission_color", em_srgb)

    pom = ir.get("pom")
    if pom:
        emitter.helpers.add("pom")
        emitter._add_uniform("uniform sampler2D u_pom_height : hint_default_white;", "u_pom_height", pom.get("height_image", ""))
        emitter._add_uniform(f"uniform float u_pom_depth = {_fmt_f(pom.get('depth', 0.04))};", "u_pom_depth", pom.get("depth", 0.04))
        emitter._add_uniform(f"uniform int u_pom_steps = {int(pom.get('steps', 16))};", "u_pom_steps", int(pom.get("steps", 16)))

    if "thin_film" in lobes:
        emitter.helpers.add("thin_film")
        tf_t = float(params.get("thin_film_thickness", 0.0) or 0.0)
        tf_i = float(params.get("thin_film_ior", 1.5) or 1.5)
        emitter._add_uniform(f"uniform float u_thin_film_thickness = {_fmt_f(tf_t)};", "u_thin_film_thickness", tf_t)
        emitter._add_uniform(f"uniform float u_thin_film_ior = {_fmt_f(tf_i)};", "u_thin_film_ior", tf_i)

    if "sheen" in lobes:
        sh_w = float(params.get("sheen_weight", 0.0) or 0.0)
        sh_r = float(params.get("sheen_roughness", 0.5) or 0.5)
        sh_c = linear_to_srgb(params.get("sheen_tint", [1.0, 1.0, 1.0, 1.0]))
        emitter._add_uniform(f"uniform float u_sheen_weight = {_fmt_f(sh_w)};", "u_sheen_weight", sh_w)
        emitter._add_uniform(f"uniform float u_sheen_roughness = {_fmt_f(sh_r)};", "u_sheen_roughness", sh_r)
        emitter._add_uniform(f"uniform vec4 u_sheen_tint : source_color = {_fmt_v4(sh_c)};", "u_sheen_tint", sh_c)

    def _channel(key, fallback_expr, want="float"):
        if key in bindings and ir.get("socket_fidelity", {}).get(key) in {"compiled", "native"}:
            expr, etype = emitter.emit_node(bindings[key]["node"], bindings[key]["output"])
            return _as_float(expr, etype) if want == "float" else _as_vec3(expr, etype)
        return fallback_expr

    albedo_e = _channel("base_color", "u_base_color.rgb", "vec3")
    rough_e = _channel("roughness", "u_roughness", "float")
    metal_e = _channel("metallic", "u_metallic", "float")
    coat_e = _channel("coat_weight", "u_coat_weight", "float")
    coat_r_e = _channel("coat_roughness", "u_coat_roughness", "float")
    em_col_e = _channel("emission_color", "u_emission_color.rgb", "vec3")
    em_str_e = _channel("emission_strength", "u_emission_strength", "float")
    alpha_e = _channel("alpha", "u_alpha", "float")
    norm_e = _channel("normal", "", "vec3") if "normal" in bindings else ""

    render_modes = ["blend_mix", "depth_draw_opaque", "diffuse_burley", "specular_schlick_ggx"]
    if params.get("geometry_thin_walled"):
        render_modes.append("cull_disabled")
    else:
        render_modes.append("cull_back")

    lines = [
        "// SPDX-License-Identifier: MIT",
        f"// Generated by Angelo Studio Live Link v2 (uid={ir['uid']}, topo={ir['topology_hash']})",
        "shader_type spatial;",
        f"render_mode {', '.join(render_modes)};",
        "",
    ]
    lines.extend(emitter.uniforms)
    for hkey, hsrc in _HELPERS:
        if hkey in emitter.helpers:
            lines.append(hsrc.strip())
            lines.append("")

    lines.append("void fragment() {")
    if pom:
        lines.append("\tmat3 ang_tbn = mat3(TANGENT, BINORMAL, NORMAL);")
        lines.append("\tvec3 ang_view_ts = normalize(transpose(ang_tbn) * VIEW);")
        lines.append("\tvec2 ang_uv = _ang_pom_uv(u_pom_height, UV, ang_view_ts, u_pom_depth, u_pom_steps);")
    else:
        lines.append("\tvec2 ang_uv = UV;")
    lines.extend(emitter.body)
    lines.append(f"\tvec3 ang_albedo = {albedo_e};")
    if "thin_film" in lobes:
        lines.append("\tfloat ang_ndotv = clamp(dot(NORMAL, VIEW), 0.0, 1.0);")
        lines.append("\tvec3 ang_film = _ang_thin_film(ang_ndotv, u_thin_film_thickness, u_thin_film_ior);")
        lines.append("\tang_albedo = mix(ang_albedo, ang_albedo * (0.65 + 0.70 * ang_film), clamp(u_thin_film_thickness / 400.0, 0.0, 1.0));")
    if "sheen" in lobes:
        lines.append("\tfloat ang_sheen_f = pow(1.0 - clamp(dot(NORMAL, VIEW), 0.0, 1.0), mix(4.0, 1.5, clamp(u_sheen_roughness, 0.0, 1.0)));")
        lines.append("\tang_albedo = clamp(ang_albedo + u_sheen_tint.rgb * (u_sheen_weight * 0.35 * ang_sheen_f), vec3(0.0), vec3(1.0));")
    lines.append("\tALBEDO = ang_albedo;")
    lines.append(f"\tROUGHNESS = clamp({rough_e}, 0.0, 1.0);")
    lines.append(f"\tMETALLIC = clamp({metal_e}, 0.0, 1.0);")
    lines.append("\tSPECULAR = clamp(u_specular, 0.0, 1.0);")
    lines.append(f"\tCLEARCOAT = clamp({coat_e}, 0.0, 1.0);")
    lines.append(f"\tCLEARCOAT_ROUGHNESS = clamp({coat_r_e}, 0.0, 1.0);")
    lines.append(f"\tEMISSION = ({em_col_e}) * max({em_str_e}, 0.0);")
    if "subsurface" in lobes:
        lines.append("\tSSS_STRENGTH = clamp(u_sss_strength, 0.0, 1.0);")
    if "anisotropy" in lobes:
        lines.append("\tANISOTROPY = clamp(u_anisotropy, -1.0, 1.0);")
    if norm_e:
        lines.append(f"\tNORMAL_MAP = {norm_e};")
        lines.append("\tNORMAL_MAP_DEPTH = 1.0;")
    if float(params.get("alpha", 1.0)) < 0.999 or "alpha" in bindings:
        lines.append(f"\tALPHA = clamp({alpha_e}, 0.0, 1.0);")
    lines.append("}")
    return {
        "language": "gdshader",
        "material_uid": ir["uid"],
        "material_name": ir["name"],
        "topology_hash": ir["topology_hash"],
        "code": "\n".join(lines) + "\n",
        "uniforms": emitter.uniform_values,
    }
