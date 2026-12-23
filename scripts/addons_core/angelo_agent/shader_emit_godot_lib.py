# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: MIT
"""Clean-room MIT GLSL/Godot spatial shader helper snippets for ``shader_emit_godot.py`` (NO_NUMPY_OK)."""

HELPER_HASH = """
vec3 _ang_hash3(vec3 p) {
\tp = fract(p * vec3(0.1031, 0.1030, 0.0973));
\tp += dot(p, p.yxz + 33.33);
\treturn fract((p.xxy + p.yxx) * p.zyx);
}
float _ang_vnoise(vec3 p) {
\tvec3 i = floor(p);
\tvec3 f = fract(p);
\tvec3 u = f * f * (3.0 - 2.0 * f);
\tfloat n000 = _ang_hash3(i + vec3(0.0, 0.0, 0.0)).x;
\tfloat n100 = _ang_hash3(i + vec3(1.0, 0.0, 0.0)).x;
\tfloat n010 = _ang_hash3(i + vec3(0.0, 1.0, 0.0)).x;
\tfloat n110 = _ang_hash3(i + vec3(1.0, 1.0, 0.0)).x;
\tfloat n001 = _ang_hash3(i + vec3(0.0, 0.0, 1.0)).x;
\tfloat n101 = _ang_hash3(i + vec3(1.0, 0.0, 1.0)).x;
\tfloat n011 = _ang_hash3(i + vec3(0.0, 1.0, 1.0)).x;
\tfloat n111 = _ang_hash3(i + vec3(1.0, 1.0, 1.0)).x;
\treturn mix(
\t\tmix(mix(n000, n100, u.x), mix(n010, n110, u.x), u.y),
\t\tmix(mix(n001, n101, u.x), mix(n011, n111, u.x), u.y),
\t\tu.z);
}
"""

HELPER_FBM = """
float _ang_fbm(vec3 p, float scale, float detail, float roughness) {
\tvec3 q = p * scale;
\tfloat sum = 0.0;
\tfloat amp = 0.5;
\tfloat norm = 0.0;
\tint octs = clamp(int(ceil(detail)), 1, 8);
\tfor (int i = 0; i < 8; i++) {
\t\tif (i >= octs) break;
\t\tsum += amp * _ang_vnoise(q);
\t\tnorm += amp;
\t\tq *= 2.02;
\t\tamp *= clamp(roughness, 0.05, 0.95);
\t}
\treturn norm > 0.0 ? sum / norm : 0.5;
}
"""

HELPER_VORONOI = """
vec2 _ang_voronoi(vec3 p, float scale, float randomness) {
\tvec3 q = p * scale;
\tvec3 n = floor(q);
\tvec3 f = fract(q);
\tfloat md = 8.0;
\tfloat cid = 0.0;
\tfor (int z = -1; z <= 1; z++) {
\t\tfor (int y = -1; y <= 1; y++) {
\t\t\tfor (int x = -1; x <= 1; x++) {
\t\t\t\tvec3 g = vec3(float(x), float(y), float(z));
\t\t\t\tvec3 h = _ang_hash3(n + g);
\t\t\t\tvec3 o = mix(vec3(0.5), h, clamp(randomness, 0.0, 1.0));
\t\t\t\tvec3 r = g + o - f;
\t\t\t\tfloat d = dot(r, r);
\t\t\t\tif (d < md) { md = d; cid = h.x; }
\t\t\t}
\t\t}
\t}
\treturn vec2(sqrt(md), cid);
}
"""

HELPER_HSV = """
vec3 _ang_rgb2hsv(vec3 c) {
\tvec4 K = vec4(0.0, -1.0 / 3.0, 2.0 / 3.0, -1.0);
\tvec4 p = mix(vec4(c.bg, K.wz), vec4(c.gb, K.xy), step(c.b, c.g));
\tvec4 q = mix(vec4(p.xyw, c.r), vec4(c.r, p.yzx), step(p.x, c.r));
\tfloat d = q.x - min(q.w, q.y);
\treturn vec3(abs(q.z + (q.w - q.y) / (6.0 * d + 1e-6)), d / (q.x + 1e-6), q.x);
}
vec3 _ang_hsv2rgb(vec3 c) {
\tvec3 p = abs(fract(c.xxx + vec3(1.0, 2.0 / 3.0, 1.0 / 3.0)) * 6.0 - 3.0);
\treturn c.z * mix(vec3(1.0), clamp(p - 1.0, 0.0, 1.0), c.y);
}
"""

HELPER_THIN_FILM = """
vec3 _ang_thin_film(float ndotv, float thickness_nm, float film_ior) {
\tfloat cos_t = sqrt(max(0.0, 1.0 - (1.0 - ndotv * ndotv) / max(film_ior * film_ior, 1.001)));
\tfloat opd = 2.0 * film_ior * thickness_nm * cos_t;
\tvec3 phase = (6.2831853 * opd) / vec3(650.0, 510.0, 475.0);
\treturn clamp(0.5 + 0.5 * cos(phase), vec3(0.0), vec3(1.0));
}
"""

HELPER_POM = """
vec2 _ang_pom_uv(sampler2D hmap, vec2 uv, vec3 view_ts, float depth, int steps) {
\tint n = clamp(steps, 4, 32);
\tfloat layer_depth = 1.0 / float(n);
\tfloat cur_layer = 0.0;
\tvec2 p_dir = (view_ts.xy / max(abs(view_ts.z), 0.15)) * depth;
\tvec2 d_uv = p_dir / float(n);
\tvec2 cur_uv = uv;
\tfloat h = 1.0 - texture(hmap, cur_uv).r;
\tfor (int i = 0; i < 32; i++) {
\t\tif (i >= n || cur_layer >= h) break;
\t\tcur_uv -= d_uv;
\t\th = 1.0 - texture(hmap, cur_uv).r;
\t\tcur_layer += layer_depth;
\t}
\tvec2 prev_uv = cur_uv + d_uv;
\tfloat after_d = h - cur_layer;
\tfloat before_d = (1.0 - texture(hmap, prev_uv).r) - (cur_layer - layer_depth);
\tfloat w = clamp(after_d / max(after_d - before_d, 1e-5), 0.0, 1.0);
\treturn mix(cur_uv, prev_uv, w);
}
"""

HELPERS = (
    ("hash", HELPER_HASH),
    ("fbm", HELPER_FBM),
    ("voronoi", HELPER_VORONOI),
    ("hsv", HELPER_HSV),
    ("thin_film", HELPER_THIN_FILM),
    ("pom", HELPER_POM),
)
