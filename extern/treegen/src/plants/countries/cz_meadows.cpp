// Bohemian meadow flowers, their branching stems and flower heads. Ported from plants/countries/cz-meadows.js.
#include "plants/directions.hpp"
#include "plants/flowers.hpp"
#include "plants/surfaces.hpp"
#include "table.hpp"

#include <stdexcept>

namespace treegen {
namespace {

using std::abs, std::cos, std::exp, std::max, std::pow, std::sin, std::sqrt;

constexpr double circle = 2 * PI;
const Frame radial(up);
constexpr BladeStyle fine{.panel = 1, .rows = 3, .cols = 1};
constexpr BladeStyle petal{.panel = 1, .shape = 0.42, .flare = 0.92, .rows = 5, .cols = 2};

V3 at(const V3& base, double angle, double reach, double rise) {
  return base + radial(angle) * reach + up * rise;
}

struct Branching {
  int nodes, first, step;  // node count, first branch and interval between branches
  double girth;
};

struct Meadow {
  const Recipe& p;
  const Row& s;
  Surfaces draw;
  Random& random;
  // Only projected views need a texel floor, including cards made for a close-up.
  double line;

  const bool knapweed = s.is("form", "jacea"), scabious = s.is("form", "ochroleuca");
  const bool thistle = s.is("form", "palustre");
  const bool eryngo = s.is("form", "campestre"), burnet = s.is("form", "saxifraga");
  const bool plantain = s.is("form", "lanceolata");
  const bool clustered = eryngo || thistle;
  const bool dry = p.variant == "dry", buds = p.variant == "buds" || p.variant == "young";
  const double fade = dry ? 0.92 : p.variant == "faded" ? 0.5 : 0;
  const Colour leaf = Colour(p.leaf).lerp(Colour("#b89a59"), fade);
  const Colour stem = stemColour();
  const Colour tips = Colour(p.tips).lerp(Colour("#cdad7c"), fade);
  const Colour core = Colour(s.text("core")).lerp(Colour("#906538"), fade);
  const Colour pollen = Colour("#fff2cf").lerp(Colour("#d9bd90"), fade);
  const double size = s.number("size"), blade_length = s.number("bladeLength"), blade_width = s.number("bladeWidth");
  const int florets = int(s.number("count"));

  Colour stemColour() const {
    const Colour colour = leaf.lerp(Colour(eryngo ? "#e3e2b8" : "#c7d281"), eryngo ? 0.62 : 0.22);
    return thistle ? colour.lerp(Colour("#8e3a38"), 0.46) : colour;
  }

  Branching branching() const {
    if (knapweed) return {12, 6, 2, 0.0035};
    if (scabious) return {8, 3, 2, 0.0028};
    if (thistle) return {17, 13, 2, 0.0033};
    if (eryngo) return {9, 2, 2, 0.009};
    if (plantain) return {8, 8, 1, 0.0033};
    if (burnet) return {9, 4, 2, 0.0033};
    throw std::invalid_argument("Unknown meadow flower");
  }

  double vary(double range = 0.44) { return 1 + (random() - 0.5) * range * p.variation; }

  void stalk(const V3& from, const V3& to, double radius, double tip, int sides) {
    draw.tube(from, to, max(line, radius), max(line, tip), stem, sides);
  }

  void stalk(const V3& from, const V3& to, double radius) { stalk(from, to, radius, radius * 0.72, 5); }

