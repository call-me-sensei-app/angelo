// British greens with sprays and spikes of flowers. Ported from plants/countries/uk-greens.js.
#include "plants/directions.hpp"
#include "plants/flowers.hpp"
#include "plants/surfaces.hpp"
#include "table.hpp"

namespace treegen {
namespace {

using std::cos, std::max, std::min, std::pow, std::sin, std::sqrt;

struct Greens {
  const Recipe& p;
  const Row& s;
  Surfaces draw;
  Random& random;

  const bool mantle = s.is("form", "mantle");
  const bool spinach = s.is("form", "goosefoot"), mint = s.is("form", "stachys"), arrow = s.is("form", "blitum");
  const bool dry = p.variant == "dry", buds = p.variant == "buds" || p.variant == "young";
  const double fade = dry ? 0.94 : p.variant == "faded" ? 0.5 : p.variant == "ripe" ? 0.26 : 0;
  const Colour leaf = Colour(p.leaf).lerp(Colour("#a67d46"), fade);
  const Colour tips = Colour(p.tips).lerp(Colour("#d6af74"), fade);
  const Colour core = Colour(s.text("core")).lerp(tips, fade);
  const double scale = p.variant == "sparse" ? 0.5 : p.variant == "peak" ? 1.5 : 1;
  const double r = s.number("size"), length = s.number("bladeLength"), width = s.number("bladeWidth");
  const int florets = int(s.number("count"));

  // Give supporting stems a pixel of coverage on the two-by-two cutout atlas.
  const double min_radius = p.isCloseup() ? 0 : 2.3 * s.number("spread") / (p.resolution - 8);

  void stem(const V3& from, const V3& to, double base, double tip, int sides = 5) {
    draw.tube(from, to, max(base, min_radius), max(tip, min_radius), leaf, sides);
  }

  void foliage(const V3& node, double angle, double size, double flush = 0) {
    const double len = length * size, half = width * size;
    const double reach = mantle ? 0.84 : mint ? 0.19 : 0.46;
    const double lift = mantle ? 0.64 + 0.64 * random() : 0.25;
    const V3 foot = beside(node, angle, len * reach, len * lift);
    stem(node, foot, len * 0.032, len * 0.021);
    Colour colour = leaf * (0.72 + 0.78 * random());
    if (flush > 0 && !dry) colour = colour.lerp(Colour("#d62980"), 0.95 - fade);
    const double pitch = flush > 0 ? 0.8 : random() * 0.73 - 0.46;
    const double rise = max(-0.87 * foot.y, len * (pitch - fade * 0.25));
    if (mantle) {
      // Overlap the flanks of nine folded lobes, leaving a notch at the petiole.
      for (int j = -4; j <= 4; ++j) {
        const double taper = 1 - j * j * 0.017;
        draw.blade(foot, up, ray(angle + j * 0.61), len * taper, half * taper, rise * cos(j * 0.61),
                   -0.06 * len, colour, {.serration = 0.1, .shape = 0.38, .fold = 0.41, .flare = 1.34, .rows = 12});
      }
      return;
    }
    BladeStyle style{.serration = arrow ? 0 : mint ? 0.092 : 0.16,
                     .shape = mint ? 0.67 : 0.55,
                     .flare = mint ? -0.63 : -1.48,
                     .ripple = mint ? 0.14 : 0.072,
                     .rows = mint ? 22 : 14,
                     .phase = angle};
    if (flush > 0) style.tip_colour = colour.lerp(leaf, 1 - flush);
    style.torsion = random() - 0.5;
    draw.blade(foot, up, ray(angle), len, half, rise, len * 0.15, colour, style);
    if (arrow)
      for (int side : {-1, 1})
        draw.blade(foot, up, ray(angle + side * 2.04), half * 1.06, half * 0.58,
                   -0.12 * half, 0.09 * half, colour, {.shape = 0.72});
  }

  void flowerSpray(const V3& node, double angle, int index) {
    const double lift = 0.021 + 0.033 * random() + index * 0.014;
    const V3 head = beside(node, angle + index * turn, 0.019 * index, lift);
    stem(node, head, 0.004, 0.002);
    for (int k = 0; k < 10; ++k) {
      const double azimuth = angle + k * turn, reach = r * sqrt(k);
      const double jitter = random();
      const V3 point = beside(head, azimuth, reach, 0.023 - reach * 0.4 + 0.008 * jitter);
      draw.tube(head, point, 0.0014, 0.0009, leaf, 4);
      const bool closed = buds || dry || k < 3;
      const double radius = r * (closed ? 0.41 : 0.23);
      draw.bead(point, up, radius, radius * 1.1, closed ? leaf : core, 5, 2);
      if (closed) continue;
      for (int m = 0; m < florets; ++m)
        draw.blade(point, up, ray(angle + k + m * PI / 2), r, r * 0.43, r * 0.65, -0.08 * r,
                   tips, {.panel = 1, .shape = 0.72, .flare = -0.5,
                          .rows = 3, .cols = 2});
    }
  }

