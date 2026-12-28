#include "native_leaf.hpp"

namespace treegen {

using std::abs, std::cos, std::max, std::min, std::pow, std::sin;

namespace {

constexpr struct {
  std::string_view species;
  NativeLeaf leaf;
} leaves[] = {
    {"Sassafras", {.is_trinerved = true, .pairs = 6, .petiole = 0.16, .rough = 0.57, .width = 0.42}},
    {"Staghorn Sumac", {.pairs = 10, .leaflets = 17, .teeth = 21, .petiole = 0.14, .rough = 0.74, .width = 0.23}},
    {"American Beech", {.is_round = true, .pairs = 11, .teeth = 11, .petiole = 0.1, .rough = 0.52, .width = 0.29}},
};

struct Texel {
  double alpha, rib = 0, vein = 0;
};

// Lengths are shares of the length of the card. `edge` is the distance from the margin, negative outside. That
// makes soft edges finer than a texel, before the smaller pictures are made.
Texel leafAt(const NativeLeaf& s, int tile, double x, double y, double pixel) {
  const double a = abs(x), root = s.petiole;
  double v = (y - root) / (1 - root), u = a, edge = -1, rib = 0, vein = 0;
  if (s.leaflets) {
    const double last = (s.leaflets - 1) / 2 - 1, interval = 0.66 / last;
    const double k = rounded((y - root - 0.27 * a) / interval);
    const double z = y - root - min(last, max(0.0, k)) * interval;
    v = (a - 0.021) / (0.47 - 0.095 * square(k / last));
    u = abs(z - 0.27 * a) / 0.043;
    if (y > 0.8 && a < 0.087) {
      v = (y - 0.8) / 0.18;
      u = a / 0.09;
    }
    edge = y <= 0.815 ? 0.012 - a : -1;
    if (a < 0.035) edge = max(edge, 0.007 - abs(z - 0.27 * a));
    rib = clamp(1 - a / 0.019);
  } else if (y <= root + 0.02) {
    edge = 0.012 - a;
    rib = clamp(1 - a / 0.018);
  }
  if (v >= 0 && v <= 1) {
    const double wave = sin(PI * v), tooth = s.teeth ? (std::fmod(v * s.teeth, 1) - 0.5) * 0.16 : 0;
    double width = (s.is_trinerved ? 0.65 : 0.88) * pow(wave, s.is_round ? 0.63 : 0.84) *
                       (1 + (s.is_trinerved ? 0.52 : -0.25) * (v - 0.5)) +
                   tooth * wave;
    if (s.is_trinerved && (tile == 2 || (tile == 1 && x > 0))) {
      // The outer lobes grow from two low forks, not from the tip in the middle.
      width *= 0.69;
      const double h = abs(v - 0.17 - 0.56 * a);
      edge = max(edge, (0.159 * pow(sin(PI * clamp((a - 0.08) / 0.85)), 0.42) - h) * 0.86);
      vein = clamp(1 - h / 0.016);
    }
    edge = max(edge, min({width - u, v * 4, (1 - v) * 4}) * (s.leaflets ? 0.043 : 0.8));
    rib = max(rib, clamp(1 - u / (0.022 * (1 - 0.7 * v) + pixel)));
    const double f = u / max(0.01, width);
    const double along = v + 0.17 * (1 - (s.teeth == s.pairs ? f : u));
    const double line = abs(sin(PI * (along * s.pairs - (s.teeth ? 0.98 : 0))));
    vein = max(vein, clamp(1 - line / 0.33) * 0.62 * (1 - 0.35 * f));
  }
  return {clamp(0.5 + edge / pixel), rib, vein};
}

}  // namespace

const NativeLeaf* nativeLeaf(const Recipe& recipe) {
  if (!recipe.isCloseup() || !recipe.asset.empty()) return nullptr;
  for (const auto& [species, leaf] : leaves)
    if (species == recipe.species) return &leaf;
  return nullptr;
}

void paintLeafPanels(Canvas& canvas, const NativeLeaf& leaf, const Colour& tint) {
  const int n = canvas.n, size = n / 2;
  NativeLeaf leaflet = leaf;  // the second quarter holds a single one
  leaflet.leaflets = 0;
  leaflet.petiole = 0.055;
  const Colour colour(255 * tint.r * 1.16, 255 * tint.g, 255 * tint.b);
  for (int tile = 0; tile < (leaf.is_trinerved ? 3 : 2); tile++) {
    const NativeLeaf& panel = leaf.leaflets && tile == 1 ? leaflet : leaf;
    const int left = tile % 2 * size, low = tile / 2 * size;
    for (int j = 0; j < size; j++)
      for (int i = 0; i < size; i++) {
        const double x = ((i + 0.5) / size - 0.5) * 2, y = (j + 0.5) / size;
        const auto [alpha, rib, vein] = leafAt(panel, tile, x, y, 2.0 / size);
        const size_t k = size_t(low + j) * size_t(n) + size_t(left + i), texel = 4 * k;
        const double grain = 0.035 * sin(i * 93 + j * 17) * cos(j * 33 + i * 11);
        const double light = 0.94 + 0.075 * y + 0.04 * cos(6 * x) + grain + 0.49 * vein + 0.64 * rib;
        for (int c = 0; c < 3; c++) canvas.albedo[texel + size_t(c)] = toByte(colour[c] * light);
        canvas.albedo[texel + 3] = toByte(255 * alpha);
        canvas.orm[texel] = canvas.orm[texel + 3] = 255;
        canvas.orm[texel + 1] = toByte(255 * (leaf.rough + grain));
        canvas.orm[texel + 2] = 0;
        canvas.height[k] = float(0.08 * vein + 0.19 * rib + grain * 0.3);
      }
  }
}

void addFoldedLeaf(Sink& sink, const V3& base, const V3& direction, const V3& side,
                   double length, double width, const Colour& colour, int tile) {
  constexpr int rows = 10, cols = 4;
  const V3 face = side.cross(direction).normalized();
  for (int j = 0; j <= rows; j++)
    for (int i = 0; i <= cols; i++) {
      const double v = double(j) / rows, u = double(i) / cols, x = 2 * u - 1;
      const double lift = width * 0.19 * abs(x) + length * 0.068 * sin(PI * v);
      const V3 place = base + direction * (length * v) + side * (x * width) + face * lift;
      const V3 normal = face + side * (x < 0 ? 0.21 : x > 0 ? -0.21 : 0) + direction * (-0.21 * cos(PI * v));
      // The same part of the picture as the card that stands for the leaf from afar.
      sink.vertex(place, normal.normalized(), (tile % 2 + 0.005 + 0.99 * u) / 2, (tile / 2 + 0.005 + 0.99 * v) / 2, colour);
      const uint32_t k = sink.count - 1;
      if (i && j) sink.quad(k - cols - 2, k - cols - 1, k, k - 1);
    }
}

void addCompoundLeaf(Surfaces& brush, const NativeLeaf& leaf, const V3& base, const V3& direction, const V3& side,
                     double length, const Colour& green, const Colour& tint) {
  const V3 end = base + direction * (0.8 * length);
  brush.tube(base, end, length * 0.006, length * 0.003, green * 1.32, 6);
  const int pairs = (leaf.leaflets - 1) / 2;
  for (int j = 0; j < pairs; j++) {
    const double t = double(j) / (pairs - 1), sweep = 0.54 + 0.3 * t;
    const V3 point = base + direction * (length * (leaf.petiole + 0.66 * t));
    for (const double sign : {-1.0, 1.0}) {
      const V3 ray = (side * sign + direction * sweep).normalized(),
               across = (direction * -sign + side * sweep).normalized();
      addFoldedLeaf(brush.sink(), point, ray, across, length * (0.255 - 0.048 * t * t), length * 0.043, tint, 1);
    }
  }
  addFoldedLeaf(brush.sink(), end, direction, side, length * 0.2, length * 0.036, tint, 1);
}

}  // namespace treegen