  // Shape the grid around five parallel ribs.
  void markedLeaf(const V3& base, double angle, double len, double width, double rise, double arch) {
    const V3 across = radial(angle + PI / 2);
    const int cols = plantain ? 12 : 6;
    for (int j = 0; j <= 10; ++j) {
      const double t = j / 10.0;
      const double half = width * (0.014 + pow(sin(PI * t), 0.78)) *
                          (1 + 0.59 * (t - 0.5));
      for (int i = 0; i <= cols; ++i) {
        const double x = i * 2.0 / cols - 1, edge = abs(x);
        const bool rib = i == cols / 2 || (plantain && i % 2 == 0 && edge < 1);
        V3 point = at(base, angle, len * t, rise * t + arch * 4 * t * (1 - t)) + across * (half * x);
        point.y += half * (0.32 * edge + (rib ? 0.06 : 0) + 0.22 * x * sin(7 * t + angle));
        Colour colour = leaf * ((rib ? 1.36 : 0.81) + 0.22 * t);
        draw.sink().vertex(point * p.height, up, 0.514 + 0.222 * i / cols, 0.514 + 0.222 * t, colour);
        if (j && i) draw.stitch(draw.sink().count - 1, uint32_t(cols));
      }
    }
  }

  void foliage(const V3& base, double angle, double scale, double pitch) {
    const double len = blade_length * scale * vary();
    const double width = blade_width * scale;
    // Let upper leaves droop while the basal blades rest above the soil.
    const double rise = max(len * (pitch - 0.25 * fade), -0.52 * base.y);
    if (burnet || (scabious && base.y > 0.07)) {
      const bool broad = burnet && base.y < 0.26;
      const V3 end = at(base, angle, 0.72 * len, rise);
      stalk(base, end, 0.0024, 0.0012, 4);
      for (int k = 0; k <= 3; ++k) {
        const V3 joint = end.lerp(base, k * 0.23);
        const double offset = broad ? 1.23 : 0.82;
        for (int side = k ? -1 : 0; side <= 1; side += 2)
          draw.blade(joint, up, radial(angle + side * offset), len * (0.28 + 0.03 * k),
                     width * (broad ? 1 : 0.24), 0.29 * rise, 0.046 * len, leaf,
                     {.serration = broad ? 0.24 : 0.09, .shape = 0.64, .flare = 0.37,
                      .rows = broad ? 12 : 5, .cols = 2, .torsion = 0.82 * cos(k + angle)});
      }
    } else {
      const bool spiny = thistle || eryngo;
      draw.blade(base, up, radial(angle), len, width, rise, 0.16 * len + (thistle ? line : 0), leaf,
                 {.serration = spiny ? 0.75 : 0.038,
                  .shape = spiny ? 0.94 : 0.72, .fold = spiny ? 0.39 : 0.21, .flare = -0.21,
                  .ripple = 0.18, .rows = thistle ? 26 : 12, .cols = eryngo ? 2 : 4, .torsion = 0.89 * sin(angle)});
      if (eryngo)
        for (int side : {-1, 1})
          draw.blade(base, up, radial(angle + side * 0.87), len * 0.67, width * 0.74, rise * 0.7, 0.05 * len, leaf,
                     {.serration = 0.79, .shape = 1, .rows = 12, .cols = 2, .tip_colour = stem});
    }
  }

