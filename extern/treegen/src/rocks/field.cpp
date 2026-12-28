#include "rocks/field.hpp"

namespace treegen {

using std::abs, std::max, std::min;

V3 project(int face, double u, double v) {
  const double k = 1 / std::sqrt(u * u + v * v + 1);
  switch (face) {
    case 0: return V3{1, v, -u} * k;
    case 1: return V3{-1, v, u} * k;
    case 2: return V3{u, 1, -v} * k;
    case 3: return V3{u, -1, v} * k;
    case 4: return V3{u, v, 1} * k;
    default: return V3{-u, v, -1} * k;
  }
}

StoneField::StoneField(const Recipe& recipe) : recipe_(recipe), data_(65536) {
  Random random(recipe.seed);
  for (float& value : data_) value = float(random() * 2 - 1);
  const std::string &pattern = recipe.pattern, &variant = recipe.variant;
  is_column_ = pattern == "column";
  is_glass_ = pattern == "glass";
  is_slab_ = pattern == "slate" || pattern == "strata" || pattern == "schist" || pattern == "iron";
  const bool is_fractured = variant == "fractured", is_worn = variant == "worn", is_polished = variant == "polished";
  round_ = clamp(recipe.roundness + (is_fractured ? -0.42 : is_worn ? 0.34 : is_polished ? 0.56 : 0));
  fracture_ = clamp(recipe.fractures * (is_fractured ? 1.6 : is_worn ? 0.53 : is_polished ? 0.12 : 1) +
                    (is_fractured ? 0.18 : 0));
  // A sheared block is cut by irregular planes. Two broad opposing faces survive in bedded stone, while
  // basalt keeps six sides.
  const double phase = random() * PI * 2;
  const int count = is_column_ ? 6 : is_glass_ ? 7 : 12;
  for (int i = 0; i < count; i++) {
    const double a = phase + i * (is_column_ ? PI / 3 : 2.4);
    const double y = is_column_ ? 0 : (random() - 0.5) * (is_slab_ ? 1.26 : 1.76);
    const double r = std::sqrt(1 - y * y) * (is_column_ ? 1.1 : 0.86 + random() * 0.44);
    planes_.push_back({std::cos(a) * r, y * (is_slab_ ? 1 : 1.19), std::sin(a) * r});
  }
  lean_ = (random() - 0.5) * 0.47;
  tilt_ = (random() - 0.5) * 0.33;
  const double strike = phase + 0.63;
  nx_ = std::cos(strike);
  nz_ = std::sin(strike);
  split_ = random() * 0.84 - 0.42;
  secondary_ = random() * 0.76 - 0.38;
  weather_ = std::pow(1 - round_, 1.2);
  if (is_glass_)
    for (int i = 0; i < 17; i++) {
      const double y = 1 - (2 * i + 1) / 17.0, a = phase + i * 2.4 + 0.5 * random(), r = std::sqrt(1 - y * y);
      const double size = 0.44 + 0.3 * random(), b = a + 1.1 * size;
      scars_.push_back({{std::cos(a) * r, y, std::sin(a) * r},
                        size,
                        {std::cos(b) * r * 1.05, y + 0.6 * size, std::sin(b) * r * 1.05}});
    }
}

double StoneField::noise(double x, double y, double z, double f) const {
  x *= f;
  y *= f;
  z *= f;
  const double i = std::floor(x), j = std::floor(y), k = std::floor(z);
  const int id = int(i + 157 * j + 4751 * k);
  const double a = smooth(x - i), b = smooth(y - j), c = smooth(z - k);
  const auto at = [&](int more) { return double(data_[size_t((id + more) & 65535)]); };
  const double low = mix(mix(at(0), at(1), a), mix(at(157), at(158), a), b);
  const double high = mix(mix(at(4751), at(4752), a), mix(at(4908), at(4909), a), b);
  return mix(low, high, c);
}

StoneField::Sample StoneField::sample(const V3& d) const {
  const auto [x, y, z] = d;
  const std::string& pattern = recipe_.pattern;
  const double top = y + lean_ * x + tilt_ * z;
  double support = is_column_ ? abs(top) : max({top, -y * 1.06, abs(x + 0.16 * y + 0.12 * z), abs(z - 0.16 * x)});
  for (const V3& plane : planes_) support = max(support, d.dot(plane));
  if (is_glass_) support = max({support, 1.22 * abs(x) + 0.72 * y, 1.1 * abs(z) + 0.68 * y});
  // Worn stones retain a little of the original bevel and asymmetric taper.
  const double shape = (1 + round_ * (0.109 * x * z + 0.094 * x * y + lean_ * z * 0.41)) / mix(support, 1, round_ * 0.86);
  const double a = x * shape, b = y * shape, c = z * shape;
  const double macro = noise(a, b, c, 1.54), chip = noise(a, b, c, 4.4), grit = noise(a, b, c, 12.2);
  const double warp = macro * 0.126 + chip * 0.044 + grit * 0.015;
  const double strike = a * nx_ + c * nz_ + b * 0.26 + warp * 1.03 - split_;
  const double cross = c * nx_ - a * nz_ - b * 0.65 + warp * 0.59 - secondary_;
  // Each joint tapers along its strike. Wide shoulders show in the shape, narrow cracks only in the pictures.
  const double joint =
      min({abs(strike), abs(cross) * 1.55 + clamp(0.11 - strike) * 0.36, abs(strike + 0.72 + 0.09 * b) * 1.74});
  const double damage = fracture_ * clamp(0.56 + 0.93 * chip + 0.64 * macro + 0.47 * grit);
  const double cut = damage * square(clamp(1 - joint * 7.4));
  const double crack = damage * clamp(1 - joint * 46);
  const double step = clamp(0.5 - strike * 16) - 0.5;
  const double bed = b + a * (pattern == "schist" ? 0.47 : 0.126) + c * 0.054 +
                     warp * (pattern == "folds" ? 2.85 : is_slab_ ? 0.26 : 0.54) + step * fracture_ * 0.075;
  const double band = noise(0.47, bed, 1.93, pattern == "slate" ? 19 : 7.65);
  const double lip = clamp((-band - 0.18) * 2.85 + grit * 0.24) * recipe_.layers;
  const double pit = clamp((-grit - 0.31) * 2.6) * recipe_.pores;
  const double flake = abs(chip + grit * 0.29) - 0.34;
  const double relief = (macro * (0.055 + weather_ * 0.056) + chip * 0.017 + grit * 0.008 - flake * weather_ * 0.07) *
                        (is_glass_ ? 0.13 : is_column_ ? 0.25 : 1) * (1 - round_ * 0.68);
  // Conchoidal fracture: shallow dishes that meet in thin, sharp ridges.
  double dish = 0, ripple = 0;
  for (const auto& [middle, size, blow] : scars_) {
    const double q = d.distanceTo(middle) / size, depth = size * 0.3 * (1 - q * q);
    if (depth <= dish) continue;
    dish = depth;
    // Ripples spread from a blow at the edge of the dish.
    ripple = std::sin(d.distanceTo(blow) / size * 23) * q * q;
  }
  const double radius = shape * (1 + relief - dish * (1 - round_) +
                                 weather_ * (step * fracture_ * 0.084 - 0.136 * cut - 0.043 * lip - 0.046 * pit));
  return {a, b, c, warp, band, bed, cut, crack, lip, pit, macro, dish, ripple, radius};
}

}  // namespace treegen
