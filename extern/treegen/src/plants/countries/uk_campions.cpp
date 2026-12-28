// Nettle-leaved and clustered bellflowers. Ported from plants/countries/uk-campions.js.
#include "plants/flowers.hpp"

#include "plants/directions.hpp"
#include "plants/surfaces.hpp"
#include "table.hpp"

namespace treegen {
namespace {

using std::abs, std::cos, std::max, std::pow, std::sin, std::sqrt;

struct Campions {
  const Recipe& p;
  const Row& s;
  Surfaces draw;
  Random& random;
  double line;  // Minimum radius to keep narrow pedicels connected on small atlas panels.

  const Frame radial{up};
  const std::string_view form = s.text("form");
  const bool nettle = form == "nettle", cluster = form == "cluster";
  const int lobes = int(s.number("count"));
  const double size = s.number("size");
  const bool buds = p.variant == "buds" || p.variant == "young";
  const bool dry = p.variant == "dry" || p.variant == "ripe";
  const double fade = dry ? 0.92 : p.variant == "faded" ? 0.48 : 0;
  const Colour leaf = Colour(p.leaf).lerp(Colour("#b99b5c"), fade);
  const Colour tips = Colour(p.tips).lerp(Colour("#ebc59e"), fade);
  const Colour core = Colour(s.text("core")).lerp(Colour("#845b31"), fade);
  const Colour stem = leaf.lerp(Colour("#c6c88c"), 0.28);

  double vary(double range = 0.5) { return 1 + (random() - 0.5) * p.variation * range; }

  void stalk(const V3& a, const V3& b, double radius, double end) {
    draw.tube(a, b, max(radius, line), max(end, line), stem, 5);
  }

  void stalk(const V3& a, const V3& b, double radius) { stalk(a, b, radius, radius * 0.72); }

  struct Sample {
    V3 position;
    Colour colour;
  };

  // Custom contours use slightly different insets on the opaque leaf and petal panels.
  // Stitch adjacent rows as they arrive so both are still in the rolling atlas buffer.
  void sheet(int rows, int cols, int panel, const auto& sample) {
    Sink& sink = draw.sink();
    for (int j = 0; j <= rows; ++j) {
      const double t = double(j) / rows;
      for (int i = 0; i <= cols; ++i) {
        const double u = double(i) / cols;
        const auto [position, colour] = sample(u, t, i, j);
        sink.vertex(position * p.height, up, 0.514 + 0.25 * panel + 0.222 * u, 0.514 + 0.222 * t, colour);
        if (i && j) draw.stitch(sink.count - 1, uint32_t(cols));
      }
    }
  }

  void foliage(const V3& base, double angle, double scale, double rise) {
    const V3 dir = radial(angle);
    const double length = s.number("bladeLength") * scale, width = s.number("bladeWidth") * scale;
    const Colour colour = leaf * vary(0.86);
    const double petiole = length * 0.39 * scale;
    const V3 root = base + dir * petiole + up * (petiole * 0.52);
    if (petiole) stalk(base, root, 0.0017);
    if (nettle && scale > 0.55) {
      const V3 side = dir.cross(up);
      const double tilt = random() - 0.5;
      // Radiating nerves, a basal sinus and a toothed margin.
      sheet(5, 56, 0, [&](double u, double t, int i, int) {
        const double a = (u - 0.5) * 4.9;
        const double vein = cos(a * 8);
        const double scallop = 0.07 * cos(14 * a);
        const double radius = (0.004 + t) * (1 - scallop - (i % 2) * 0.145);
        const double x = sin(a) * radius;
        const double y = radius * (cos(a) + 0.59 * x * x) *
                         (1 - 0.66 * pow(u, 8) - 0.66 * pow(1 - u, 8));
        V3 pos = root + dir * (length * y) + side * (width * x);
        pos.y += length * (rise * y + 0.19 * sin(PI * t) + 0.045 * t * vein + 1.04 * x * tilt);
        return Sample{pos, colour * (0.78 + 0.3 * t + 0.15 * vein)};
      });
    } else {
      const double torsion = (random() - 0.5) * 1.38;
      draw.blade(root, up, dir, length, width, length * rise, length * 0.17, colour,
                 {.serration = nettle ? 0.16 : 0.073,
                  .shape = 0.64,
                  .fold = 0.21,
                  .flare = -0.59,
                  .ripple = 0.073,
                  .rows = 16,
                  .torsion = torsion});
    }
  }

  // Five fused lobes with a pale rib and a projecting trifid stigma.
  void corolla(const V3& base, const V3& axis, const Frame& around, double r, const Colour& colour) {
    sheet(7, 40, 1, [&](double u, double t, int, int) {
      const double a = u * 2 * PI;
      const double lobe = 0.5 + 0.5 * cos(lobes * a);
      const double height = t * (1 - 0.38 * (1 - lobe) * pow(t, 3) + 0.04 * sin(3 * a) * t);
      const double width = 0.081 + (nettle ? 0.31 : 0.25) * sqrt(t) + (nettle ? 0.265 : 0.17) * lobe * pow(t, 4);
      const V3 pos = base + axis * (r * height) + around(a) * (r * width * (1 - 0.06 * cos(10 * a)));
      return Sample{pos, colour * (0.53 + 0.5 * t + 0.28 * pow(lobe, 8))};
    });
    const V3 end = base + axis * (r * 0.85);
    draw.tube(base, end, r * 0.042, r * 0.023, core, 5);
    for (int i = 0; i < 3; ++i) {
      const V3 tip = end + axis * (0.11 * r) + around(i * 2 * PI / 3) * (0.074 * r);
      draw.tube(end, tip, 0.022 * r, 0.014 * r, core, 4);
    }
  }

