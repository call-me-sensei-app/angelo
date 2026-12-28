// Snowflakes, orchids, gladiolus and yellow-eyed grass. Ported from plants/countries/uk-blades.js.
#include "plants/directions.hpp"
#include "plants/flowers.hpp"
#include "plants/surfaces.hpp"
#include "table.hpp"

namespace treegen {
namespace {

using std::abs, std::cos, std::max, std::min, std::pow, std::sin, std::sqrt;

enum class Pattern { spots, lip, bell, petal, flash };

struct Blades {
  const Recipe& p;
  const Row& s;
  Random& random;
  Surfaces draw;
  double line;
  const Frame radial{up};

  const bool snow = s.is("form", "snowflake"), sword = s.is("form", "gladiolus");
  const bool eye = s.is("form", "sisyrinchium");
  const bool marsh = s.is("form", "marshOrchid"), orchid = marsh || s.is("form", "spottedOrchid");
  const bool buds = p.variant == "buds" || p.variant == "young", dry = p.variant == "dry";
  const double fade = dry ? 0.94 : p.variant == "faded" ? 0.53 : 0;
  const Colour leaf = Colour(p.leaf).lerp(Colour("#b59954"), fade);
  const Colour stalk = leaf.lerp(Colour("#bdd272"), 0.27);
  const Colour tips = Colour(p.tips).lerp(Colour("#dcb88a"), fade);
  const Colour core = Colour(s.text("core")).lerp(Colour("#95612e"), fade);
  const Colour ivory{"#fff7ec"}, pollen{"#f4be22"};
  const double blade_length = s.number("bladeLength"), blade_width = s.number("bladeWidth");
  const double size = s.number("size");
  const int flowers = int(s.number("count"));

  double vary(double scale = 0.5) { return 1 + (random() - 0.5) * p.variation * scale; }

  // Pigment follows the curved surface, including the turned-back lip and ruffled margins.
  void sheet(const V3& base, const V3& axis, const V3& dir, double length, double width, double rise, double arch,
             const Colour& colour, Pattern pattern, double phase) {
    const V3 side = dir.cross(axis).normalized();
    const bool spotted = pattern == Pattern::spots, lip = pattern == Pattern::lip;
    const int rows = spotted ? 28 : snow || lip ? 12 : 9;
    const int cols = lip ? 16 : spotted ? 12 : 8;
    const double shape = snow ? 0.46 : 0.64, flare = spotted || snow ? 0.19 : 0.5;
    Sink& sink = draw.sink();
    for (int j = 0; j <= rows; j++) {
      const double t = double(j) / rows;
      // The lip stays broad to its scalloped lower edge, where the lobes separate.
      const double half = width * (0.025 + pow(sin(PI * t * (lip ? 0.5 : 1)), shape)) * (1 + (t - 0.5) * flare);
      for (int i = 0; i <= cols; i++) {
        const double x = 2.0 * i / cols - 1, edge = abs(x);
        Colour shade = colour * ((0.76 + 0.34 * t) * (1 - 0.11 * edge));
        double reach = length * t, lift = rise * t + arch * 4 * t * (1 - t);
        if (spotted) {
          lift += half * 0.29 * x * x;
          if (i == cols / 2) shade *= 1.32;
          if (sin(36 * t + phase + 2 * x) + cos(10 * x + 9 * t + phase) > 1.36) shade *= 0.16;
        } else if (lip) {
          const double cleft = std::exp(-116 * square(edge - 0.37));
          reach *= 1 - t * (0.31 * pow(edge, 4) + (marsh ? 0.065 : 0.29) * (cleft + 0.41 * edge));
          reach += length * 0.032 * t * cos(17 * edge);
          lift -= half * 0.38 * x * x;
          const double mark = sin(25 * t + 5 * edge + phase) + cos(17 * edge + 2 * sin(8 * t));
          shade = shade.lerp(ivory, (marsh ? 0.61 : 0.42) * square(1 - t));
          if (t < 0.84 && mark > (marsh ? 1.08 : 0.81)) shade = core;
        } else if (pattern == Pattern::bell) {
          lift -= half * 0.36 * x * x;
          if (square(t - 0.82) + 0.07 * x * x < 0.012) shade = core;
          else shade *= 0.89 + 0.13 * square(cos(10 * x));
        } else {
          lift += half * (0.22 * x * x + 0.1 * t * sin(11 * x + 5 * t + phase));
          reach += length * 0.031 * t * sin(8 * x + phase);
          shade *= 0.93 + 0.09 * cos(13 * x + t);
          if (sword) {
            shade *= 0.52 + 0.73 * sqrt(t);
            if (pattern == Pattern::flash && t > 0.08 && t < 0.76 && edge < 0.49 - 0.39 * t) shade = core;
          } else if (eye) {
            shade = shade.lerp(core, pow(1 - t, 4));
            if (i % 2 && t < 0.78) shade *= 0.55;
          }
        }
        const V3 pos = base + dir * reach + side * (half * x) + axis * lift;
        sink.vertex(pos * p.height, up, (spotted ? 0.514 : 0.764) + 0.222 * i / cols, 0.514 + 0.222 * t, shade);
        if (i && j) draw.stitch(sink.count - 1, cols);
      }
    }
  }

