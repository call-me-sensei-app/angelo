// Tufts, flowering stems and seed heads of Czech meadow grasses. Ported from plants/countries/cz-grasses.js.
#include "plants/directions.hpp"
#include "plants/flowers.hpp"
#include "plants/surfaces.hpp"
#include "table.hpp"

namespace treegen {
namespace {

using std::ceil, std::max, std::pow, std::sin, std::sqrt;

const Frame radial(up);

struct Panicle {
  int tiers, branches;
  double width, lift;  // lateral and axial reach relative to head length
  int grains;          // spikelets per branch
  double size;         // spikelet length in metres
};

Panicle panicleOf(std::string_view form) {
  if (form == "cloud") return {5, 3, 0.316, 0.32, 3, 0.0045};
  if (form == "fine") return {6, 1, 0.133, 0.24, 2, 0.0075};
  if (form == "fan") return {6, 3, 0.295, 0.252, 4, 0.0058};
  return {8, 3, 0.14, 0.365, 4, 0.006};  // silk
}

struct MeadowGrass {
  const Recipe& p;
  const Row& s;
  Random& random;
  Surfaces draw;
  double line;  // minimum width of a stroke on a projected card

  const std::string_view form = s.text("form");
  const bool wood = form == "cloud", melick = form == "pendant", reed = form == "silk";
  const bool mat = form == "comb", fescue = form == "fine", feather = form == "featherAwn";
  const bool tor = p.species == "Tor-Grass", rye = form == "spike" && !tor;
  const bool rolled = mat || fescue || feather;
  const bool closed = p.variant == "buds" || p.variant == "young";
  const bool lush = p.variant == "lush", windswept = p.variant == "windswept";
  const double fade = p.variant == "dry" ? 0.94 : p.variant == "faded" ? 0.47 : 0;
  const Colour straw{"#c39e60"};
  const Colour leaf = Colour(p.leaf).lerp(straw, fade);
  const Colour stem = leaf.lerp(Colour("#c3c976"), 0.36);
  const Colour tip = closed ? stem : Colour(p.tips).lerp(Colour("#dec08c"), fade);
  const Colour ivory = Colour("#fff0c4").lerp(straw, fade);
  const double phase = random() * PI * 2;
  const double wind = p.lean + (windswept ? p.spread * 0.31 : 0);
  const double height = s.number("height"), blade_width = s.number("size"), blade_arch = s.number("arch");
  const double root_width = wood || melick || tor ? 0.294 : rye ? 0.24 : 0.135;

  double vary(double scale = 0.75) { return 1 + (random() - 0.5) * p.variation * scale; }

  void stalk(const V3& a, const V3& b, double width, const Colour& colour, int sides) {
    draw.tube(a, b, max(width, line), max(width * 0.69, line), colour, sides);
  }
  void stalk(const V3& a, const V3& b, double width) { stalk(a, b, width, stem, 4); }

  void ribbon(const V3& base, double angle, double reach, double rise, double arch, const Colour& colour,
              bool stem_leaf = false) {
    V3 dir = radial(angle) * reach;
    dir.x += wind * rise;
    const double length = dir.length();
    dir = dir.normalized();
    const double half = blade_width * vary();
    const double torsion = (random() - 0.5) * (rolled ? 0.48 : 1.74);
    draw.blade(base, up, dir, length, max(line, half), rise, arch, colour,
               {.shape = wood || rye ? 0.23 : rolled ? 0.29 : 0.43,
                .fold = rolled ? 0.99 : rye ? 0.72 : 0.29,
                .flare = wood ? -0.18 : -0.65,
                .ripple = rolled ? 0.022 : 0.095,
                .rows = rolled ? 6 : 9, .cols = 2, .phase = angle, .torsion = torsion});

    // An edge-on stem leaf can fall between samples on a small card. Trace its midrib as well.
    if (stem_leaf && line > 0.002) {
      V3 prev = base;
      for (int j = 1; j <= 7; j++) {
        const double t = j / 7.0;
        const V3 mid = base + dir * (length * t) + up * (rise * t + arch * 4 * t * (1 - t));
        draw.tube(prev, mid, line, line * (j == 7 ? 0.21 : 1), colour, 4);
        prev = mid;
      }
    }
  }

