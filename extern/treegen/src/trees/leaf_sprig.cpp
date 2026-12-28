#include "leaf_sprig.hpp"

#include "../bands.hpp"
#include "pictures.hpp"

namespace treegen {

using std::abs, std::cos, std::exp, std::max, std::min, std::pow, std::sin;

namespace {

double noiseAt(double i) {
  const double x = sin(i * 127.1 + 11.7) * 43758.5453;
  return x - std::floor(x);
}

}  // namespace

double SprigLeaf::bend(int index, double t) const {
  return length * 0.035 * (noiseAt(index * 11 + 2) - 0.5) * 2 * sin(PI * t);
}

double sprigWidth(const Sprig& sprig, double t) {
  const double s = (t - sprig.stalk) / (1 - sprig.stalk);
  return s <= 0 || s >= 1 ? 0 : pow(sin(PI * pow(s, sprig.belly)), sprig.round);
}

// --- Where the blades sit ---------------------------------------------------------

std::vector<SprigLeaf> sprigLeaves(const Sprig& sprig, int tile) {
  tile %= 2;
  const auto& [first, last, length, half, angle] =
      std::tie(sprig.first, sprig.last, sprig.length, sprig.half, sprig.angle);
  std::vector<SprigLeaf> leaves;
  if (sprig.form == "single") return {{0, 0, length, half, 0}};
  if (sprig.form == "pinnate") {
    for (int i = 0; i < sprig.pairs; i++)
      for (const int side : {-1, 1}) {
        const double t = sprig.pairs > 1 ? double(i) / (sprig.pairs - 1) : 0;
        const double size =
            (0.86 + 0.14 * sin(PI * (0.25 + 0.6 * t))) * (0.95 + 0.1 * noiseAt(i * 2 + side + 9 * tile));
        leaves.push_back({first + (last - first) * t + 0.012 * side, side * (angle - 0.2 * t), length * size,
                          half * size, 0.16 * (noiseAt(i + side * 3 + tile) - 0.5)});
      }
    leaves.push_back({last + 0.02, tile ? 0.05 : -0.05, min(0.965 - last, length * 1.12), half * 1.1, 0});
    return leaves;
  }
  for (int i = 0; i < sprig.count; i++) {
    const double t = double(i) / (sprig.count - 1);
    const int side = (i + tile) % 2 ? 1 : -1;
    if (sprig.form == "tuft") {
      // Crowded at the tip of the shoot. The lowest spread the furthest.
      const double size = (1 - 0.3 * t) * (0.92 + 0.16 * noiseAt(i + 17 * tile));
      const double lean = side * angle * (1 - 0.93 * t) + 0.12 * (noiseAt(i * 3 + tile) - 0.5);
      leaves.push_back({first + (last - first) * t, lean, length * size, half * (0.5 + 0.5 * size),
                        2.2 * (noiseAt(i * 5 + tile) - 0.5)});
    } else if (sprig.form == "twig") {
      const double size = (1 - 0.16 * t) * (0.86 + 0.24 * noiseAt(i * 7 + tile));
      const double lean =
          i == sprig.count - 1 ? 0.12 * side : side * (angle - 0.32 * t) * (0.86 + 0.3 * noiseAt(i + 5 * tile));
      leaves.push_back({first + (last - first) * t, lean, length * size, half * size,
                        1.1 * (noiseAt(i * 5 + 3 * tile) - 0.5)});
    } else {  // palmate
      const double f = 2 * t - 1 + (tile ? 0.05 : -0.05);
      const double size = (1 - 0.36 * f * f) * (0.95 + 0.1 * noiseAt(i + 3 * tile));
      leaves.push_back({sprig.hub, f * angle, length * size, half * (0.45 + 0.55 * size), 0});
    }
  }
  return leaves;
}

// --- Picture ----------------------------------------------------------------------

// Fills all four quarters. Flowers take the upper two afterwards.
void paintSprigs(Canvas& canvas, const Recipe& p, const Sprig& sprig) {
  const int n = canvas.n, size = n / 2;
  const double texel = 1.0 / size, roughness = p.leaf_roughness.value_or(0.55);
  const bool has_wood = !sprig.twig.empty();
  const Colour wood = has_wood ? Colour(sprig.twig).toSrgb() : Colour(), tint = Colour(p.leaf).toSrgb(),
               tip = Colour(p.tips).toSrgb();
  for (int tile = 0; tile < 4; tile++) {
    const std::vector<SprigLeaf> leaves = sprigLeaves(sprig, tile);
    inBands(0, size, [&](int from, int to) {
      for (int j = from; j < to; j++)
        for (int i = 0; i < size; i++) {
          const double x = ((i + 0.5) / size - 0.5) / 0.495 * sprig.width, y = ((j + 0.5) / size - 0.005) / 0.99;
          double alpha = 0, light = 1, deep = 0, pale = 0, woody = 0;
          const double stem = sprig.twig_width * (1 - 0.45 * clamp(y / sprig.twig_end));
          if (y < sprig.twig_end && y > 0) {
            alpha = woody = clamp(0.5 + (stem - abs(x)) / texel);
            pale = has_wood ? 0 : 0.35;
            light = 1 - 0.35 * square(abs(x) / stem);
          }
          for (int k = 0; k < int(leaves.size()); k++) {
            const SprigLeaf& leaf = leaves[size_t(k)];
            const double dy = y - leaf.y, s = sin(leaf.angle), c = cos(leaf.angle), t = (x * s + dy * c) / leaf.length;
            if (t < 0 || t > 1) continue;
            const double off = x * c - dy * s - leaf.bend(k, t), a = abs(off);
            const int side = off < 0 ? -1 : 1;
            double edge = leaf.half * sprigWidth(sprig, t);
            if (sprig.teeth) edge *= 1 - sprig.tooth * (1 - std::fmod(sprig.teeth * t + 0.3 * side + 1, 1));
            const double petiole = t < sprig.stalk + 0.03 ? 0.006 : 0;
            const double cover = clamp(0.5 + (max(edge, petiole) - a) / texel);
            if (!cover) continue;
            if (cover > alpha * 0.5) {
              const double f = a / max(0.004, edge);
              const double main = exp(-a / (0.0045 * sprig.midrib * (1.15 - 0.7 * t)));
              const double q = (t - 0.24 * f * (leaf.half / leaf.length) * 2.4) * sprig.ribs;
              const double vein = exp(-abs(q - rounded(q)) * 15) * (1 - 0.55 * f) * sprig.veins;
              // A wavy margin turns towards the light and away from it.
              const double ripple = sprig.wave * f * f * f * sin(2 * PI * sprig.waves * t + side * 1.3 + k);
              const double own = 0.95 + 0.13 * noiseAt(k + 31 * tile) + 0.05 * sin(7 * t + 5 * off / leaf.half);
              light = own * (1 + 0.16 * ripple) * (1 + 0.12 * vein) *
                      (0.8 + 0.2 * clamp(cover * (edge - a) / texel / 2.5));
              pale = min(1.0, 0.72 * main * sprig.midrib + 0.1 * vein);
              deep = 0.09 * vein + 0.16 * main + 0.03 * ripple;
              woody *= 1 - cover;
            }
            alpha = max(alpha, cover);
          }
          // Air along all edges keeps the neighbours in the picture out of sight.
          if (i < 1 || j < 1 || i > size - 2 || j > size - 2) alpha = 0;
          const size_t at = size_t(tile / 2 * size + j) * n + size_t(tile % 2 * size + i);
          const double grain = 0.02 * (noiseAt(i * 1.37 + j * 57.31) - 0.5);
          const Colour colour = has_wood && woody > 0.5 ? wood : tint.lerp(tip, 0.16 + 0.75 * pale);
          uint8_t *albedo = &canvas.albedo[4 * at], *orm = &canvas.orm[4 * at];
          for (int c = 0; c < 3; c++) albedo[c] = toByte(255 * colour[c] * (light + grain));
          albedo[3] = toByte(255 * alpha);
          orm[0] = orm[3] = 255;
          orm[1] = toByte(255 * clamp((woody > 0.5 ? 0.7 : roughness) + grain + 0.1 * pale));
          orm[2] = 0;
          canvas.height[at] = float(deep + 0.2 * grain);
        }
    });
  }
}

}  // namespace treegen
