// Mustards and weld, with flowers and pods on branching racemes. Ported from plants/countries/uk-mustards.js.
#include "plants/directions.hpp"
#include "plants/flowers.hpp"
#include "plants/surfaces.hpp"
#include "table.hpp"

namespace treegen {
namespace {

using std::max, std::sin;

const Frame radial(up);

V3 at(const V3& base, double angle, double reach, double rise) {
  return base + radial(angle) * reach + up * rise;
}

struct Mustard {
  const Recipe& p;
  const Row& s;
  Random& random;
  Surfaces draw;
  double line;

  bool turkish = p.species == "Turkish Rocket";
  bool weld = p.species == "Weld";
  bool woad = p.species == "Woad";
  bool cuckoo = p.species == "Cuckooflower";
  bool stock = p.species == "Night-Scented Stock";
  bool dragon = p.species == "Dragon Cress 'Green Dragon'";
  bool honesty = p.species == "Honesty 'Chedglow'";
  bool small = turkish || woad || dragon;
  bool buds = p.variant == "buds" || p.variant == "young";
  bool dry = p.variant == "dry";
  bool seed = dry || p.variant == "ripe";
  double fade = dry ? 0.94 : p.variant == "faded" ? 0.44 : seed ? 0.24 : 0;
  Colour straw{"#c09d64"};
  Colour leaf = Colour(p.leaf).lerp(straw, fade);
  Colour stalk = leaf.lerp(Colour(honesty ? "#8d3f61" : "#cadd78"), 0.29);
  Colour tips = Colour(p.tips).lerp(straw, fade);
  Colour core{s.text("core")};
  Colour pod = honesty ? Colour(dry ? "#f3ecd7" : "#87a25c")
               : woad && seed ? Colour("#432d43")
                              : stalk.lerp(straw, fade);
  double blade_length = s.number("bladeLength"), blade_width = s.number("bladeWidth");
  double stature = s.number("stature"), size = s.number("size");