  void foliage(const auto& stem, double a, double height) {
    const int leaves = eye ? 8 : sword ? 5 : 6;
    for (int j = 0; j < leaves; j++) {
      const double f = double(j) / leaves;
      const V3 node = stem(orchid ? 0.029 + 0.72 * pow(f, 1.58) : 0.012 + 0.065 * f);
      const double angle = a + j * (orchid ? turn : PI) + random() * (snow ? 1.3 : 0.32);
      const V3 dir = radial(angle);
      const double length = blade_length * height * vary() * (1 - f * (orchid ? 0.74 : 0.15));
      const double width = blade_width * (1 - 0.6 * f);
      const Colour colour = leaf * vary(0.84);
      if (orchid) {
        const double reach = length * (marsh ? 0.48 : 0.84) * (1 - 0.62 * f);
        const double rise = length * ((marsh ? 0.77 : 0.34) + 0.59 * f);
        if (!marsh && j < 5)
          sheet(node, up, dir, reach, width, rise, length * 0.21, colour, Pattern::spots, angle);
        else
          draw.blade(node, up, dir, reach, width, rise, length * 0.14, colour,
                     {.shape = 0.63, .fold = 0.38, .flare = -0.47, .rows = 12, .torsion = 0.42});
      } else {
        const double reach = length * (0.13 + (eye ? 0.51 : 0.32) * f) * vary();
        const double rise = length * (1 - f * 0.24);
        const double torsion = (random() - 0.5) * (snow ? 2.1 : 0.83);
        draw.blade(node, dir, up, rise, blade_width, reach, -0.26 * reach, colour,
                   {.shape = snow ? 0.21 : 0.48, .fold = 0.36, .flare = snow ? 0.0 : -0.97,
                    .rows = 16, .torsion = torsion});
        // Trace the midrib when an edge-on fan can be thinner than a texel.
        if (line > 0.003) {
          V3 previous = node;
          for (int k = 1; k <= 6; k++) {
            const double t = k / 6.0;
            const V3 next = node + dir * (reach * t * (1 - 1.04 * (1 - t))) + up * (rise * t);
            draw.tube(previous, next, 0.83 * line, (k == 6 ? 0.26 : 0.83) * line, colour, 5);
            previous = next;
          }
        }
      }
    }
  }

  void snowflake(const V3& top, double a) {
    draw.blade(top, up, radial(a), 0.063, 0.009, 0.033, 0.015, stalk, {.torsion = 1.2});
    for (int j = 0; j < flowers; j++) {
      const double angle = a + j * 2 * PI / flowers + random() * 0.48;
      const V3 dir = radial(angle);
      const double r = size * vary();
      const double reach = (0.067 + 0.018 * (j % 2)) * vary();
      V3 end = top;
      for (int k = 1; k <= 10; k++) {
        const double t = k / 10.0;
        const V3 next = top + dir * (reach * sin(t * 1.47)) + up * (0.057 * sin(PI * t) - t * 0.021 * j);
        draw.tube(end, next, max(0.0017, line), max(0.0017, line), stalk, 5);
        end = next;
      }
      const V3 axis = (dir - up * 4).normalized();
      draw.bead(end + axis * (0.16 * r), axis, (dry ? 0.32 : 0.17) * r, 0.25 * r, stalk, 9, 5, "ribbed");
      if (dry) continue;
      const V3 base = end + axis * (0.36 * r);
      const Frame around(axis);
      for (int k = 0; k < 6; k++) {
        const V3 side = around(k * PI / 3 + angle);
        sheet(base, side, axis, r, r * (buds ? 0.13 : 0.269), r * (buds ? 0.05 : 0.44),
              r * (buds ? 0.15 : 0.16 + 0.045 * (k % 2)), tips, Pattern::bell, k);
        if (!buds) {
          const V3 anther = base + axis * (0.48 * r) + side * (0.08 * r);
          draw.tube(base, anther, 0.016 * r, 0.012 * r, tips, 4);
          draw.bead(anther, axis, 0.034 * r, 0.24 * r, pollen, 5, 3);
        }
      }
    }
  }

