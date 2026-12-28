// Stonecrops, centaury, Nigella and the evening primrose family. Ported from plants/countries/uk-beds.js.
#include "plants/directions.hpp"
#include "plants/flowers.hpp"
#include "plants/surfaces.hpp"
#include "table.hpp"

namespace treegen {
namespace {

using std::cos, std::max, std::sin, std::sqrt;

const Frame radial(up);

V3 at(const V3& base, double angle, double reach, double rise) {
  return base + radial(angle) * reach + up * rise;
}

struct Bed {
  const Recipe& p;
  const Row& s;
  Random& random;
  Surfaces draw;

  const std::string_view form = s.text("form");
  const bool orpine = form == "orpine";
  const bool centaury = form == "centaury", nigella = form == "nigella";
  const bool primrose = form == "primrose", gaura = form == "gaura", willow = form == "willowherb";
  const bool dry = p.variant == "dry", closed = p.variant == "buds" || p.variant == "young";
  const double fade = dry ? 0.94 : p.variant == "faded" ? 0.45 : 0;
  const Colour leaf = Colour(p.leaf).lerp(Colour("#b49451"), fade);
  const Colour tips = Colour(p.tips).lerp(Colour("#e3bc93"), fade);
  const Colour core = Colour(s.text("core"));
  const Colour stem = leaf.lerp(Colour(gaura ? "#842d48" : "#c6d87e"),
                                gaura ? 0.53 * (1 - fade) : 0.27);
  const Colour bud = gaura && !dry ? core : stem.lerp(tips, 0.26);
  const Colour seed = stem.lerp(Colour("#79442b"), dry ? 0.77 : 0.17);
  const double r = s.number("size"), florets = s.number("count");
  const double blade_length = s.number("bladeLength"), blade_width = s.number("bladeWidth");
  const double radius = orpine ? 0.0078 : centaury ? 0.005 : gaura ? 0.0022 : 0.0037;
  // Small projected views need a continuous stem even between widely spaced nodes.
  const double line = p.detail == "balanced" ? 2.72 * s.number("spread") / p.resolution : 0;

  double vary(double range = 0.44) { return 1 + (random() - 0.5) * range * p.variation; }

  void stalk(const V3& from, const V3& to, double width, double end) {
    draw.tube(from, to, max(width, line), max(end, line), stem, centaury ? 4 : 6);
  }

  // Twice-divided leaves and the finer whorl enclosing each Nigella flower.
  void feather(const V3& base, double a, double length, double rise, bool bract) {
    const V3 tip = at(base, a, length, rise);
    const double width = max(line * 0.46, blade_width * (bract ? 0.54 : 1));
    draw.tube(base, tip, width, width * 0.22, leaf, 3);
    for (int j = 1; j <= 3; j++) {
      const V3 joint = base.lerp(tip, 0.2 * j);
      const double size = length * (0.64 - 0.1 * j);
      for (int sign : {-1, 1}) {
        const double b = a + sign * (1.39 - 0.19 * j);
        const V3 end = at(joint, b, size, size * (0.66 + 0.38 * sin(b * 3)));
        draw.tube(joint, end, width * 0.77, width * 0.16, leaf, 3);
        if (bract) continue;
        const V3 fork = joint.lerp(end, 0.41);
        for (int side : {-1, 1}) {
          const double dir = b + side * 0.79;
          draw.blade(fork, up, radial(dir), size * 0.7, width * 0.69, size * 0.54, 0.005, leaf,
                     {.shape = 0.36, .rows = 3, .cols = 2});
          draw.tube(fork, at(fork, dir + side * 0.33, size * 0.43, size * 0.32), width * 0.64, width * 0.13, stem, 3);
        }
      }
    }
  }

  void foliage(const V3& node, double a, double scale, double slope) {
    const double length = blade_length * scale * vary(0.28);
    const double rise = max(-node.y * 0.8, length * (slope + 0.61 * (random() - 0.5) - 0.1));
    if (nigella) return feather(node, a, length, rise, false);
    const Colour colour = leaf * vary(0.68);
    const double arch = length * (orpine ? 0.115 : 0.22);
    BladeStyle style{.serration = willow ? 0.18 : orpine ? 0.1 : 0,
                     .shape = orpine || centaury ? 0.47 : 0.78,
                     .fold = orpine ? 0.23 : 0.31,
                     .flare = orpine ? 0.45 : centaury ? 0.26 : -0.45,
                     .ripple = primrose ? 0.13 : 0.033,
                     .rows = orpine || willow ? 12 : 8,
                     .torsion = 1.48 * (random() - 0.5)};
    draw.blade(node, up, radial(a), length, blade_width * scale, rise, arch, colour, style);
    if (primrose)
      draw.blade(node, up, radial(a), length, 0.0012 * scale, rise + 0.0003, arch + 0.0004, stem * 1.38,
                 {.rows = 8, .cols = 2});
  }