  // Two ranks of overlapping florets along a shared short axis.
  void scales(const V3& root, const V3& axis, const V3& side, double length, int n, const Colour& colour) {
    const double width = max((tor ? 0.0021 : fescue ? 0.00112 : 0.00165) / height, 0.73 * line);
    const double step = length / (n + 2);
    stalk(root, root + axis * ((n - 1) * step), width * 0.49, colour, 3);
    for (int j = 0; j < n; j++) {
      const V3 start = root + axis * (j * step);
      const int sign = j % 2 ? 1 : -1;
      const V3 end = start + axis * (step * 3) + side * (sign * width * (closed ? 0.63 : 1.24));
      const Colour shade = colour * (0.74 + 0.46 * j / n + 0.14 * sign);
      draw.tube(start, end, width, width * 0.19, shade, 4);
      if (!rye) {
        const V3 point = end + axis * step + side * (sign * width * 0.41);
        draw.tube(end, point, width * 0.19, 0.00008, shade, 3);
      }
      if ((rye || tor) && !closed && !fade && j % 4 == 1) {
        const V3 anther = end + side * (width * 0.76) + up * (-0.0026 / height);
        draw.tube(end, anther, 0.00032, 0.00085, ivory, 3);
      }
    }
  }

  void spike(const V3& base, const V3& axis, const V3& side, double length, const Colour& colour) {
    const int n = tor ? 9 : mat ? 16 : 17;
    const double size = (tor ? 0.035 : mat ? 0.009 : 0.014) / height * (closed ? 0.54 : 1);
    V3 prev = base;
    for (int i = 0; i < n; i++) {
      const double t = double(i) / (n - 1);
      const int sign = mat || i % 2 ? 1 : -1;
      V3 node = base + axis * (t * (length - size));
      if (rye) node += side * (sign * 0.0019);
      if (i) stalk(prev, node, mat ? 0.003 : 0.0018);
      const double angle = (closed ? 0.09 : mat ? 0.64 : tor ? 1.39 : 0.39) * (1 - 0.86 * pow(t, 3)) * vary();
      const V3 dir = (axis + side * (sign * angle)).normalized();
      const Colour shade = colour * vary();
      const double scale = size * vary();
      if (mat) {
        const V3 end = node + dir * scale;
        draw.tube(node, end, max(0.0051, line), 0.0008, shade, 4);
        draw.tube(end, end + dir * 0.009, 0.0008, 0.0001, shade.lerp(ivory, 0.4), 3);
      } else {
        scales(node, dir, rye ? side.cross(axis) : side, scale, tor ? 10 : 6, shade);
      }
      prev = node;
    }
  }

  void cylinder(const V3& base, const V3& axis, double length, const Colour& colour) {
    const Frame around(axis);
    const double radius = max(line * 1.54, closed ? 0.0032 : 0.0046);
    const V3 end = base + axis * length;
    draw.tube(base, end, radius, radius * 0.92, colour * 0.78, 7);
    draw.tube(end, end + axis * 0.004, radius * 0.92, 0.0003, colour, 7);
    const Colour pale = colour.lerp(ivory, 0.45);
    for (int i = 0; i < 82; i++) {
      const V3 side = around(i * turn);
      const V3 node = base.lerp(end, i / 82.0);
      const V3 edge = node + side * (radius * 1.19) + axis * 0.005;
      const Colour shade = colour * vary(1.11);
      draw.tube(node, edge, 0.0027, 0.00186, shade, 4);
      for (int sign : {-1, 1}) {
        const V3 point = edge + axis * 0.0027 + around(i * turn + sign * 0.62) * 0.0022;
        draw.tube(edge, point, 0.00085, 0.00009, pale, 3);
      }
      if (!closed && !fade && i % 4 == 1) {
        const V3 anther = edge + side * 0.0036 + axis * -0.002;
        draw.tube(edge, anther, 0.00043, 0.00096, ivory, 3);
      }
    }
  }

  void nodding(const V3& base, const V3& axis, const V3& side, double length, const Colour& colour) {
    V3 prev = base;
    const double open = (closed ? 0.21 : 1) * vary(1.24);
    const int n = 7 + int(std::floor(4 * random()));
    const Colour pale = closed ? stem : ivory.lerp(stem, 0.36);
    const V3 across = side.cross(axis);
    for (int j = 1; j <= n; j++) {
      const double t = double(j) / n;
      const double lift = length * t * (1 - 0.62 * t * open);
      const V3 node = base + axis * lift + side * (length * t * (0.16 + 0.58 * t * open));
      stalk(prev, node, 0.0016);
      const V3 hook = node + side * (0.014 * vary()) + axis * (-0.009 * open);
      stalk(node, hook, 0.00095, stem, 3);
      const V3 dir = (side + axis * (closed ? 2 : -0.72 - 0.59 * t) + across * (j % 2 ? 0.36 : -0.36)).normalized();
      const double radius = max(line, 0.0054 * vary());
      const V3 mid = hook + dir * 0.011;
      const Colour shade = colour * vary();
      draw.bead(mid, dir, radius, 0.012, shade, 6, 4);
      for (int sign : {-1, 1}) {
        const V3 edge = mid + across * (sign * radius * 0.61);
        draw.bead(edge + dir * 0.0029, dir, radius * 0.53, 0.01, pale, 5, 3);
      }
      prev = node;
    }
  }