  void spike(const V3& base, const V3& end, double angle) {
    stem(base, end, 0.0036, 0.0016);
    for (int j = 0; j < florets; ++j) {
      const double t = double(j) / (florets - 1);
      V3 node = base.lerp(end, mint ? 1 - pow(1 - t, 1.5) : t);
      const double size = r * (0.87 + 0.29 * random()) * (1 - t * 0.44);
      // Short lateral branches on Blitum, a spreading panicle on tree spinach.
      if (!mint && t < 0.67) {
        const V3 branch = beside(node, angle + j * turn, size * (spinach ? 6 : 0.97), size * (spinach ? 6 : 1.28));
        draw.tube(node, branch, size * 0.25, size * 0.14, leaf, 4);
        node = branch;
      }
      for (int k = 0; k < (mint ? 6 : 4); ++k) {
        const V3 dir = ray(angle + j * turn + k * PI / (mint ? 3 : 2));
        const V3 point = node + dir * (size * 0.83) + up * (size * 0.46);
        const bool closed = buds || dry || (mint && j == florets - 1);
        if (mint)
          draw.blade(node, up, dir, size * 1.2, size * 0.32, size * 0.19, 0, leaf, {.rows = 3, .cols = 2});
        draw.bead(point, dir, size * 0.59, size, closed ? leaf : tips, 6, 3);
        if (closed) continue;
        if (mint) {
          draw.blade(point, up, dir, size * 1.24, size * 0.51, -size * 0.48, size * 0.25, core,
                     {.panel = 1, .notch = 0.15, .flare = 1, .rows = 5});
          draw.blade(point, up, dir, size * 0.82, size * 0.39, size * 0.74, size * 0.28, tips,
                     {.panel = 1, .rows = 4});
        } else {
          draw.bead(point + dir * (size * 0.68), up, size * 0.43, size * 0.52, core, 5, 2);
        }
      }
    }
  }

  void grow() {
    const int count = p.density ? max(1, int(rounded(s.number("stems") * p.density * scale))) : 0;
    const double phase = random() * 2 * PI;
    const double lean = p.lean + (p.variant == "windswept" ? min(0.18, p.spread * 0.28) : 0);
    const double top = mantle ? 1 : spinach ? 0.86 : mint ? 0.81 : 0.76;
    const double radius = mantle ? 0.009 : 0.006;
    // A single tree spinach stem thins by dropping side shoots.
    const int nodes = spinach ? max(4, int(rounded(15 * min(1.0, scale * p.density)))) : mantle ? 5 : 8;
    for (int i = 0; i < count; ++i) {
      const double angle = phase + turn * i, spread = p.spread * sqrt(double(i) / count);
      const V3 base = ray(angle, spread * 0.21);
      const double height = s.number("stature") * (1 - (i ? random() * 0.25 : 0));
      V3 end = beside(base, angle, spread * 0.32, height);
      end.x += height * lean;
      const double bow = (random() - 0.5) * p.variation * 0.128;
      const V3 bend = ray(angle + PI / 2, bow);
      const auto point = [&](double t) { return base.lerp(end, t) + bend * sin(PI * t); };
      for (int j = 0; j < 6; ++j)
        stem(point(top * j / 6), point(top * (j + 1) / 6), radius * (1 - j * 0.07),
             radius * (1 - (j + 1) * 0.07), mint ? 4 : 6);
      for (int j = 0; j < nodes; ++j) {
        const double t = (j + random() * 0.5) / nodes;
        const V3 node = point(0.064 + (mantle ? 0.91 * square(t) : top * 0.91 * t));
        const double azimuth = angle + j * (mint ? PI / 2 : turn) + random() * 0.17;
        const double size = (1.16 - (mantle || mint ? 0.95 : 0.62) * t) * (0.92 + 0.15 * random());
        foliage(node, azimuth, size);
        if (mint) foliage(node, azimuth + PI, size);
        if (spinach) {
          const V3 tip = beside(node, azimuth, p.spread * (0.55 - 0.375 * t), 0.24 - 0.13 * t);
          stem(node, tip, 0.0026, 0.0016);
          // The innermost leaves of every shoot are magenta. The next one keeps only a magenta base below a green tip,
          // so that no whole leaf takes the brown between both colours.
          constexpr double flushes[] = {0, 0, 0, 0, 0, 0.2, 0.9, 1};
          for (int k = 1; k <= 8; ++k)
            foliage(node.lerp(tip, min(1.0, k / 6.0)), azimuth + turn * k, size * (0.95 - 0.073 * k), flushes[k - 1]);
          if (t > 0.57) spike(tip, beside(tip, azimuth, 0.014, 0.064), azimuth);
        }
      }
      if (mantle) {
        for (int j = 0; j < 6; ++j) flowerSpray(point(1 - j * 0.042), angle, j);
      } else {
        spike(point(top), end, angle);
      }
    }
  }
};

}  // namespace

void drawUkGreens(const Recipe& p, const Row& s, Sink& sink, Random& random, bool) {
  Greens{p, s, Surfaces(sink, p), random}.grow();
}

}  // namespace treegen