  // Centaury carries long-tubed corollas with five protruding anthers.
  // Stonecrop packs minute stars into adjacent domes.
  void cyme(const V3& base, double a) {
    const double reach = centaury ? 0.047 : orpine ? 0.058 : 0.072;
    const double height = centaury ? 0.067 : 0.086;
    const int branches = centaury ? 3 : orpine ? 6 : 8;
    for (int j = 0; j < branches; j++) {
      const double b = a + (j - 1) * 2 * PI / (branches - 1);
      const double distance = j ? reach * vary(0.27) : 0;
      const double rise = height * (j ? 0.69 : 1) * vary(0.34);
      const V3 cap = at(base, b, distance, rise);
      stalk(base, cap, radius * 0.51, radius * 0.26);
      if (j)
        draw.blade(base, up, radial(b), reach * 0.78, reach * 0.22, height * 0.43, 0.012, leaf,
                   {.serration = orpine ? 0.12 : 0, .rows = 6, .cols = 2});
      for (int k = 0; k < florets; k++) {
        const double angle = b + k * turn, t = sqrt(k / florets);
        const double lift = 0.034 * (1 - 0.61 * t * t) * vary(0.7);
        const V3 flower = at(cap, angle, (centaury ? 0.041 : 0.54 * reach) * t, lift);
        const V3 axis = (up + radial(angle) * ((orpine ? 1.71 : 0.84) * t)).normalized();
        const double size = r * vary();
        const Colour colour = tips.lerp(core, random() * 0.27);
        draw.tube(cap, flower, 0.002, 0.0014, stem, 3);
        const V3 mouth = flower + axis * (centaury ? 0.024 : 0.003);
        draw.tube(flower, mouth, 0.002, 0.29 * size, dry ? seed : bud, 4);
        if (closed || dry || k == florets - 1) {
          draw.bead(mouth, axis, size * 0.49, size * 0.67, dry ? seed : bud, 5, 3);
          continue;
        }
        draw.bead(mouth, axis, 0.24 * size, 0.33 * size, core, 5, 2);
        const Frame wheel(axis);
        for (int m = 0; m < 5; m++) {
          const V3 dir = wheel(m * 2 * PI / 5 + angle);
          draw.blade(mouth, axis, dir, size, size * (centaury ? 0.36 : 0.29), 0.46 * size, -0.14 * size, colour,
                     {.panel = 1, .shape = centaury ? 0.51 : 0.87, .flare = centaury ? 1 : -0.15,
                      .rows = centaury ? 6 : 3, .cols = centaury ? 4 : 2});
          if (centaury) {
            const V3 end = mouth + axis * 0.011 + dir * 0.0044;
            draw.tube(mouth, end, 0.00076, 0.00055, tips, 3);
            draw.bead(end, axis, 0.0017, 0.0034, core, 5, 3);
          } else {
            const V3 end = mouth + axis * (0.76 * size) + dir * (0.43 * size);
            draw.tube(mouth, end, 0.0006, 0.00044, tips, 3);
          }
        }
      }
    }
  }

  void mist(const V3& base, double a, bool side) {
    const V3 axis = (up + radial(a) * 0.85).normalized();
    const Frame wheel(axis);
    const bool pod = dry || (side && p.variant == "faded");
    const Colour colour = tips.lerp(Colour("#ffe2ed"), 0.7 * random());
    for (int j = 0; j < 8; j++) {
      // Drop the near bracts below the tilted corolla.
      const double angle = j * PI / 4;
      const double reach = r * vary() * 1.33;
      const double rise = r * (0.25 + 0.48 * random() - 0.91 * cos(angle));
      feather(base, a + angle, reach, rise, true);
    }
    if (closed) return draw.bead(base + axis * (0.33 * r), axis, 0.32 * r, 0.4 * r, bud, 9, 5);
    const double length = r * (pod ? 1.03 : 0.31);
    draw.bead(base + axis * (length * 0.49), axis, pod ? 0.48 * r : 0.19 * r, length * 0.54, stem, 16, 8, "ribbed");
    for (int j = 0; j < florets; j++) {
      const V3 dir = wheel(j * 2 * PI / florets);
      const V3 horn = base + axis * (length * 0.8) + dir * (0.14 * r);
      draw.tube(horn, horn + dir * (0.34 * r) + axis * (pod ? 0.6 * r : 0.25 * r), 0.0022, 0.00045, stem, 4);
    }
    if (pod) return;
    for (int j = 0; j < 15; j++) {
      const V3 dir = wheel(j * turn);
      const double scale = r * (1 - 0.032 * j);
      draw.blade(base, axis, dir, scale, 0.34 * scale, r * (0.08 + 0.024 * j), -0.08 * r, tips,
                 {.panel = 1, .notch = 0.13, .shape = 0.56, .flare = 0.66, .ripple = 0.16,
                  .cols = 6, .phase = double(j), .tip_colour = colour});
      const V3 anther = base + axis * (0.46 * r) + dir * (0.38 * r);
      draw.tube(base, anther, 0.0011, 0.0007, colour, 3);
      draw.bead(anther, dir, 0.0016, 0.003, core, 5, 3);
    }
  }