  // The purple composites have overlapping scales. Knapweed has deeply split peripheral florets.
  void tuft(const V3& base, const V3& axis, double r, bool closed) {
    const Frame around(axis);
    const V3 cup = base + axis * (r * 0.49);
    const double width = r * (thistle ? 0.58 : 0.42);
    draw.bead(cup, axis, width * 0.92, 0.55 * r, core * 0.57, 10, 5);
    for (int k = 0; k < 21; ++k) {
      const double t = k / 21.0;
      const V3 dir = around(k * turn);
      const V3 start = base + axis * (t * 0.63 * r) + dir * (width * sqrt(1 - square(0.96 - 1.24 * t)) * 0.87);
      draw.blade(start, axis, dir, width * (0.86 - 0.98 * t), width * 0.44, 0.38 * r, -0.16 * r, stem,
                 {.shape = thistle ? 0.87 : 0.38, .fold = 0.46, .rows = thistle ? 3 : 4, .cols = 2,
                  .tip_colour = core * (1.39 + 0.54 * sin(k * 8))});
    }
    if (closed) return;
    const V3 rim = base + axis * (0.91 * r);
    const Colour ink = dry ? pollen : tips;
    draw.bead(rim, axis, width * 0.96, 0.34 * r, ink, 8, 4);
    const int threads = thistle ? florets : 39;
    BladeStyle thread = fine;
    for (int k = 0; k < threads; ++k) {
      const double d = sqrt((k + 0.5) / threads);
      const V3 dir = around(k * turn);
      const V3 start = rim + dir * (width * d * 0.84);
      const double h = r * (0.78 - 0.22 * d * d + 0.09 * sin(k * 17));
      thread.tip_colour = k % 3 ? ink * 1.48 : core;
      draw.blade(start, axis, dir, r * d * 0.36, 0.061 * r, h, 0.08 * r, ink, thread);
      if (k % 2) {
        const V3 tip = start + axis * (h * 1.23) + dir * (d * 0.41 * r);
        draw.tube(start, tip, 0.019 * r, 0.011 * r, dry ? pollen : tips * 1.62, 3);
      }
    }
    if (!knapweed || dry) return;
    thread.tip_colour = tips * 1.5;
    for (int j = 0; j < florets; ++j) {
      const double angle = j * circle / florets;
      const V3 dir = around(angle);
      const V3 start = rim + dir * (width * 0.86);
      const V3 fork = start + dir * (0.35 * r) + axis * (r * (0.31 + 0.1 * sin(j * 5)));
      draw.tube(start, fork, 0.032 * r, 0.06 * r, tips, 4);
      for (int side : {-1, 0, 1})
        draw.blade(fork, axis, around(angle + side * 0.66), r * 0.42, r * 0.043,
                   r * (0.31 - 0.14 * abs(side)), -0.054 * r, tips, thread);
    }
  }

  // A single fan with a three-lobed lip on each enlarged marginal floret.
  void lip(const V3& base, const V3& axis, const V3& dir, double r, double lift) {
    const V3 across = dir.cross(axis);
    for (int j = 0; j <= 3; ++j) {
      const double t = j / 3.0;
      for (int i = 0; i <= 8; ++i) {
        const double x = (i - 4) / 4.0;
        const double edge = 0.095 * cos(3 * PI * x) - 0.16 * x * x;
        const V3 point = base + dir * (r * (0.63 * t + edge * pow(t, 3))) +
                         across * (x * r * (0.048 + 0.26 * sin(t * 1.92))) +
                         axis * (r * (lift * t + 0.085 * x * x - 0.27 * t * (1 - t)));
        draw.sink().vertex(point * p.height, up, 0.764 + 0.222 * i / 8, 0.514 + 0.222 * t,
                           tips * (0.71 + 0.31 * t + 0.48 * edge));
        if (j && i) draw.stitch(draw.sink().count - 1, 8);
      }
    }
  }

  void radiate(const V3& base, const V3& axis, double r, bool closed) {
    const Frame around(axis);
    const V3 disc = base + axis * (0.38 * r);
    const double width = scabious ? 0.51 : 0.42;
    draw.bead(base + axis * (0.2 * r), axis, width * r, 0.26 * r, leaf, 7, 3);
    if (closed) return;
    draw.bead(disc, axis, width * r, width * r * 0.78, dry ? pollen : core, 8, 4);
    if (scabious) {
      for (int k = 0; k < 42; ++k) {
        const double d = sqrt(k / 42.0);
        const V3 dir = around(k * turn);
        const V3 centre = disc + dir * (d * width * r) + axis * (r * (0.4 - 0.22 * square(d)));
        draw.bead(centre, axis, 0.082 * r, 0.119 * r, k % 3 ? tips : core, 5, 2);
        draw.blade(centre, axis, dir, 0.035 * r, 0.024 * r, 0.22 * r, 0, pollen, fine);
      }
    }
    if (dry) return;
    BladeStyle ray_petal = petal;
    ray_petal.rows = 4;
    for (int k = 0; k < florets; ++k) {
      const double angle = k * circle / florets;
      const V3 dir = around(angle);
      const V3 start = disc + dir * (0.74 * width * r);
      const double lift = 0.14 + 0.15 * sin(k * 11) - fade * 0.58;
      if (scabious) {
        lip(start, axis, dir, r, lift);
      } else {
        draw.blade(start, axis, dir, 0.74 * r, 0.144 * r, lift * r, 0.09 * r, tips, ray_petal);
        draw.blade(start, axis, around(angle + 0.1), 0.047 * r, 0.087 * r, r * 0.4, 0, core, fine);
      }
    }
  }