  double vary(double range = 0.45) { return 1 + (random() - 0.5) * p.variation * range; }
  void foliage(const V3& base, double a, double t, double scale = 1);
  void fruit(const V3& base, double a, double r);
  void floret(const V3& base, double a, double r, double tilt, const Colour& colour);
  void weldFlower(const V3& base, double a, double r);
  void raceme(const V3& base, double a, double scale);
  void grow();
};

void Mustard::foliage(const V3& base, double a, double t, double scale) {
  const double length = blade_length * (1 - 0.81 * t) * scale * vary(0.28);
  const double width = blade_width * length / blade_length;
  const double rise = length * (0.04 + 0.54 * t + 0.41 * random());
  Colour colour = leaf * vary();
  if (honesty && !dry) colour = colour.lerp(Colour("#425533"), 0.46 * (0.5 + 0.5 * sin(a)));
  const V3 dir = radial(a);
  if (cuckoo) {
    const bool basal = t < 0.1;
    const V3 end = at(base, a, length * 0.8, rise);
    draw.tube(base, end, max(0.0019, line * 0.6), max(0.0008, line * 0.35), stalk, 4);
    for (int j = 0; j <= 4; j++) {
      const V3 joint = end.lerp(base, j * 0.2);
      const int sides = j ? 1 : 0;
      for (int side = -sides; side <= sides; side += 2)
        draw.blade(joint, up, radial(a + side * (1 + 0.11 * j)), length * (basal ? 0.21 : 0.36),
                   width * (basal ? 1 : 0.32), rise * 0.32, length * 0.048, colour,
                   {.shape = 0.46, .flare = 0.72, .rows = 5, .cols = 3, .torsion = 0.61 * sin(j + a)});
    }
    return;
  }
  if ((stock || dragon) && t < 0.23) {
    draw.compassLeaf(base, dir, length, width, std::atan2(length, rise), colour);
    return;
  }
  if (turkish && t < 0.45) {
    // The arrow-like terminal lobe is much larger than the backward pointing pairs.
    const V3 mid = at(base, a, length * 0.41, rise * 0.55);
    draw.tube(base, mid, 0.0028, 0.002, stalk, 4);
    for (int j = 1; j <= 3; j++)
      for (int side : {-1, 1})
        draw.blade(base.lerp(mid, j / 3.0), up, radial(a + side * 1.87), width * (0.51 + j * 0.22),
                   width * 0.28, rise * 0.09, width * 0.12, colour, {.serration = 0.19});
    draw.blade(mid, up, dir, length * 0.59, width, rise * 0.45, length * 0.06, colour,
               {.serration = 0.13, .flare = -1.3, .ripple = 0.15, .rows = 16});
    return;
  }
  const double petiole = honesty || (woad && t < 0.16) ? length * 0.26 : 0;
  const V3 start = at(base, a, petiole, petiole * 0.56);
  if (petiole) draw.tube(base, start, max(0.0026, line * 0.74), max(0.0017, line * 0.58), stalk, 4);
  if (honesty)
    for (int side : {-1, 1})
      draw.blade(start, up, radial(a + side * 1.27), width, width * 0.55, 0.22 * width, 0, colour,
                 {.serration = 0.14, .shape = 0.48, .fold = 0.21, .rows = 10});
  if (woad && !petiole)
    for (int side : {-1, 1})
      draw.blade(start, up, radial(a + 2.4 * side), width, width * 0.45, -0.75 * width, 0, colour,
                 {.rows = 4, .cols = 2});
  draw.blade(start, up, dir, length - petiole, dragon ? width * 0.5 : width, rise - petiole * 0.56,
             length * 0.13, colour,
             {.serration = weld || woad || stock ? 0 : honesty ? 0.15 : 0.12,
              .shape = honesty ? 0.39 : weld ? 0.43 : 0.78,
              .fold = 0.26,
              .flare = honesty ? -1.64 : woad && petiole ? 0.9 : -0.25,
              .ripple = weld ? 0.35 : 0.12,
              .rows = 18,
              .phase = a,
              .torsion = 0.55 * sin(a)});
}

void Mustard::fruit(const V3& base, double a, double r) {
  if (honesty || dragon) {
    const double radius = r * (honesty ? (seed ? 1.28 : 0.8) : 1.07);
    const V3 centre = at(base, a, radius * 0.32, radius * 0.91);
    const V3 normal = radial(a + PI / 2);
    draw.bead(centre, normal, radius, radius * 0.12, pod, honesty ? 16 : 7, 4);
    if (honesty && !dry)
      for (int i = -1; i <= 1; i++)
        draw.bead(at(centre, a, radius * 0.48 * i, radius * sin(i * 2 + a) * 0.38), normal,
                  radius * 0.15, radius * 0.17, pod * 0.63, 6, 3);
  } else if (woad) {
    draw.blade(base, radial(a + PI / 2), up, -r * 4.5, r * 0.86, 0, 0.24 * r, pod,
               {.shape = 0.51, .fold = 0.35, .flare = 1.18, .rows = 6});
  } else if (turkish || weld) {
    draw.bead(base + up * (r * 0.55), up, r * 0.65, r * 0.85, pod, 8, 4, turkish ? "lemon" : "ribbed");
  } else {
    const double length = r * (cuckoo ? 3.4 : stock ? 4.4 : 5.3);
    const V3 end = at(base, a, length * (cuckoo ? 0.22 : 0.64), length * 0.78);
    draw.tube(base, end, r * 0.1, r * 0.054, pod, 5);
    if (stock)
      for (int side : {-1, 1})
        draw.tube(end, at(end, a + side * 1.1, 0.22 * r, 0.29 * r), 0.054 * r, 0.012 * r, pod, 3);
  }
}

void Mustard::floret(const V3& base, double a, double r, double tilt, const Colour& colour) {
  const V3 axis = up.turned(radial(a + PI / 2), tilt);
  const Frame around(axis);
  const V3 throat = base + axis * (r * (stock ? 0.8 : 0.26));
  draw.tube(base, throat, r * 0.13, r * 0.24, stalk, 5);
  draw.bead(throat, axis, r * 0.24, r * 0.19, core, 6, 3);
  for (int j = 0; j < 4; j++)
    draw.blade(throat, axis, around(a + j * PI / 2), r, r * (stock ? 0.203 : cuckoo ? 0.49 : 0.406),
               r * (0.17 + 0.1 * sin(a + j)), -0.09 * r, colour,
               {.panel = 1,
                .shape = stock ? 0.75 : 0.51,
                .flare = stock ? 0.68 : 1.08,
                .ripple = stock ? 0.32 : 0.094,
                .rows = small ? 4 : 7,
                .cols = small ? 2 : 4,
                .phase = a + j,
                .torsion = stock ? 0.55 : 0.12,
                .tip_colour = tips});
  if (small) return;
  for (int j = 0; j < 6; j++) {
    const V3 tip = throat + around(j * PI / 3) * (r * 0.16) + axis * (r * (j % 3 ? 0.28 : 0.19));
    draw.tube(throat, tip, r * 0.025, r * 0.017, colour, 3);
    draw.bead(tip, axis, r * 0.052, r * 0.092, core, 4, 3);
  }
}

// Weld carries a fan of divided petals above a cushion of yellow anthers.
void Mustard::weldFlower(const V3& base, double a, double r) {
  draw.bead(base, radial(a), r * 0.83, r * 0.66, core, 7, 4, "ribbed");
  for (int j = -2; j <= 2; j++)
    draw.blade(base, up, radial(a + 0.6 * j), r, r * 0.19, r * (1.3 - j * j * 0.18), 0, tips,
               {.panel = 1, .rows = 3, .cols = 2});
}

void Mustard::raceme(const V3& base, double a, double scale) {
  const double length = (1 - stature) * scale;
  // Reserve space above the rachis for the long upright siliques.
  const bool upright = seed && !honesty && !weld && !small;
  const V3 tip = at(base, a, length * (dragon ? 0.35 : 0.17), length * (upright ? 0.49 : 0.94));
  const double girth = max(line, weld ? 0.0026 : 0.0019);
  if (!weld) draw.tube(base, tip, girth, girth * 0.69, stalk, 5);
  const int count = int(rounded(s.number("count") * scale * vary(0.24)));
  const double fruit_zone = dragon ? 0.69 : weld ? 0.34 : honesty ? 0.06 : 0;
  const double reach = weld ? 0.006 : dragon ? 0.016 : woad ? 0.019 : turkish ? 0.022 : stock ? 0.046 : 0.038;
  const Colour throat = tips.lerp(Colour("#fffadc"), small ? 0.12 : stock ? 0.76 : 0.38);
  V3 previous = base;
  for (int j = 0; j < count; j++) {
    const double t = double(j) / count;
    const double b = a + turn * j;
    V3 joint = base.lerp(tip, t);
    if (weld) {
      joint += radial(a) * (length * (0.16 * std::pow(t, 9) - 0.14 * t));
      const double width = girth * (1 - 0.5 * t);
      if (j) draw.tube(previous, joint, width, width, stalk, 5);
      previous = joint;
    }
    const double r = size * vary(0.3) * (0.87 + 0.13 * scale);
    const bool pod_here = seed || (!buds && t < fruit_zone);
    const bool bud = buds || t > (weld || small ? 0.89 : 0.78);
    const double spread = reach * (bud && !seed ? 0.47 : 1) * (1 - 0.65 * t * t) * vary();
    // Leave room for the broad mature pods on the extended flowering shoot.
    if (seed && honesty && j % 2) continue;
    const double rise = weld ? 0.004 : pod_here ? spread * 0.36 : spread * (0.58 + 0.49 * t);
    const V3 end = at(joint, b, spread, rise);
    draw.tube(joint, end, max(0.001, 0.47 * line), max(0.00065, 0.26 * line), stalk, 4);
    if (pod_here) fruit(end, b, r);
    else if (bud) {
      draw.bead(end, up, r * 0.34, r * 0.61, stalk, 6, 3);
      draw.bead(end + up * (r * 0.4), up, r * 0.27, r * 0.36, tips, 5, 3);
    } else if (weld) weldFlower(end, b, max(r, line * 1.65));
    else floret(end, b, max(r, line * 2.05), 1.36 - 1.17 * t, throat);
  }
}

void Mustard::grow() {
  const double density = p.density * (p.variant == "sparse" ? 0.5 : p.variant == "peak" ? 1.4 : 1);
  const int count = density ? max(1, int(rounded(s.number("stems") * density))) : 0;
  const double phase = random() * 2 * PI;
  const int branches = weld || cuckoo ? 0 : woad || dragon ? 5 : turkish || honesty ? 3 : stock ? 2 : 1;
  const int nodes = weld ? 24 : cuckoo ? 7 : 12;
  const auto girth = [&](double t) { return max(line, (cuckoo ? 0.0032 : 0.0058) * (1 - 0.57 * t)); };
  for (int i = 0; i < count; i++) {
    const double a = phase + turn * i + 0.26 * random();
    const double height = stature * (i ? 0.68 + 0.29 * random() : 1);
    const double spread = p.spread * std::sqrt((i + 0.12) / count) * (stock || cuckoo ? 0.72 : 0.44);
    const double bend = p.spread * 0.19 * (random() - 0.5);
    const auto stem = [&](double t) {
      V3 point = radial(a) * (spread * (0.13 + 0.87 * t));
      point += radial(a + PI / 2) * (bend * sin(t * PI));
      point.y = height * t;
      if (p.variant == "windswept") point.x = point.x * (1 - 0.27 * t) + 0.21 * t * t * p.spread;
      point.x += p.lean * point.y;
      return point;
    };
    if (woad || cuckoo || turkish || weld)
      for (int j = 1; j <= (cuckoo ? 3 : 2); j++) {
        const double scale = vary(0.25);
        foliage(stem(0.021), a - j * turn, 0.03, scale);
      }
    for (int j = 0; j < nodes; j++) {
      const double t = double(j) / nodes, next = double(j + 1) / nodes;
      draw.tube(stem(t), stem(next), girth(t), girth(next), stalk, 6);
      if (j < nodes * (woad || dragon || cuckoo ? 0.61 : 0.9)) {
        const V3 base = stem(t + 0.016 + 0.04 * random());
        const double angle = a + turn * j + 0.44 * random();
        foliage(base, angle, t);
      }
    }
    raceme(stem(1), a, 1);
    for (int j = 0; j < branches; j++) {
      const double b = a + turn * (j + 1);
      const double t = (stock ? 0.22 : 0.46) + 0.39 * j / branches;
      const V3 start = stem(t);
      const double reach = p.spread * ((dragon ? 0.51 : 0.41) - 0.21 * j / branches) * vary(0.3);
      const double rise = height * (1 - t) * (woad ? 0.78 + 0.19 * random() : 0.56 + 0.37 * random());
      const V3 end = at(start, b, reach, rise);
      const V3 elbow = start.lerp(end, 0.55) + radial(b) * (0.06 * p.spread);
      draw.tube(start, elbow, max(line, 0.003), max(line, 0.0021), stalk, 5);
      draw.tube(elbow, end, max(line, 0.0021), max(line, 0.0016), stalk, 5);
      foliage(elbow, b, t, 0.48);
      raceme(end, b, 0.81);
      if (small) {
        const V3 fork = at(elbow, b + 1.62, 0.18 * p.spread, (end.y - elbow.y) * 0.9);
        draw.tube(elbow, fork, max(line, 0.0017), max(line, 0.0011), stalk, 4);
        raceme(fork, b + 1.62, 0.69);
      }
    }
  }
}

}  // namespace

void drawUkMustards(const Recipe& p, const Row& s, Sink& sink, Random& random, bool is_picture) {
  // Each projected card uses half the atlas width. Keep the stem at least one texel wide.
  const double line = is_picture ? 2.4 * s.number("spread") / p.resolution : 0;
  Mustard{p, s, random, Surfaces(sink, p), line}.grow();
}

}  // namespace treegen