  // The four petals spread radially in willowherb and evening primrose,
  // but form an upper fan above the descending filaments in gaura.
  void cup(const V3& base, double a) {
    const V3 axis = (radial(a) + up * (gaura ? 0.26 : 0.73)).normalized();
    const V3 vertical = (up - axis * (axis.dot(up) / axis.lengthSq())).normalized();
    V3 style = base + axis * (r * (gaura ? 1.33 : 0.82));
    if (gaura) style.y -= 0.56 * r;
    const Colour ivory = willow ? core : Colour(primrose ? "#fff493" : "#fffaf4");
    const Colour throat = willow ? tips.lerp(ivory, 0.32) : gaura ? tips.lerp(bud, 0.29) : tips;
    draw.tube(base, style, 0.079 * r, 0.056 * r, ivory, 5);
    for (int j = 0; j < 4; j++) {
      const double angle = (j - 1.5) * (gaura ? 0.94 : PI / 2);
      // Two overlapping lobes leave a real cleft in the willowherb silhouette.
      for (int k = 0; k < (willow ? 2 : 1); k++) {
        const double lobe = willow ? (k ? 0.22 : -0.22) : 0;
        const double width = r * (gaura ? 0.287 : willow ? 0.321 : 0.61);
        draw.blade(base, axis, vertical.turned(axis, angle + lobe), r, width, r * (gaura ? 0.14 : 0.39 + 0.07 * lobe),
                   -0.12 * r, throat,
                   {.panel = 1, .notch = primrose ? 0.064 : 0, .shape = gaura ? 0.72 : 0.44, .flare = 1,
                    .ripple = 0.073, .rows = willow ? 6 : 8, .cols = willow ? 4 : 6, .phase = j + lobe,
                    .tip_colour = tips});
      }
      const V3 dir = vertical.turned(axis, j * PI / 2);
      draw.blade(base, axis, dir, 0.28 * r, 0.085 * r, -0.75 * r, 0.09 * r, gaura ? core : stem,
                 {.rows = 4, .cols = 2});
      draw.tube(style, style + dir * (r * 0.23), 0.044 * r, 0.033 * r, ivory, 4);
    }
    for (int j = 0; j < 8; j++) {
      const V3 dir = vertical.turned(axis, gaura ? PI + (j - 3.5) * 0.31 : j * PI / 4);
      const double length = r * ((gaura ? 1 : 0.5) + 0.14 * sin(j * 4));
      const V3 end = base + axis * length + dir * (r * (gaura ? 0.61 : 0.28));
      draw.tube(base, end, 0.032 * r, 0.019 * r, ivory, 3);
      draw.bead(end, dir, 0.056 * r, 0.114 * r, willow ? ivory : core, 5, 3);
    }
  }

  void raceme(V3 node, double a, bool side) {
    const double spacing = (gaura ? 0.017 : willow ? 0.012 : 0.0063) * (side ? 0.86 : 1);
    for (int j = 0; j < florets; j++) {
      const double b = a + j * turn, t = j / florets;
      const V3 end = at(node, a, spacing * (gaura ? 0.39 + 0.45 * t : 0.15), spacing);
      stalk(node, end, radius * (0.65 - 0.41 * t), radius * (0.65 - 0.41 * (j + 1) / florets));
      const double tilt = (1 - t) * vary() * (gaura ? 1 : 1.36);
      const V3 axis = (up + radial(b) * tilt).normalized();
      const double size = r * vary(0.35);
      if (dry || (!closed && j < 3)) {
        const double length = size * (gaura ? 0.45 : willow ? 4.33 : 1.29);
        draw.bead(node + axis * (length * 0.49), axis, size * 0.14, length * 0.53, seed, 6, 4, "ribbed");
      } else {
        const double neck = (willow ? 3.96 : gaura ? 1.56 : 2.32) * size * (1 - 0.58 * t);
        const V3 point = node + axis * neck;
        draw.tube(node, point, 0.136 * r, 0.075 * r, stem, 5);
        if (closed || j > (gaura ? 5 : 6)) {
          draw.bead(point + axis * (0.38 * size), axis, size * 0.199, size * 0.47, bud, 7, 5, "cone");
        } else {
          if (willow || primrose) draw.bead(point, axis, size * 0.28, size * 0.21, stem, 6, 3);
          cup(point, b);
        }
      }
      if (!gaura && j % 2 == 0) foliage(node, b, 0.34 - 0.26 * t, 0.45);
      node = end;
    }
  }