  void spike(const V3& base, const V3& axis, double r, double phase) {
    const double height = r * (plantain ? 3.33 : 0.91) * (buds ? 0.68 : 1);
    const V3 centre = base + axis * height;
    if (buds && !plantain) {
      draw.bead(centre, axis, r * 0.78, height * 1.16, stem, 10, 6, "ribbed");
      return;
    }
    const Frame around(axis);
    const Colour colour = buds ? leaf : core;
    const double width = r * (plantain ? 0.91 : 0.59);
    const Colour heart = plantain ? colour : colour.lerp(tips, 0.76);
    draw.bead(centre, axis, width, height, heart, 12, 8);
    if (plantain) {
      // Stamens emerge in a belt that moves up the spike.
      const BladeStyle scale{.rows = 3, .cols = 1, .tip_colour = colour * 1.86};
      for (int k = 0; k < 56; ++k) {
        const double y = 2 * (k + 0.5) / 56 - 1;
        const V3 dir = around(k * turn);
        const V3 point = centre + axis * (y * height) + dir * (width * 0.86 * sqrt(1 - y * y));
        draw.blade(point, axis, dir, 0.24 * r, 0.37 * r, r * 0.71, -0.21 * r, colour, scale);
      }
      if (buds || dry) return;
      for (int k = 0; k < florets; ++k) {
        const V3 dir = around(k * turn);
        const double y = (0.43 * sin(phase) + 0.13 * cos(19 * k)) * height;
        const V3 root = centre + axis * y + dir * (0.61 * r);
        const V3 anther = root + dir * (r * (1.4 + 0.17 * sin(k))) + axis * (r * (0.25 + 0.22 * cos(k)));
        draw.tube(root, anther, r * 0.054, r * 0.038, tips, 3);
        draw.bead(anther, axis, r * 0.136, r * 0.24, tips, 5, 3);
      }
      return;
    }
    BladeStyle banner = petal;
    banner.fold = 0.69;
    BladeStyle narrow = fine;
    narrow.tip_colour = tips * 0.77;
    for (int k = 0; k < florets; ++k) {
      const double y = 2 * (k + 0.5) / florets - 1;
      const double angle = k * turn, girth = sqrt(1 - y * y);
      const V3 dir = around(angle);
      const V3 root = centre + axis * (y * height * 0.84) + dir * (width * 0.59 * girth);
      const double len = r * (0.67 * girth + 0.06 * sin(k * 13));
      const double lift = r * (0.2 + 0.38 * y);
      banner.tip_colour = tips * (1.1 + 0.36 * sin(k));
      draw.blade(root, axis, dir, len, 0.171 * r, lift, -0.122 * r, colour, banner);
      draw.blade(root, axis, around(angle + 0.13), 0.92 * len, 0.111 * r, lift - 0.143 * r, -0.04 * r, colour, narrow);
    }
  }

  void globe(const V3& base, const V3& axis, double r) {
    const Frame around(axis);
    const V3 centre = base + axis * r;
    for (int k = 0; k < florets; ++k) {
      const V3 dir = around(k * circle / florets);
      draw.blade(base, axis, dir, r * (2.54 + 0.39 * sin(k * 4)), 0.31 * r, -0.54 * r, 0.19 * r, leaf,
                 {.serration = 0.23, .fold = 0.59, .flare = -1.35, .rows = 8, .cols = 2, .tip_colour = stem});
    }
    draw.bead(centre, axis, 0.82 * r, r, buds ? leaf : core, 9, 6);
    for (int k = 0; k < 39; ++k) {
      const V3 dir = around(k * turn);
      const double t = (k - 16) / 23.0;
      const V3 point = centre + dir * (0.82 * r * sqrt(1 - t * t)) + axis * (r * t);
      draw.blade(point, axis, dir, 0.26 * r, 0.11 * r, 0.29 * r, 0, leaf, fine);
      if (!buds) draw.bead(point, axis, 0.151 * r, 0.166 * r, tips, 4, 2);
    }
  }