  void orchidFlower(const V3& base, const V3& dir, double r, const Colour& colour, double angle) {
    const V3 wing = dir.cross(up);
    const Colour hood = colour * 0.82;
    for (int sign : {-1, 1}) {
      const V3 side = wing * sign;
      draw.blade(base, dir, side, 0.96 * r, 0.24 * r, -0.14 * r, 0.09 * r, colour,
                 {.panel = 1, .rows = 5, .cols = 2, .torsion = 0.69 * sign});
      draw.blade(base, dir, (up + side * 0.37).normalized(), 0.66 * r, 0.24 * r, 0.41 * r, -0.07 * r, hood,
                 {.panel = 1, .rows = 4, .cols = 2});
    }
    draw.blade(base, up, dir, 0.52 * r, 0.27 * r, 0.51 * r, 0.27 * r, hood,
               {.panel = 1, .fold = -0.55, .rows = 5, .cols = 2});
    sheet(base, dir, -up, r, r * (marsh ? 0.64 : 0.61), 0.24 * r, 0.17 * r, colour, Pattern::lip, angle);
    draw.tube(base, base - dir * (0.81 * r) - up * (0.43 * r), 0.16 * r, 0.067 * r, hood, 5);
    draw.bead(base + dir * (0.15 * r), dir, 0.135 * r, 0.19 * r, ivory, 7, 4);
  }

  void flowerFace(const V3& base, const V3& axis, double r, const Colour& colour, double angle) {
    const V3 top = (up - axis * (up.dot(axis) / axis.lengthSq())).normalized();
    for (int k = 0; k < 6; k++) {
      const bool lower = sword && k >= 2 && k <= 4;
      const double rotation = k * PI / 3;
      const V3 side = top.turned(axis, rotation + 0.045 * sin(k + angle));
      const double length = r * (lower ? 0.78 : k == 0 && sword ? 1.21 : 1);
      const double width = length * (eye ? 0.41 : lower ? 0.36 : 0.45);
      const double rise = r * ((sword ? 0.51 : 0.26) + 0.067 * cos(angle + 3 * k));
      sheet(base, axis, side, length, width, rise, -0.14 * r, colour,
            lower ? Pattern::flash : Pattern::petal, angle + k);
    }
    draw.bead(base, axis, 0.21 * r, 0.2 * r, eye ? core : colour * 0.49, 7, 4);
    for (int k = -1; k <= 1; k++) {
      const V3 tip = base + axis * (r * (sword ? 0.77 : 0.37)) + top * (sword ? 0.24 * r : 0)
                     + axis.cross(top) * (k * r * 0.11);
      draw.tube(base, tip, 0.034 * r, 0.024 * r, tips, 4);
      draw.bead(tip, axis, 0.047 * r, 0.092 * r, core, 6, 4);
    }
  }

