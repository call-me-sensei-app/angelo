#include "nature/turned.hpp"

namespace treegen {

using std::abs, std::cos, std::max, std::min, std::pow, std::sin, std::sqrt;

void addVessel(Brush& b, const V3& foot, const Profile& profile, double wall, const VesselStyle& style) {
  for (const bool is_inner : {false, true})
    b.patch(style.rows / 2, style.cols, is_inner ? style.inner_tile.value_or(style.tile) : style.tile,
            [&](double u, double t) -> Brush::Dot {
              const double a = (is_inner ? u : 1 - u) * tau, k = sin(PI / 2 * t);
              const auto [r, y] = profile(k, a);
              const auto [r0, y0] = profile(max(0.0, k - 0.02), a);
              const auto [r1, y1] = profile(min(1.0, k + 0.02), a);
              const double size = std::hypot(r1 - r0, y1 - y0), length = size > 0 ? size : 1;
              const double thick = wall * (is_inner ? 1 : -1) * 0.5 * sqrt(min(1.0, (1 - k) / 0.05));
              const double radius = max(0.0005, r - thick * (y1 - y0) / length);
              V3 place = foot + polar(a) * radius + upward * (y + thick * (r1 - r0) / length);
              if (style.warp) style.warp(place, k, a, radius);
              return {style.place ? style.place(place) : place, style.paint(k, a, is_inner)};
            }, true);
}

void addDeadwood(Brush& b, const V3& from, const V3& to, double radius, const DeadwoodStyle& style) {
  const double length = (to - from).length(), seed = b.phase;
  const V3 axis = (to - from).normalized();
  const V3 side = (abs(axis.y) > 0.9 ? V3{1, 0, 0} : upward).cross(axis).normalized(), other = axis.cross(side);
  const Colour wood("#b8976a");
  const auto ring = [&](double a, double t, double s) {
    const double r =
        radius * s * (1 + 0.05 * sin(3 * a + seed) + 0.025 * sin(7 * a + 3 * t) + 0.03 * sin(5 * t + 2 * a));
    const double torn = !style.is_foot ? 0.3 * sin(2 * a + seed) + 0.2 * sin(5 * a) + 0.14 * sin(9 * a + seed)
                        : t < 0.5      ? 0
                                       : 0.62 * sin(a + seed) + 0.16 * sin(3 * a - seed) + 0.1 * sin(5 * a);
    return from + axis * (length * t + style.broken * radius * torn * s * (2 * t - 1) * pow(abs(2 * t - 1), 5)) +
           side * (cos(a) * r) + other * (sin(a) * r);
  };
  const int cols = b.close ? 44 : 26;
  b.patch(b.close ? 16 : 9, cols, 1, [&](double u, double t) -> Brush::Dot {
    return {ring(u * tau, t, 1), style.bark * (0.92 + 0.14 * sin(3 * u * tau + 4 * t))};
  }, true);
  for (const int end : {0, 1})
    b.patch(3, cols, 0, [&](double u, double t) -> Brush::Dot {
      return {ring((end ? 1 - u : u) * tau, end, 0.01 + 0.99 * t),
              wood.lerp(style.bark, pow(t, 6)) * (0.8 + 0.12 * cos(9 * t))};
    }, true);
}

void addBracket(Brush& b, const V3& root, double facing, double size, const BracketStyle& style) {
  const double wave = style.wave, waves = style.waves, phase = style.phase;
  const auto level = [&](double k, double x) {
    return style.lift * k - style.droop * k * k * k + wave * 1.3 * sin(waves * x + phase) * pow(k, 4) -
           style.neck * pow(1 - k, 2.4);
  };
  for (const int face : {1, -1})
    b.patch(face > 0 ? style.rows : max(4, int(rounded(style.rows * 0.6))), style.cols,
            face > 0 ? style.top_tile : style.under_tile, [&](double u, double t) -> Brush::Dot {
              const double x = (u - 0.5) * (PI * 0.98) * face, k = sin(PI / 2 * t);
              const double outline = pow(max(0.0001, cos(x)), style.round) *
                                     (1 + wave * sin(waves * x + phase) + wave * 0.4 * sin(waves * 1.9 * x - phase));
              V3 place = root + polar(facing + x) * (size * (0.02 + k * outline));
              // The thin ends turn into the wood and the flesh is thicker toward it.
              place.y += size * (level(k, x) + style.tilt * sin(x) * k +
                                 face * style.thick * cos(PI / 2 * t) * (0.55 + 0.45 * cos(x)));
              return {place, face > 0 ? style.top(k, x) : style.under(k, x)};
            });
}

namespace {

// Tiered rosettes along both flanks of a fallen branch.
void shelves(Brush& b) {
  const double r = 0.26, half = 0.92;
  const Colour& base = b.base;
  addDeadwood(b, {-half, r, 0.05}, {half, r * 0.94, -0.05}, r, {.broken = 0.4});
  for (int i = 0; i < b.count * 3; i++) {
    const bool is_front = i % 3 != 2;
    const double high = 0.02 + 0.92 * std::fmod(i * 0.618, 1), lean = high * 1.12;
    const double x = half * 0.88 * (2 * ((i + 0.5) / (b.count * 3)) - 1) + 0.07 * b.random();
    const double size = b.width * (0.34 + 0.24 * b.rng()) * (1 - 0.25 * high);
    const double facing = (is_front ? PI / 2 : -PI / 2) + 0.35 * b.random();
    const V3 root{x, r + r * 0.9 * sin(lean), (is_front ? 1 : -1) * r * 0.88 * cos(lean)};
    const Colour tint = b.varied(b.accent, 0.5), grey = tint.lerp(Colour("#5f6a78"), 0.55 * b.rng());
    addBracket(b, root, facing, size,
               {.thick = 0.055, .round = 0.34, .wave = 0.035, .waves = 6, .lift = 0.12 + 0.2 * b.rng(), .droop = 0.12,
                .rows = b.close ? 9 : 6, .cols = b.close ? 32 : 18, .under_tile = 3,
                .top = [&](double k, double) { return (grey * 1.45).lerp(base, clamp((k - 0.9) * 14)); },
                .under = [&](double k, double) { return base * (0.72 + 0.3 * k); }, .phase = double(i)});
  }
}

}  // namespace

void brackets(Brush& b) {
  if (b.form == "shelf") return shelves(b);
  const bool is_sulphur = b.form == "sulphur";
  const double r = is_sulphur ? 0.23 : 0.2, w = b.width;
  addDeadwood(b, {}, {0.05, 1, 0.02}, r, {.broken = 0.42, .is_foot = true});
  for (int i = 0; i < b.count; i++) {
    // Groups that overlap: each large cap has neighbours tucked beneath its edge.
    const int tier = i / 3, tiers = (b.count + 2) / 3;
    const double a = b.phase + tier * 2.24 + (i % 3 - 1) * (is_sulphur ? 0.62 : 0.85);
    const double y = 0.17 + 0.66 * (tier + 0.36 * (i % 3) + 0.1 * b.rng()) / tiers;
    const double size = (is_sulphur ? w * 0.86 : w * 1.36) * (0.82 + 0.32 * b.rng()) * (i % 3 == 1 ? 1 : 0.82);
    const Colour tint = b.varied(b.accent, 0.3), body = b.varied(b.base, 0.2);
    const double facing = a + 0.15 * b.random();
    BracketStyle style{.thick = 0.085, .round = 0.62, .wave = 0.032, .waves = 4, .lift = 0.42, .droop = 0.34,
                       .neck = 0.18, .rows = b.close ? 16 : 9, .cols = b.close ? 44 : is_sulphur ? 32 : 24};
    style.tilt = 0.09 * b.random();
    style.phase = i * 2.1;
    if (is_sulphur) {
      style.thick = 0.13;
      style.round = 0.42;
      style.wave = 0.06;
      style.waves = 5;
      style.lift = 0.24;
      style.droop = 0.16;
      style.neck = 0;
      style.top = [&](double k, double x) {
        return body.lerp(tint, clamp((k - 0.62) * 2.6 + 0.08 * sin(9 * x))) * (0.86 + 0.24 * k);
      };
      style.under = [&](double k, double) { return tint * (0.78 + 0.24 * k); };
    } else {
      style.top = [&](double k, double) { return tint.lerp(b.base, 0.12 + 0.35 * pow(k, 8)) * (1.02 + 0.12 * k); };
      style.under = [&](double k, double) { return b.base * (0.94 + 0.2 * k); };
    }
    addBracket(b, polar(a, r * 0.8, y), facing, size, style);
  }
}

}  // namespace treegen
