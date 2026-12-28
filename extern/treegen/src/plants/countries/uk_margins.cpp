// Rushes and flowers of shallow water and stream banks. Ported from plants/countries/uk-margins.js.
#include "plants/directions.hpp"
#include "plants/flowers.hpp"
#include "plants/surfaces.hpp"
#include "table.hpp"

namespace treegen {
namespace {

using std::cos, std::max, std::min, std::sin, std::sqrt;

const Frame radial(up);

V3 at(const V3& base, double angle, double reach, double rise) {
  return base + radial(angle) * reach + up * rise;
}

struct MarginPlant {
  const Recipe& p;
  const Row& s;
  Random& random;
  Surfaces draw;
  double line;

  const bool rush = s.is("form", "umbel"), sedge = s.is("form", "spikelet");
  const bool plantain = s.is("form", "panicle"), bean = s.is("form", "fringe");
  const bool brook = s.is("form", "axillary"), cress = s.is("form", "raceme");
  const bool curled = s.is("form", "scorpioid"), bistort = s.is("form", "spike");
  const double length = s.number("bladeLength"), width = s.number("bladeWidth");
  const double size = s.number("size"), count = s.number("count");
  const bool buds = p.variant == "buds" || p.variant == "young";
  const bool spent = p.variant == "dry" || p.variant == "ripe";
  const double fade = p.variant == "dry" ? 0.92 : p.variant == "faded" ? 0.43 : p.variant == "ripe" ? 0.22 : 0;

  Colour aged(std::string_view colour, std::string_view straw) const {
    return Colour(colour).lerp(Colour(straw), fade);
  }

  const Colour leaf = aged(p.leaf, "#af8b48"), tips = aged(p.tips, "#deb285");
  const Colour core = aged(s.text("core"), "#936934"), sheath = aged("#934b39", "#926533");
  const Colour stem = leaf.lerp(Colour(brook || bistort || bean ? "#a24243" : "#b1c965"), sedge ? 0.07 : 0.32);
  const Colour bud = rush || bean || curled ? aged(rush ? "#ae426b" : "#ef96ae", "#cf9c74") : stem;
  const Colour petal_base = rush || brook ? tips.lerp(core, rush ? 0.52 : 0.68) : tips;

  double vary(double range = 0.55) { return 1 + (random() - 0.5) * p.variation * range; }

  V3 stalk(const V3& from, const V3& to, double radius, const Colour& colour, double taper = 0.78) {
    const int sides = !line && radius < 0.003 ? 4 : 6;
    draw.tube(from, to, max(radius, line), max(radius * taper, line), colour, sides);
    return to;
  }

  V3 stalk(const V3& from, const V3& to, double radius) { return stalk(from, to, radius, stem); }

  void leaflet(const V3& base, double angle, double len, double half, double rise) {
    const Colour shade = leaf * vary();
    const double torsion = (random() - 0.5) * (bistort ? 0.65 : 1.08);
    draw.blade(base, up, radial(angle), len, half, rise, len * (bistort ? 0.055 : 0.16), shade,
               {.serration = brook ? 0.078 : 0, .shape = brook || cress ? 0.39 : 0.68,
                .flare = plantain || bistort ? -0.7 : 0.24, .ripple = 0.083, .rows = brook ? 16 : 10,
                .phase = angle, .torsion = torsion});
  }

  void foliage(const V3& base, double angle, double scale) {
    const double len = length * scale, half = width * scale;
    if (cress) {
      const double rise = (0.11 + random() * 0.49) * len;
      const V3 end = stalk(base, at(base, angle, 0.62 * len, rise), 0.0034);
      for (double t : {0.32, 0.76}) {
        const V3 node = base.lerp(end, t);
        for (int side : {-1, 1}) {
          const double lift = len * 0.08 * vary();
          leaflet(node, angle + side * (1.53 - 0.35 * t), 0.29 * len, 0.64 * half, lift);
        }
      }
      leaflet(end, angle, len * 0.43, half, 0.09 * len);
    } else {
      const double petiole = bistort ? 0.21 : brook ? 0.08 : 0.035;
      const V3 node = stalk(base, at(base, angle, petiole * len, 0.04 * len), brook ? 0.008 : 0.004);
      const double lift = bistort ? 0.13 * random() : 0.68 * random() - 0.08;
      leaflet(node, angle, len, half, len * lift);
    }
  }

