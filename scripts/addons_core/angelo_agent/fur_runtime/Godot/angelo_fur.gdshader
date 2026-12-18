// SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
// SPDX-License-Identifier: MIT
shader_type spatial;
render_mode cull_back, ambient_light_disabled, specular_disabled;

uniform sampler2D coat_texture : source_color, filter_linear_mipmap, repeat_enable;
uniform float fraction = 0.5;
uniform float depth = 0.087;
uniform vec2 sweep = vec2(0.0, -0.48);
uniform float density = 28.0;

void vertex() {
    vec3 lean = TANGENT * sweep.x + BINORMAL * sweep.y;
    float t = fract(abs(sweep.x) > abs(sweep.y) ? UV.x : UV.y);
    float weight = smoothstep(0.0, 0.16, min(t, 1.0 - t));
    VERTEX += depth * fraction * (NORMAL * mix(0.55, 1.0, weight) + lean * weight * fraction);
}

float hash(float x) {
    float p = fract(x * 0.1031);
    p *= p + 33.33;
    return fract(p * (p + p));
}

void fragment() {
    vec2 st = abs(sweep.x) > abs(sweep.y) ? UV.yx : UV;
    float flow = abs(sweep.x) > abs(sweep.y) ? sweep.x : sweep.y;
    float facing = abs(dot(NORMAL, VIEW));
    // Only shape the rim. Each shell fills the interior of the one above it.
    float progress = fraction - facing * facing * 3.15;
    vec3 coat = texture(coat_texture, UV).rgb;
    if (progress > 0.0) {
        float t = fract(st.y);
        // When looking down a lock the length axis is foreshortened. Fan out across it.
        vec3 axis = abs(sweep.x) > abs(sweep.y) ? TANGENT : BINORMAL;
        float side = 1.0 - smoothstep(0.48, 0.88, abs(dot(axis, VIEW)));
        float cap = side * smoothstep(0.05, 0.17, min(t, 1.0 - t));
        // Lean broad tufts along the flow and split each into finer points.
        float y = st.y * density - clamp(flow * 3.0, -1.8, 1.8) * progress;
        y += 0.41 * sin(y * 1.45);
        float peak = 0.55 + hash(floor(y)) * 0.58;
        float tooth = 1.0 - abs(fract(y) * 2.0 - 1.0);
        float split = abs(fract(y * 5.0) * 2.0 - 1.0);
        float height = 0.32 + (peak - 0.32) * tooth - 0.20 * split;
        // Rotate the pattern at UV poles to avoid detached concentric rings.
        float fan = abs(fract(st.x * 38.0) * 2.0 - 1.0);
        height = mix(1.04 - fan * 0.59, height, cap);
        if (progress > height) { discard; }
    }
    ALBEDO = coat * (0.94 + 0.08 * fraction);
    EMISSION = ALBEDO * vec3(0.31, 0.23, 0.51);
}

void light() {
    float band = smoothstep(0.38, 0.49, dot(NORMAL, LIGHT));
    DIFFUSE_LIGHT += LIGHT_COLOR * ATTENUATION * (0.04 + 0.61 * band) / PI;
}