  void bloom(const V3& base, double angle, double rise, bool closed = false) {
    const V3 axis = (radial(angle) + up * rise).normalized();
    const Frame around(axis);
    const double r = max(size, 1.62 * line) * vary(0.31);
    const Colour colour = tips * vary(0.5);
    draw.bead(base + axis * (-0.075 * r), axis, 0.149 * r, 0.119 * r, leaf, 8, 4);
    for (int i = 0; i < lobes; ++i)
      draw.blade(base, axis, around(i * 2 * PI / lobes), r * 0.32, r * 0.078, r * 0.31, -0.077 * r, leaf,
                 {.rows = 4, .cols = 2});
    if (dry || buds || closed) {
      const double width = r * 0.214;
      const double height = r * (dry ? 0.19 : 0.43);
      const Colour bud = dry || buds ? stem : colour.lerp(stem, 0.49);
      draw.bead(base + axis * (height * 0.63), axis, width, height, bud, 10, 5, "ribbed");
    } else {
      corolla(base, axis, around, r, colour);
    }
  }

  // Lateral flowers sit in leaf axils. C. glomerata packs the highest bells into
  // one terminal head, with shorter groups a few nodes below.
  void spray(const V3& base, double angle, int number, bool terminal) {
    for (int k = 0; k < number; ++k) {
      const double a = angle + (terminal ? k * turn : (k % 2 ? 1 : -1) * 0.49 * k);
      const double reach = cluster ? 0.009 * sqrt(k + 0.2) : size * 0.89;
      V3 end = base + radial(a) * (reach * vary());
      end.y += reach * (0.46 + random() * 0.52);
      if (cluster) end.y = base.y + 0.021 * vary() - k * 0.0019;
      stalk(base, end, 0.0017);
      const double rise = cluster ? 4.7 * vary() / (1 + k * 0.48) : random() * 1.49 - 0.34;
      bloom(end, a, rise, k > 0 && (cluster ? k % 5 == 0 : k == number - 1));
    }
  }

  void grow() {
    const double density = p.density * (p.variant == "sparse" ? 0.5 : p.variant == "peak" ? 1.4 : 1);
    const int count = density ? max(1, int(rounded(density * s.number("stems")))) : 0;
    const double phase = 2 * PI * random();
    const double drift = p.variant == "windswept" ? 0.19 * p.spread : 0;
    constexpr int nodes = 10;
    const auto girth = [&](double t) { return 0.0043 * (1 - 0.59 * t); };
    for (int i = 0; i < count; ++i) {
      const double a = phase + turn * i + random() * 0.38;
      const double height = s.number("stature") * (i ? 0.66 + 0.32 * random() : 1);
      const double spread = p.spread * sqrt((i + 0.13) / count);
      const double bend = (random() - 0.5) * 0.073;
      const auto stemAt = [&](double t) {
        V3 point = radial(a) * (spread * (0.08 + 0.55 * t + 0.11 * sin(PI * t)));
        point += radial(a + PI / 2) * (bend * sin(PI * t));
        point.y = t * height;
        point.x += p.lean * point.y + drift * t * t;
        return point;
      };
      const V3 top = stemAt(1);
      double t = 0;
      for (int j = 0; j < nodes; ++j) {
        const double next = j == nodes - 1 ? 1 : (j + 0.73 + random() * 0.54) / nodes;
        const V3 joint = stemAt(next);
        stalk(stemAt(t), joint, girth(t), girth(next));
        t = next;
        const double angle = a + j * turn + random() * 0.46;
        const double scale = (1 - next * 0.83) * vary(0.34);
        const double rise = -0.14 + next * 0.49 + random() * 0.75;
        foliage(joint, angle, scale, rise);
        if (cluster) {
          if (j == nodes - 1) {
            for (int k = 1; k < 5; ++k) foliage(joint, angle + k * turn, 0.235, 1.08);
            spray(joint, angle, 9, true);
          } else if (j == nodes - 3 || j == nodes - 4) {
            spray(joint, angle, 3, false);
          }
        } else if (next > 0.53) {
          const int number = j == nodes - 1 || j == nodes - 3 ? 2 : 1;
          spray(joint, angle, number, j == nodes - 1);
        }
      }
    }
  }
};

}  // namespace

void drawUkCampions(const Recipe& p, const Row& s, Sink& sink, Random& random, bool is_picture) {
  Campions{p, s, Surfaces(sink, p), random, is_picture ? 1.52 / p.resolution : 0}.grow();
}

}  // namespace treegen