  void basal(const V3& base, double angle) {
    const int blades = rush ? 12 : plantain ? 7 : 4;
    for (int j = 0; j < blades; ++j) {
      const double a = angle + j * (rush ? PI : turn) + 0.78 * random();
      const double len = length * (0.63 + 0.37 * random());
      if (rush) {
        const double reach = min((0.14 + 0.73 * random()) * p.spread, len * 0.91);
        const Colour shade = leaf * vary();
        const double torsion = 2.6 * random();
        draw.blade(base, up, radial(a), reach, max(width, line), len - 0.5 * reach, 0.45 * reach, shade,
                   {.shape = 0.29, .fold = 0.7, .flare = -0.88, .rows = 16, .cols = 2, .torsion = torsion});
      } else {
        const double reach = 0.32 * p.spread * vary(0.94);
        const double rise = 0.12 + random() * 0.23;
        const V3 petiole = stalk(base, at(base, a, reach, rise), 0.007);
        const int pairs = bean ? 1 : 0;
        for (int side = -pairs; side <= pairs; ++side) {
          const double half = width * vary();
          const double lift = len * (0.19 + random() * 0.72);
          leaflet(petiole, a + side * 1.02, len * (side ? 0.84 : 1), half, lift);
        }
      }
    }
  }

  // White whiskers on the inner face of each recurved corolla lobe of bogbean.
  void fringe(const V3& opening, const V3& axis, const V3& dir, double a, double r) {
    for (int k = 1; k < 15; ++k) {
      const double t = 0.12 + k * 0.051;
      const V3 hair = opening + dir * (r * t) + axis * (r * (0.21 * t - 0.288 * t * (1 - t)));
      const V3 side = dir.cross(axis) * (k % 2 ? 1 : -1);
      const double curl = 0.21 + 0.064 * sin(7 * k + a);
      draw.blade(hair, axis, side, curl * r, 0.017 * r, (0.44 - curl) * r, 0.072 * r, tips, {.rows = 3, .cols = 1});
    }
  }

  void floret(const V3& base, double a, double radius, double tilt, bool closed) {
    const V3 dir = radial(a);
    const V3 axis = (dir * tilt + up).normalized();
    const double r = max(radius, line * (bistort ? 1.27 : 2.03));
    const auto point = [&](double h) { return base + axis * (r * h); };
    if (spent && (rush || plantain)) {
      // A ring of flat achenes in Alisma, six larger upright follicles in Butomus.
      const Frame around(axis);
      const int fruits = rush ? 6 : 12;
      draw.bead(base, axis, 0.34 * r, 0.12 * r, stem);
      for (int j = 0; j < fruits; ++j) {
        const V3 fruit = point(0.16) + around(j * 2 * PI / fruits) * (0.29 * r);
        draw.bead(fruit, axis, (rush ? 0.145 : 0.091) * r, (rush ? 0.31 : 0.126) * r, sheath, 5, 3, "cone");
      }
      return;
    }
    if (spent || closed || buds) {
      if (spent && cress) stalk(base, point(3.8), 0.0026);
      else draw.bead(point(0.36), axis, 0.39 * r, 0.6 * r, spent ? stem : bistort ? core : bud, 6, 4, "cone");
      return;
    }
    const int petals = rush ? 6 : plantain ? 3 : cress || brook ? 4 : 5;
    const V3 outward = (dir - axis * (dir.dot(axis) / axis.lengthSq())).normalized();
    const V3 opening = bean ? stalk(base, point(0.46), r * 0.16, tips, 1.51) : base;
    draw.bead(bean ? opening : point(0.1), axis, r * (curled ? 0.29 : 0.21), r * 0.18, core, 7, 3);
    if (curled) draw.bead(point(0.246), axis, r * 0.09, r * 0.04, sheath, 6, 3);
    BladeStyle petal{.panel = 1, .shape = bean ? 0.83 : 0.46, .flare = bean ? -0.42 : 0.93, .ripple = 0.046,
                     .rows = bistort ? 4 : 7, .cols = bistort ? 2 : 4};
    if (rush || brook) petal.tip_colour = tips;
    for (int j = 0; j < petals; ++j) {
      const V3 direction = outward.turned(axis, j * 2 * PI / petals);
      const bool small = (rush && j % 2) || (brook && !j);
      const double half = bean ? 0.218 : plantain ? 0.51 : small ? 0.28 : 0.394;
      draw.blade(opening, axis, direction, r * (small ? 0.76 : 1), r * half, r * (rush ? 0.48 : 0.21),
                 r * -0.072, petal_base, petal);
      if (bean) fringe(opening, axis, direction, a, r);
      if (plantain) {
        for (int side : {-1, 1}) {
          const V3 anther = point(0.22) + direction * (r * 0.21) + direction.cross(axis) * (side * r * 0.128);
          draw.tube(opening, anther, r * 0.029, r * 0.017, core, 3);
          draw.bead(anther, axis, r * 0.072, r * 0.13, core, 5, 3);
        }
      }
      if (rush || bean || (brook && j % 2)) {
        const V3 tip = opening + direction * (r * 0.27) + axis * (r * 0.46);
        draw.tube(opening, tip, r * 0.024, r * 0.014, rush ? core : tips, 3);
        draw.bead(tip, axis, r * 0.052, r * 0.092, brook ? tips : core, 4, 3);
      }
    }
  }