  void spike(const auto& stem, double a, int count, double start) {
    for (int j = 0; j < count; j++) {
      const double t = double(j) / (count - 1);
      const V3 node = stem(start + (1 - start) * t);
      const double angle = a + (sword ? (j % 2 ? 0.68 : -0.68) : j * (eye ? PI : turn)) + random() * 0.34;
      const double r = size * vary(0.29) * (1 - (orchid ? 0.4 : 0.23) * pow(t, 4));
      const Colour colour = tips * vary(0.57);
      const double length = (eye ? 0.087 : sword ? 0.06 : marsh ? 0.052 : 0.034) * (1 - 0.51 * t);
      if (eye)
        draw.blade(node, up, radial(angle + 0.86), length * 0.41, length * 0.15, 0.81 * length, -0.14 * length,
                   stalk, {.fold = 0.49, .flare = -0.81, .rows = 5, .cols = 2});
      BladeStyle bract{.fold = 0.47, .flare = -0.91, .rows = 5, .cols = 2};
      if (orchid && !dry) bract.tip_colour = core * 0.64;
      draw.blade(node, up, radial(angle), length * 0.31, length * 0.153, length, -0.11 * length, leaf, bract);
      for (int k = 0; k < (eye ? 4 : 1); k++) {
        const V3 dir = radial(angle + k * 1.37);
        const bool closed = buds || t > (orchid ? 0.8 : 0.83) || k >= 2 || dry;
        const double reach = r * (closed ? 0.54 : orchid ? 1.16 : 1.36);
        const double rise = r * (closed ? 1.32 : orchid ? 0.65 : 0.89 + k * 0.43);
        const V3 base = node + dir * reach + up * rise;
        const V3 axis = (dir + up * (closed ? 2 : eye ? 0.84 : 0.25)).normalized();
        const double radius = max(line, orchid ? 0.15 * r : 0.0016);
        if (sword && !closed) {
          const V3 throat = node.lerp(base, 0.67);
          draw.tube(node, throat, radius, 0.14 * r, colour * 0.73);
          draw.tube(throat, base, 0.14 * r, 0.29 * r, colour, 8);
        } else draw.tube(node, base, radius, radius, stalk, 5);
        if (closed) {
          const Colour shade = dry ? leaf * 0.73 : stalk.lerp(colour, buds ? 0.32 : 0.66);
          draw.bead(base + axis * (0.37 * r), axis, r * 0.3, r * (sword ? 0.87 : 0.55), shade, 7, 4,
                    dry ? "ribbed" : "cone");
        } else if (orchid) orchidFlower(base, dir, r, colour, angle);
        else flowerFace(base, axis, r, colour, angle);
      }
    }
  }

  void grow() {
    const double phase = random() * PI * 2;
    const double density = p.density * (p.variant == "sparse" ? 0.5 : p.variant == "peak" ? 1.4 : 1);
    const int count = density ? max(1, int(rounded(s.number("stems") * density))) : 0;
    const double drift = p.variant == "windswept" ? 0.22 * p.spread : 0;
    const auto radius = [&](double t) { return max(line, (orchid || snow ? 0.007 : 0.0047) * (1 - 0.49 * t)); };
    for (int i = 0; i < count; i++) {
      const double a = phase + turn * i + random() * 0.42;
      const double spread = p.spread * sqrt(double(i) / count);
      const double height = s.number("stature") * (i ? 0.72 + 0.24 * random() : 1);
      const double bend = (random() - 0.5) * 0.075;
      const V3 out = radial(a), side = radial(a + PI / 2);
      const auto stem = [&](double t) {
        V3 point = out * (spread * (0.28 + 0.28 * t)) + side * (bend * sin(PI * t)) + up * (height * t);
        point.x += p.lean * point.y + drift * t * t;
        return point;
      };
      for (int j = 0; j < 12; j++)
        draw.tube(stem(j / 12.0), stem((j + 1) / 12.0), radius(j / 12.0), radius((j + 1) / 12.0), stalk);
      foliage(stem, a, height);
      if (snow) snowflake(stem(1), a);
      else spike(stem, a, flowers, orchid ? 0.78 : eye ? 0.53 : 0.64);
      continue;
      for (int sign : {-1, 1}) {
        const V3 root = stem(0.39 + 0.08 * sign), dir = radial(a + sign * 1.54);
        const auto branch = [&](double t) { return root + dir * (0.119 * t * (2 - t)) + up * (t * 0.391 * height); };
        for (int j = 0; j < 6; j++)
          draw.tube(branch(j / 6.0), branch((j + 1) / 6.0), max(line, 0.0029), max(line, 0.0026), stalk, 5);
        spike(branch, a + sign, 7, 0.46);
      }
    }
  }
};

}  // namespace

void drawUkBlades(const Recipe& p, const Row& s, Sink& sink, Random& random, bool is_picture) {
  // Both card-only and closeup atlases project into half-resolution tiles.
  const double line = is_picture ? 1.18 * std::max(1.0, 2 * s.number("spread")) / p.resolution : 0;
  Blades{p, s, random, Surfaces(sink, p), line}.grow();
}

}  // namespace treegen
