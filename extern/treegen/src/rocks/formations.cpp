#include "rocks/formations.hpp"

namespace treegen {

using std::abs, std::atan2, std::cos, std::exp, std::floor, std::max, std::min, std::pow, std::sin, std::sqrt;

namespace {

double hash(double i) {
  const double s = sin(i * 127.1 + 11.7) * 43758.5453;
  return s - floor(s);
}

}  // namespace

Formation formationOf(std::string_view species) {
  if (species == "Sandstone Cliff Face") return Formation::cliff;
  if (species == "Desert Rock Arch") return Formation::arch;
  if (species == "Calcite Stalagmites") return Formation::stalagmites;
  if (species == "Limestone Stalactites") return Formation::stalactites;
  if (species == "Alpine Scree") return Formation::scree;
  return Formation::none;
}

V3 chart(int face, double u, double v) {
  switch (face) {
    case 0: return {1, v, -u};
    case 1: return {-1, v, u};
    case 2: return {u, 1, -v};
    case 3: return {u, -1, v};
    case 4: return {u, v, 1};
    default: return {-u, v, -1};
  }
}

double beds(double y, double seed) {
  const double q = y * 9 + 0.35 * sin(y * 7 + seed), i = floor(q);
  return mix(hash(i * 3 + seed), hash(i * 3 + 3 + seed), smooth(clamp((q - i - 0.72) * 3.6)));
}

Spot wall(const V3& c, double seed) {
  const double x = c.x * 1.1;
  // Uneven vertical joints between buttresses, narrow against the blocks.
  const double q = x * 3.7 + 0.75 * sin(3.1 * x + seed) + 0.3 * sin(7.3 * x);
  const double i = floor(q), f = q - i;
  const double block = mix(hash(i - 1 + seed), hash(i + seed), clamp(f * 3.2));
  const double gap = exp(-square(min(f, 1 - f) * 9)) * (0.25 + 0.75 * hash(floor(q + 0.5) + 5 + seed));
  // The rim steps down from block to block, more toward the ends.
  const double crest = 1 - 0.2 * block - 0.16 * pow(abs(c.x), 3) - 0.05 * gap;
  const double y = (c.y + 1) / 2 * crest;
  const double bed = beds(y, seed);
  const double front = c.z > 0 ? c.z : c.z * 0.35;
  const double foot = exp(-y * 7);
  const double relief = 0.2 * block + 0.1 * (bed - 0.5) - 0.11 * gap * (1 - 0.4 * foot) + 0.13 * foot - 0.12 * y;
  return {{x * (1 + 0.03 * (bed - 0.5) * pow(abs(c.x), 4)), y,
           front * (0.24 + relief + 0.03 * sin(9 * x + 5 * y) + 0.02 * sin(23 * x - 11 * y))},
          c.z > 0 ? gap : 0};
}

V3 span(const V3& c, double seed) {
  // The angle runs from one abutment over the opening to the other. The square section is rounded, more at the
  // free top than at the ground.
  const double round = 0.62 - 0.22 * pow(c.x, 4), across = c.z * sqrt(1 - round * c.y * c.y * 0.5);
  const double t = c.x * PI / 2, y = (c.y * sqrt(1 - round * c.z * c.z * 0.5) + 1) / 2;
  const double inner =
      (0.6 + 0.05 * sin(2.2 * t + seed) + 0.03 * sin(5 * t + 1.7 * seed)) * (1 - 0.13 * smooth(clamp(abs(t) - 0.75)));
  constexpr double n = 3.4;
  const double outer = (1.02 + 0.09 * sin(1.1 * t + 0.6) + 0.035 * sin(6 * t + seed)) *
                       (1 + 0.16 * smooth(clamp(abs(t) - 0.5))) /
                       pow(pow(abs(sin(t)), n) + pow(abs(cos(t)), n), 1 / n);
  const double r = mix(inner, outer, y);
  const double height = max(0.0, cos(t) * r);
  // Both feet spread into an uneven, buttressed toe.
  const double toe = exp(-height * 6), lump = 0.5 + 0.5 * sin(3.1 * c.y + 4.3 * c.z + 2 * sin(t) + seed);
  const double x = sin(t) * r * (1 + toe * (0.13 * lump * (y > 0.5 ? 1 : -0.6) * abs(2 * y - 1)));
  const double bed = beds(height * 1.05, seed);
  return {x * (1 + 0.05 * (bed - 0.5)), height,
          across * (0.27 + 0.1 * square(sin(t)) + toe * (0.05 + 0.13 * lump)) * (1 + 0.13 * (bed - 0.5)) *
              (1 + 0.1 * sin(3 * x + seed) + 0.05 * sin(9 * x + 6 * height))};
}

V3 drip(const V3& c, double seed, bool hangs) {
  const bool is_cap = c.y >= 1, is_base = c.y <= -1;
  const double edge = is_cap || is_base ? min(1.0, max(abs(c.x), abs(c.z))) : 1;
  const double a = atan2(c.z, c.x);
  const double y = is_cap    ? 0.95 + 0.05 * sqrt(max(0.0, 1 - edge * edge))
                   : is_base ? 0
                             : pow((c.y + 1) / 2, 0.9) * 0.95;
  const double taper = hangs ? 0.1 + 0.62 * pow(1 - y, 1.25) : 0.24 + 0.4 * pow(1 - y, 0.8);
  const double r = (taper + (hangs ? 0.5 : 0.42) * exp(-y * 11)) *
                   (1 + 0.07 * sin(21 * y + seed + 0.6 * sin(2 * a)) + 0.05 * sin(3 * a + 5 * y + seed) +
                    0.03 * sin(7 * a - seed)) *
                   (is_cap ? 1 : 1 - 0.16 * square(clamp((y - 0.86) * 11))) * edge * (is_cap ? 0.84 : 1);
  return {cos(a) * r, y, sin(a) * r};
}

V3 ceiling(const V3& c, double seed) {
  const auto& [x, y, z] = c;
  const double shrink = 1 - 0.07 * sin(5 * atan2(z, x) + seed) - 0.12 * max(0.0, std::hypot(x, z) - 1);
  return {x * shrink, y * (0.5 + 0.14 * sin(4 * x + seed) + 0.12 * sin(5 * z - seed) + 0.06 * sin(11 * x + 9 * z)),
          z * shrink};
}

}  // namespace treegen