  void umbel(const V3& top, double angle) {
    for (int k = 0; k < 3; ++k)
      draw.blade(top, up, radial(angle + k * 2 * PI / 3), 0.026, 0.005, 0.009, 0.007, sheath);
    for (int j = 0; j < count; ++j) {
      const double a = angle + turn * j, t = sqrt(j / count);
      const double rise = (0.139 - 0.108 * t * t) * vary(0.25);
      const V3 end = stalk(top, at(top, a, t * (buds ? 0.043 : 0.112), rise), 0.0014, sheath);
      floret(end, a, size * vary(), 0.13 + 2 * t, j % 4 == 3);
    }
  }

  void whorl(const V3& base, double angle, double span) {
    for (int j = 0; j < 3; ++j) {
      const double a = angle + j * 2 * PI / 3;
      const double reach = span * vary();
      const double rise = span * 0.48 * vary();
      const V3 branch = stalk(base, at(base, a, reach, rise), 0.0025);
      for (int k = 0; k < 6; ++k) {
        const double b = a + k * turn;
        const double depth = 0.042 * vary();
        const double height = 0.068 * vary(0.85);
        const V3 end = stalk(branch, at(branch, b, depth, height), 0.0011);
        floret(end, b, size * vary(), 0.77, k > 3);
      }
    }
  }

  void spikelet(const V3& base, double a) {
    const double r = max(size, line * 1.52) * vary();
    const Colour scales = buds ? stem : tips, rim = buds ? leaf : core * 0.64;
    draw.bead(at(base, a, 0, 0.011), up, 0.84 * r, 0.014, scales, 7, 5, "cone");
    for (int j = 0; j < count; ++j) {
      const double t = j / count, angle = a + turn * j;
      const V3 glume = at(base, angle, r * (0.39 + 0.34 * sin(PI * t)), t * 0.021);
      draw.blade(glume, up, radial(angle), r * 0.37, r * 0.54, 0.006, -0.001, scales,
                 {.fold = 0.46, .rows = 4, .cols = 2, .tip_colour = rim});
    }
  }

  void raceme(const V3& base, double angle) {
    const double span = bean ? 0.303 : bistort ? 0.218 : brook ? 0.196 : cress ? 0.121 : 0.092;
    const double breadth = bistort ? 0.017 : bean ? 0.042 : curled ? 0.023 : 0.041;
    V3 node = base;
    for (int j = 0; j < count; ++j) {
      const double t = (j + 1) / count, a = angle + j * turn;
      // The youngest Myosotis buds turn back under the advancing cyme.
      const double hook = curled ? max(0.0, t - 0.57) * 6 : 0;
      const double reach = curled ? 0.032 * (1 - cos(hook)) : brook ? 0.111 * t : 0.011 * t;
      const double height = curled ? min(0.57, t) * span + 0.026 * sin(hook) : span * t;
      node = stalk(node, at(base, angle, reach, height), bean || bistort ? 0.006 : 0.0028);
      const bool pod = cress && j < 3;
      const double rise = pod ? 0.018 : cress ? 0.109 * (1 - t) + 0.009 : bistort ? 0.004 : 0.026;
      const double depth = breadth * (1 - 0.56 * std::pow(t, 3)) * vary();
      const double lift = rise * vary(0.33) * cos(hook);
      const V3 end = stalk(node, at(node, a, depth, lift), 0.0018);
      const double radius = size * vary();
      if (pod && !buds) stalk(end, at(end, a, 0.031, 0.037), 0.0025);
      else floret(end, a, radius, 0.34 + (bean || bistort ? 2 : 1) * (1 - t), t > (bistort ? 0.91 : 0.78));
    }
  }