  void umbel(const V3& base, const V3& axis, double r) {
    const Frame around(axis);
    const double radius = max(0.054 * r, line * 0.92);
    const Colour colour = buds ? stem : !dry && radius > 0.054 * r ? tips : core;
    constexpr BladeStyle small{.panel = 1, .flare = 0.9, .rows = 2, .cols = 1};
    for (int k = 0; k < florets; ++k) {
      const double d = sqrt((k + 0.6) / florets);
      const V3 joint = base + around(k * turn) * (d * r * (buds ? 0.55 : 0.92)) + axis * (r * (1 - 0.33 * d * d));
      stalk(base, joint, 0.00115, 0.00076, 3);
      for (int j = 0; j < 7; ++j) {
        const V3 dir = around(j * circle / 6);
        const V3 point = joint + dir * (j ? r * 0.165 : 0) + axis * (r * (j ? 0.14 : 0.21));
        draw.tube(joint, point, 0.011 * r, 0.009 * r, stem, 3);
        draw.bead(point, axis, radius, dry ? 0.105 * r : radius, colour, 4, 2);
        if (buds || dry) continue;
        for (int h = 0; h < 5; ++h)
          draw.blade(point, axis, around(h * circle / 5 + j), 0.089 * r, 0.04 * r, 0.054 * r, -0.015 * r, tips, small);
      }
    }
  }

  void head(const V3& base, double angle, double scale = 1, bool lateral = false) {
    const double phase = random() * circle;
    const V3 axis = (up + radial(angle) * ((0.19 + 0.12 * cos(phase)) * (plantain ? 0.6 : 1.6))).normalized();
    const double floor = thistle ? 3.65 : plantain ? 1.15 : 2.14;
    const double r = max(line * floor, size * scale * vary(0.28));
    if (plantain) return spike(base, axis, r, phase);
    if (eryngo) return globe(base, axis, r);
    if (burnet) return umbel(base, axis, r);
    const bool closed = buds || (lateral && !dry && phase < 1);
    if (knapweed || thistle)
      tuft(base, axis, r, closed);
    else
      radiate(base, axis, r, closed);
  }

  // Thistle heads share a branch tip. Eryngo branches again, with a leaf at each wide fork.
  void cluster(const V3& base, double angle, double scale) {
    const int count = thistle ? 4 : 2;
    const double reach = eryngo ? 0.16 * p.spread : size * 1.25;
    for (int k = 0; k < count; ++k) {
      const double azimuth = angle + k * circle / count;
      const double spread = reach * scale * vary();
      const double rise = reach * vary() * (eryngo ? 0.81 : 1.18);
      const V3 end = at(base, azimuth, spread, rise);
      stalk(base, end, eryngo ? 0.0052 : 0.00126);
      if (eryngo) foliage(base, azimuth, 0.41, -0.23);
      head(end, azimuth, scale * 0.91, true);
    }
    const V3 end = at(base, angle, reach * 0.19, reach * (eryngo ? 1.12 : 1.78));
    stalk(base, end, eryngo ? 0.0052 : 0.00135);
    head(end, angle, scale);
  }

  void basalLeaves(const V3& base, double angle) {
    if (plantain) {
      for (int k = 0; k < 3; ++k) {
        const double tilt = 0.24 + 0.85 * random();
        const double len = blade_length * (0.67 + 0.35 * random());
        const double width = blade_width * vary();
        markedLeaf(base, angle + k * turn, len * cos(tilt), width, len * sin(tilt) * (1 - 0.53 * fade), len * 0.14);
      }
    } else if (burnet || thistle || scabious || eryngo) {
      for (int k = 0; k < 4; ++k) {
        const double scale = vary();
        const double pitch = 0.21 + 0.57 * random();
        foliage(base, angle + k * turn, scale, pitch);
      }
    }
  }