  void awns(const V3& base, const V3& axis, const V3& side, double length, const Colour& colour) {
    const Frame around(axis);
    stalk(base, base + axis * (0.8 * length), 0.0021);
    for (int i = 0; i < 5; i++) {
      const V3 out = around(i * turn);
      const V3 node = base + axis * (length * i / 5);
      const V3 knee = node + axis * 0.091 + out * 0.018;
      draw.tube(node, knee, max(0.0032, line), 0.0007, stem, 4);
      const double reach = (closed ? 0.044 : 0.252) * vary();
      const double lift = (closed ? 0.063 : 0.193) * vary(1.12);
      V3 prev = knee;
      for (int j = 1; j <= 14; j++) {
        const double t = j / 14.0;
        const V3 end = knee + axis * (lift * t * (2.32 - 1.39 * t)) + side * (reach * t)
                       + out * (0.041 * t * t + 0.009 * sin(6 * t));
        const double width = max(line * 0.83, 0.00174 * (1 - 0.72 * t));
        draw.tube(prev, end, width, width * 0.87, colour, 3);
        if (!closed) {
          for (int sign : {-1, 1}) {
            const V3 hair = end + out * (sign * 0.008 * sin(t * PI));
            draw.tube(prev, hair, 0.00091, 0.00006, ivory, 3);
          }
        }
        prev = end;
      }
    }
  }

  void panicle(const V3& base, const V3& axis, double length, const Colour& colour) {
    const auto [tiers, branches, width, lift, grains, size] = panicleOf(form);
    const Frame around(axis);
    const double open = closed ? 0.13 : reed && fade ? 0.41 : 1;
    stalk(base, base + axis * (length * 0.93 * (tiers - 1) / tiers), 0.00119);
    for (int j = 0; j < tiers; j++) {
      const double t = double(j) / tiers;
      const V3 node = base + axis * (length * 0.93 * t);
      for (int k = 0; k < branches; k++) {
        const double angle = phase + j * turn + k * PI * 2 / branches + 1.31 * random();
        const V3 out = around(angle);
        const double rise = lift * length * (1 - 0.59 * t) * vary(1.19);
        const double spread = width * length * open * (1 - 0.85 * t) * vary(1.36);
        const V3 end = node + axis * rise + out * spread;
        draw.tube(node, end, max(line * 0.72, 0.00091), max(line * 0.55, 0.00041), stem, 3);
        for (int m = 1; m <= grains; m++) {
          const V3 side = around(angle + m * turn);
          const V3 from = node.lerp(end, 0.37 + 0.63 * m / grains);
          const double reach = (1 - double(m) / grains) * length * 0.128;
          const V3 root = from + axis * (reach * 0.64) + side * (open * reach);
          if (m < grains) draw.tube(from, root, max(line * 0.52, 0.00051), 0.00028, stem, 3);
          const V3 dir = (axis + out * (open * (form == "fan" ? 0.81 : 0.32)) + side * (0.31 * open)).normalized();
          const double scale = size * vary() / height;
          const Colour shade = colour * vary(1);
          if (fescue) {
            scales(root, dir, side, scale, 4, shade);
            continue;
          }
          const V3 mid = root + dir * (scale * 0.37);
          const double w = max(0.00165 / height, line * 0.85);
          draw.tube(root, mid, 0.00048, w, shade, 3);
          draw.tube(mid, root + dir * scale, w, 0.00019, shade, 3);
          if (!wood) {
            const V3 bend = mid + side * (scale * 0.42) + axis * (0.25 * scale);
            draw.tube(mid, bend, 0.00051, 0.00031, shade, 3);
            draw.tube(bend, bend + axis * scale, 0.00031, 0.00008, ivory, 3);
          }
        }
      }
    }
  }