  void lateral(const V3& node, const V3& top, double angle) {
    const V3 branch = at(node, angle, 0.124 * vary(), (top.y - node.y) * 0.75);
    const V3 elbow = stalk(node, node.lerp(branch, 0.42) + radial(angle) * 0.031, 0.0047);
    stalk(elbow, branch, 0.0037);
    if (!brook) {
      foliage(elbow, angle + 0.82, 0.62);
      foliage(elbow.lerp(branch, 0.51), angle - 0.92, 0.51);
    }
    raceme(branch, angle);
  }

  void grow() {
    const double density = p.density * (p.variant == "sparse" ? 0.5 : p.variant == "peak" ? 1.4 : 1);
    const int stems = density ? max(1, int(rounded(s.number("stems") * density))) : 0;
    const double phase = random() * 2 * PI;
    const double drift = p.variant == "windswept" ? 0.19 * p.spread : 0;
    const bool creeping = brook || cress || bistort;
    const double radius = sedge ? 0.0022 : rush || plantain ? 0.005 : curled ? 0.004 : 0.009;
    for (int i = 0; i < stems; ++i) {
      const double a = phase + i * turn + 0.33 * random();
      const double spread = p.spread * sqrt((i + 0.06) / stems);
      const double height = s.number("stature") * (i ? 0.55 + 0.442 * random() : 1);
      const double bend = (sedge ? 0.096 : 0.137) * (random() - 0.5);
      const auto point = [&](double t) {
        const double reach = sedge ? 0.55 + 0.19 * t : creeping ? 0.09 + 0.48 * (1 - square(1 - t)) : 0.14 + 0.32 * t;
        V3 v = at({}, a, spread * reach, height * (creeping ? t * t : t));
        v += radial(a + PI / 2) * (bend * (sin(PI * t) + t));
        v.x += p.lean * v.y + drift * t * t;
        return v;
      };
      const V3 base = point(0), top = point(1);
      if (rush || plantain || bean) basal(base, a);
      if (sedge) stalk(base, point(length * vary(1.42)), width, sheath, 0.89);
      for (int j = 1; j <= 10; ++j) {
        const double t = j / 10.0, angle = a + j * (brook ? PI / 2 : turn);
        const V3 node = point(t);
        stalk(point(t - 0.1), node, radius * (1.04 - 0.39 * t), stem, 0.95);
        if (plantain && j > 10 - count) whorl(node, angle, 0.046 + 0.041 * (10 - j));
        if (sedge || rush || plantain || bean || (bistort && j > 5) || (!brook && j > 8)) continue;
        if (bistort) stalk(node, point(t + 0.054), 0.012, sheath);
        const double scale = (1 - (brook ? 0.33 : 0.53) * t * t) * vary(0.74);
        foliage(node, angle, scale);
        if (brook) foliage(node, angle + PI, scale);
        if ((brook && j == 8) || ((cress || curled) && (j == 5 || j == 7))) {
          lateral(node, top, angle);
          if (brook) lateral(node, top, angle + PI);
        }
      }
      if (rush) umbel(top, a);
      else if (sedge) spikelet(top, a);
      else if (!brook && !plantain) raceme(top, a);
    }
  }
};

}  // namespace

void drawUkMargins(const Recipe& p, const Row& s, Sink& sink, Random& random, bool is_picture) {
  // Keep the fine pedicels visible on a half-width card without thickening the model.
  const double line = is_picture ? 2.55 * s.number("spread") / p.resolution : 0;
  MarginPlant{p, s, random, Surfaces(sink, p), line}.grow();
}

}  // namespace treegen