  void head(const V3& base, double a, bool side) {
    if (orpine || centaury) cyme(base, a);
    else if (nigella) mist(base, a, side);
    else raceme(base, a, side);
  }

  void grow() {
    const double density = p.density * (p.variant == "sparse" ? 0.5 : p.variant == "peak" ? 1.4 : 1);
    const int count = density ? max(1, int(rounded(s.number("stems") * density))) : 0;
    const int nodes = orpine ? 16 : primrose ? 29 : willow ? 24 : gaura ? 19 : nigella ? 13 : 9;
    const int branches = orpine || gaura ? 0 : willow || primrose ? 4 : 2;
    const bool paired = centaury || willow;
    const double phase = random() * PI * 2;
    const double wind = p.variant == "windswept" ? 0.18 * p.spread : 0;
    for (int i = 0; i < count; i++) {
      const double a = phase + i * turn + random() * 0.31;
      const double height = s.number("stature") * (i ? 0.71 + 0.26 * random() : 1);
      const double spread = p.spread * sqrt((i + 0.08) / count) * vary(0.27);
      const double bend = 0.092 * (random() - 0.5);
      const auto point = [&](double t) {
        const double reach = gaura ? 0.11 + 0.34 * t * t : 0.19 + (orpine ? 0.4 : 0.22) * t + 0.086 * sin(PI * t);
        V3 pos = at({}, a, reach * spread, height * t);
        pos.x += p.lean * height * t + wind * t * t;
        return pos + radial(a + PI / 2) * (bend * sin(PI * t));
      };
      if (centaury || primrose)
        for (int j = 0; j < 10; j++) foliage(point(0.022), a + turn * j, 1.21 - 0.047 * j, 0.13);
      for (int j = 0; j < nodes; j++) {
        const double t = double(j) / nodes;
        const V3 start = point(t), end = point((j + 1.0) / nodes);
        stalk(start, end, radius * (1 - 0.35 * t), radius * (1 - 0.35 * (j + 1) / nodes));
        if (gaura && j > 12) continue;
        const double b = a + j * (paired ? PI / 2 : turn) + 0.51 * random();
        const double size = (orpine ? 0.72 + 0.35 * sin(PI * t) : 1) - (orpine ? 0.11 : gaura ? 0.88 : 0.54) * t;
        const V3 node = start.lerp(end, 0.22 + 0.57 * random());
        foliage(node, b, size, 0.17 + 0.39 * t);
        if (paired) foliage(node, b + PI, size, 0.17 + 0.39 * t);
      }
      head(point(1), a, false);
      for (int j = 0; j < branches; j++) {
        const double b = a + j * (centaury ? PI : turn);
        const V3 origin = point(rounded(nodes * (centaury ? 0.54 : 0.34 + 0.4 * j / branches)) / nodes);
        const double reach = p.spread * 0.32 * vary();
        const double rise = (height - origin.y) * (0.62 + 0.32 * random());
        const V3 end = at(origin, b, reach, rise);
        const V3 elbow = origin.lerp(end, 0.54) + radial(b) * 0.016;
        stalk(origin, elbow, radius * 0.8, radius * 0.68);
        stalk(elbow, end, radius * 0.68, radius * 0.54);
        const int joints = willow || primrose ? 8 : 4;
        for (int k = 1; k <= joints; k++) {
          const double t = 2.0 * k / (joints + 1);
          const V3 joint = t < 1 ? origin.lerp(elbow, t) : elbow.lerp(end, t - 1);
          const double size = 0.8 - t * 0.22;
          foliage(joint, b + k * turn, size, 0.59);
          if (paired) foliage(joint, b + k * turn + PI, size, 0.59);
        }
        head(end, b, true);
      }
    }
  }
};

}  // namespace

void drawUkBeds(const Recipe& p, const Row& s, Sink& sink, Random& random, bool /*is_picture*/) {
  Bed{p, s, random, Surfaces(sink, p)}.grow();
}

}  // namespace treegen