  void branch(const V3& base, double angle, double radius, double height, double t) {
    const double spread = p.spread * (eryngo ? 0.52 : 0.4) * (1.3 - 0.88 * t) * vary();
    const double lift = random();
    const double rise = height * (1 - t) * (0.61 + 0.33 * lift);
    const V3 end = at(base, angle, spread, rise);
    const V3 elbow = at(base, angle, spread * 0.69, rise * 0.44);
    stalk(base, elbow, radius);
    stalk(elbow, end, 0.77 * radius);
    if (!thistle && !scabious) foliage(elbow, angle + 1.34, 0.36, 0.52);
    if (clustered)
      cluster(end, angle, 0.89);
    else
      head(end, angle, 0.87, true);
  }

  void grow() {
    const double density = p.density * (p.variant == "sparse" ? 0.5 : p.variant == "peak" ? 1.4 : 1);
    const int count = density ? max(1, int(rounded(s.number("stems") * density))) : 0;
    const auto [nodes, first, step, girth] = branching();
    const double phase = random() * circle;
    for (int i = 0; i < count; ++i) {
      const double angle = phase + turn * i + 0.31 * random();
      const double height = s.number("stature") * (i ? 0.68 + 0.31 * random() : 1);
      const double reach = p.spread * sqrt((i + 0.32) / count) * (eryngo ? 0.21 : 0.48);
      const double bend = p.spread * (random() - 0.5) * 0.21;
      const V3 forward = radial(angle), across = radial(angle + PI / 2);
      const auto node = [&](double t) {
        const double bow = sin(t * PI);
        V3 pos = forward * (reach * (0.055 + t + 0.15 * bow));
        pos.y = height * t;
        pos += across * (bend * bow);
        pos.x += p.lean * pos.y + (p.variant == "windswept" ? 0.14 * p.spread * t * t : 0);
        return pos;
      };
      basalLeaves(node(plantain ? 0.008 : 0.026), angle);
      for (int j = 0; j < nodes; ++j) {
        const double t = double(j) / nodes;
        const V3 base = node(t), next = node(double(j + 1) / nodes);
        const double azimuth = angle + j * (scabious ? PI / 2 : turn);
        const double radius = girth * (1 - 0.53 * t);
        stalk(base, next, radius, radius - girth * 0.53 / nodes, 6);
        if (plantain) continue;
        if (thistle) {
          const V3 axis = (next - base).normalized();
          const Frame around(axis);
          for (int k = 0; k < 4; ++k)
            draw.blade(base, axis, around(angle + k * PI / 2), 0.002, 0.008 * (1 - 0.5 * t),
                       base.distanceTo(next), -0.004, leaf, {.serration = 0.76, .fold = 0.81, .rows = 10, .cols = 2});
        }
        if (!j) continue;
        if (t < (burnet || scabious ? 0.69 : 0.95)) {
          const double scale = 1.12 - t * 0.84;
          const double pitch = 0.56 * t + 0.26 * sin(azimuth);
          foliage(base, azimuth, scale, pitch);
          if (scabious) foliage(base, azimuth + PI, scale, pitch);
        }
        if (j >= first && j <= nodes - 2 && (j - first) % step == 0)
          branch(base, azimuth, radius, height, t);
      }
      const V3 tip = node(1);
      if (clustered)
        cluster(tip, angle, 1);
      else head(tip, angle);
    }
  }
};

}  // namespace

void drawCzMeadows(const Recipe& p, const Row& s, Sink& sink, Random& random, bool is_picture) {
  const double line = is_picture ? 2.48 * s.number("spread") / (p.resolution - 8) : 0;
  Meadow{p, s, Surfaces(sink, p), random, line}.grow();
}

}  // namespace treegen