  void tuft(int count) {
    const double blade_rise = s.number("rise");
    for (int i = 0; i < count; i++) {
      const double a = phase + i * turn;
      const double outer = sqrt((i + random()) / count);
      const V3 foot = radial(a) * (root_width * p.spread * outer * random());
      const double reach = p.spread * (0.054 + pow(outer, mat ? 1.37 : 1.69) * 0.54) * vary(1.13);
      const double rise = blade_rise * (1 - pow(outer, rolled ? 3.6 : 2.35)) * vary(1.23);
      const double arch = blade_arch * (0.32 + 0.82 * outer) * vary(1.44);
      Colour colour = leaf * vary(1.21);
      if (outer > 0.93 && !lush) colour = colour.lerp(straw, mat ? 0.76 : 0.4);
      const double angle = a + random() - 0.5;
      ribbon(foot, angle, reach, rise, arch, colour);
    }
  }

  void stems(int heads) {
    const double extent = p.spread * (windswept ? 0.68 : 1);
    const double head_length = s.number("panicle");
    const double girth = mat ? 0.0034 : wood || fescue ? 0.00161 : 0.00236;
    const Colour base_colour = rye ? Colour("#904444").lerp(stem, fade) : stem;
    const int leaves = mat ? 0 : rolled ? 1 : reed ? 5 : 3;
    for (int i = 0; i < heads; i++) {
      const double a = phase + i * turn + 0.59 * (random() - 0.5);
      const V3 side = radial(a);
      const V3 foot = side * (root_width * extent * random());
      const double length = head_length * (0.83 + 0.21 * random()) * (closed ? 0.58 : 1);
      const double top = (i ? 0.71 + 0.26 * random() : 0.986) * (feather ? 0.69 : 1) * (closed ? 0.81 : 1);
      const double splay = feather ? 0.19 : rolled || rye ? 0.51 : 0.36;
      const double lean = extent * splay * sqrt(double(i) / heads) * vary();
      V3 neck = foot + side * lean;
      neck.y = top - length;
      neck.x += wind * neck.y;
      const V3 joint = foot.lerp(neck, 0.22) + radial(a + 1) * (0.052 * p.spread);
      stalk(foot, joint, girth * 1.44, base_colour, 5);
      stalk(joint, neck, girth, stem, 5);
      for (int j = 0; j < leaves; j++) {
        const double t = 0.12 + 0.73 * (j + random() * 0.43) / leaves;
        const V3 node = joint.lerp(neck, t);
        stalk(joint.lerp(neck, t - 0.1), node, girth * 1.56, stem * 0.84, 5);
        const double scale = (1 - 0.62 * t) * vary(1.28);
        const bool flag = wood && j == leaves - 1;
        const double reach = extent * scale * (rolled ? 0.25 : melick ? 0.38 : 0.54);
        const double rise = scale * (reed ? 0.26 : 0.171) * vary(1.42);
        const double arch = blade_arch * scale * vary(1.4) * (melick || tor ? 0.52 : 1);
        const double angle = a + PI * j + 0.53 * random();
        const Colour shade = leaf * vary();
        ribbon(node, angle, reach, flag ? 0.006 : rise, flag ? 0.009 : arch, shade, true);
      }
      V3 axis = up + side * (lean * 1.27);
      axis.x += wind;
      axis = axis.normalized();
      const Colour colour = tip * vary();
      if (mat || tor || rye) spike(neck, axis, side, length, colour);
      else if (form == "brush") cylinder(neck, axis, length, colour);
      else if (melick) nodding(neck, axis, side, length, colour);
      else if (feather) awns(neck, axis, radial(phase + 0.65 * sin(i)), length, colour);
      else panicle(neck, axis, length, colour);
    }
  }

  void grow() {
    const double density = p.density * (p.variant == "sparse" ? 0.43 : 1);
    tuft(int(ceil(s.number("count") * density * (lush ? 1.27 : 1))));
    stems(int(ceil(s.number("heads") * density * (lush ? 0.4 : p.variant == "seeded" ? 1.5 : 1))));
  }
};

}  // namespace

void drawCzGrasses(const Recipe& p, const Row& s, Sink& sink, Random& random, bool is_picture) {
  if (!p.density) return;
  // A cutout scales with its card. Only thicken its strokes to survive projection into half-resolution tiles.
  const double line = is_picture ? 2.46 * s.number("spread") / p.resolution : 0;
  Recipe scaled = p;
  if (!is_picture && p.variant == "short") scaled.height *= 0.58;
  MeadowGrass{p, s, random, Surfaces(sink, scaled), line}.grow();
}

}  // namespace treegen
