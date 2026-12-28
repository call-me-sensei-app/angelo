#include "plants/leaf_veins.hpp"

namespace treegen {

using std::abs, std::cos, std::max, std::min, std::pow, std::sin;

namespace {

struct Spot {
  double reach, rib, vein;  // how far inside of the leaf it is, less than zero outside, and how much is vein
};

// Five lobes with deep gaps between them.
Spot palmate(double x, double y) {
  constexpr double step = 1.12;
  const double z = y - 0.37, r = std::hypot(x * 0.61, z), angle = std::atan2(x * 0.61, z);
  const double lobe = abs(rounded(angle / step)), f = abs(angle / step - rounded(angle / step)) * 2;
  if (lobe > 2.5) return {-1, 0, clamp(1 - abs(sin(32 * r - 2 * f)) * 5) * 0.42};
  const double radius =
      (0.55 - 0.05 * lobe) * (1 - 0.65 * pow(f, 2.4) + 0.057 * cos(5 * PI * f) + 0.032 * cos(13 * PI * f));
  return {radius - r, clamp(1 - r * sin(f * step / 2) / 0.019), clamp(1 - abs(sin(32 * r - 2 * f)) * 5) * 0.42};
}

// A broad leaf on a short stalk. Its veins meet in a loop before they reach the rim.
Spot looped(double x, double y, double pixel) {
  constexpr double stalk = 0.09;
  const double a = abs(x), v = (y - stalk) / (1 - stalk);
  Spot spot{-1, 0, 0};
  if (y <= stalk + 0.02) spot = {0.012 - a, clamp(1 - a / 0.018), 0};
  if (v < 0 || v > 1) return spot;
  const double width = 0.94 * pow(sin(PI * v), 0.39) * (1 + 0.03 * (v - 0.5));
  spot.reach = max(spot.reach, min({width - a, v * 4, (1 - v) * 4}) * 0.8);
  spot.rib = max(spot.rib, clamp(1 - a / (0.036 * (1 - 0.7 * v) + pixel)));
  const double f = a / max(0.01, width), along = v - 0.045 * f - 0.06 * pow(f, 5);
  spot.vein = clamp(1 - abs(sin(PI * along * 13)) / 0.33) * 0.75 * (1 - 0.35 * f);
  spot.vein = max(spot.vein, 0.42 * clamp(1 - abs(f - 0.936) / 0.028));
  return spot;
}

}  // namespace

const LeafVeins* leafVeins(const Recipe& recipe) {
  static constexpr LeafVeins milkweed{false, 0.93}, geranium{true, 0.8};
  if (!recipe.isCloseup()) return nullptr;
  return recipe.species == "Common Milkweed" ? &milkweed : recipe.species == "Wild Geranium" ? &geranium : nullptr;
}

void paintLeafVeins(Canvas& canvas, const LeafVeins& veins) {
  const int n = canvas.n, size = n / 4;
  const double pixel = 2.0 / size;
  for (int j = 0; j < size; j++) {
    const double y = (j + 0.5) / size;
    if (y < 0.1) continue;
    for (int i = 0; i < size; i++) {
      const double x = ((i + 0.5) / size - 0.5) * 2, v = (y - 0.12) / 0.86;
      const Spot spot = veins.is_palmate ? palmate(x, v) : looped(x, v, pixel);
      const double grain = 0.035 * sin(i * 93.0 + j * 17.0) * cos(j * 33.0 + i * 11.0);
      const double light =
          0.94 + 0.075 * y + 0.04 * cos(6 * x) + grain + (veins.is_palmate ? 0.49 : 0.28) * spot.vein + 0.64 * spot.rib;
      const size_t k = size_t(n / 2 + j) * size_t(n) + size_t(n / 2 + i);
      uint8_t *albedo = &canvas.albedo[4 * k], *orm = &canvas.orm[4 * k];
      albedo[0] = albedo[1] = albedo[2] = toByte(202 * light);
      albedo[3] = toByte(255 * clamp(0.5 + spot.reach / pixel));
      orm[0] = orm[3] = 255;
      orm[1] = toByte(255 * (veins.roughness + grain));
      orm[2] = 0;
      canvas.height[k] = float(0.08 * spot.vein + 0.19 * spot.rib + grain * 0.3);
    }
  }
}

}  // namespace treegen
