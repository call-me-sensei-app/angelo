// Compound umbels, marjoram spikes and garlic cress racemes. Ported from plants/countries/uk-umbels.js.
#include "plants/directions.hpp"
#include "plants/flowers.hpp"
#include "plants/surfaces.hpp"
#include "table.hpp"

namespace treegen {
namespace {

using std::max, std::min, std::sin, std::sqrt;

const Frame radial(up);

V3 at(const V3& base, double angle, double reach, double rise) {
  return base + radial(angle) * reach + up * rise;
}

struct Umbels {
  const Recipe& p;
  const Row& s;
  Surfaces draw;
  Random& random;

  bool fennel = p.species == "Fennel", cicely = p.species == "Sweet Cicely";
  bool marjoram = s.is("form", "lip"), cress = s.is("form", "raceme");
  bool dry = p.variant == "dry", ripe = p.variant == "ripe", buds = p.variant == "buds" || p.variant == "young";
  int rank = marjoram || cress ? 0 : fennel || cicely ? 2 : 1;
  int count = int(s.number("count"));
  double size = s.number("size"), blade_length = s.number("bladeLength"), blade_width = s.number("bladeWidth");
  double fade = dry ? 0.9 : p.variant == "faded" ? 0.48 : ripe ? 0.26 : 0;
  Colour leaf = Colour(p.leaf).lerp(Colour("#b49351"), fade);
  Colour tips = Colour(p.tips).lerp(Colour("#e3bc8b"), fade);
  Colour core = Colour(s.text("core")).lerp(Colour("#815632"), fade);
  Colour stalk = leaf.lerp(Colour(marjoram ? "#7b3549" : "#bdd681"), marjoram ? 0.7 : 0.31);

  double vary(double range = 0.57) { return 1 + (random() - 0.5) * p.variation * range; }

  void foliage(const V3& base, double angle, double length, double rise, int divisions);
  void floret(const V3& point, double angle, double r, double tilt);
  void spike(const V3& base, double angle, double r);
  void raceme(const V3& base, double angle, double r);
  void umbel(const V3& base, double angle, double r);
  void head(const V3& base, double angle, double r) {
    if (marjoram) spike(base, angle, r);
    else if (cress) raceme(base, angle, r);
    else umbel(base, angle, r);
  }
  void grow();
};

// Paired pinnae diminish towards a terminal leaflet. The second division carries fine threads in fennel
// and deeply cut lobes in cicely.
void Umbels::foliage(const V3& base, double angle, double length, double rise, int divisions) {
  if (divisions) {
    const V3 end = at(base, angle, length * 0.76, rise);
    draw.tube(base, end, divisions == rank ? 0.0026 : 0.0013, 0.0006, stalk, 4);
    const int pairs = fennel || divisions == 2 ? 4 : 3;
    for (int j = 0; j <= pairs; ++j) {
      const double t = 1 - 0.76 * j / pairs;
      const V3 joint = base.lerp(end, t);
      const double span = length * (0.27 + (rank == 2 ? 0.34 : 0.16) * (1 - t));
      for (int sign = j ? -1 : 0; sign <= 1; sign += 2) {
        const double direction = angle + sign * (1.4 - 0.62 * t) * vary();
        const double lift = span * ((fennel ? 0.9 : 0.36) + random() - 0.5);
        foliage(joint, direction, span, lift, divisions - 1);
      }
    }
    return;
  }
  const double width = blade_width * min(1.0, length / (rank ? 0.052 : blade_length * 0.81));
  const Colour colour = leaf * vary();
  const double twist = 1.4 * (random() - 0.5);
  draw.blade(base, up, radial(angle), length, fennel ? blade_width : width, rise, length * 0.15, colour,
             {.serration = cicely ? 0.48 : rank == 1 ? 0.13 : 0,
              .shape = fennel ? 0.25 : cress ? 0.47 : 0.61,
              .flare = cress ? (base.y < 0.18 ? 0.55 : -1.45) : -0.32,
              .rows = fennel ? 3 : cicely ? 8 : 10,
              .cols = rank ? 2 : 4,
              .torsion = twist});
}

// Open along the pedicel, with the lower lip facing away from the stalk.
void Umbels::floret(const V3& point, double angle, double r, double tilt) {
  const V3 side = radial(angle);
  const V3 axis = (side * tilt + up).normalized();
  const V3 outward = (side - axis * (axis.dot(side) / axis.lengthSq())).normalized();
  draw.bead(point, axis, 0.25 * r, 0.27 * r, core, 5, rank ? 2 : 3);
  const int petals = cress ? 4 : 5;
  const BladeStyle petal{.panel = 1, .shape = 0.45, .flare = 1.22, .rows = rank ? 3 : 6, .cols = 2};
  for (int j = 0; j < petals; ++j) {
    const V3 dir = outward.turned(axis, 2 * PI * j / petals);
    const bool upper = marjoram && (j == 2 || j == 3);
    draw.blade(point, axis, dir, upper ? 0.54 * r : r, r * (marjoram ? 0.45 : 0.35),
               r * (upper ? 0.95 : fennel ? 0.54 : 0.2), -0.08 * r, tips, petal);
    if (upper) {
      const V3 anther = point + dir * (r * 0.42) + axis * (r * 1.46);
      draw.tube(point, anther, 0.00046, 0.00029, tips, 3);
      draw.bead(anther, up, 0.00094, 0.00063, tips, 5, 3);
    }
  }
}

void Umbels::spike(const V3& base, double angle, double r) {
  const Colour tip = dry ? core : tips.lerp(core, 0.79);
  const BladeStyle style{.shape = 0.58, .fold = 0.45, .rows = 5, .cols = 3, .tip_colour = tip};
  draw.bead(base, up, 0.52 * r, 0.68 * r, core, 9, 5, "cone");
  for (int j = 0; j < 4; ++j) {
    const V3 bud = at(base, angle + turn * j, r * 0.21, r * (0.62 + j * 0.06));
    draw.bead(bud, up, r * 0.19, r * 0.33, tip, 6, 4);
  }
  for (int j = 0; j < count; ++j) {
    const double a = angle + turn * j;
    const V3 bract = at(base, a, 0.42 * r, r * (double(j) / count - 0.52));
    draw.bead(bract, up, 0.29 * r, 0.39 * r, core, 6, 3);
    draw.blade(at(bract, a, -0.15 * r, -0.32 * r), up, radial(a), 0.54 * r, 0.37 * r, 0.77 * r, -0.14 * r,
               core, style);
    const V3 lip = at(bract, a, 0.34 * r, r * 0.65 * vary());
    if (buds || dry) continue;
    draw.tube(bract, lip, r * 0.15, r * 0.19, tips, 6);
    floret(lip, a, r * 0.39, 0.82 - 0.59 * j / count);
  }
}

void Umbels::raceme(const V3& base, double angle, double r) {
  draw.tube(base, base + up * (8 * r), 0.0021, 0.0007, stalk, 4);
  for (int j = 0; j < count; ++j) {
    const double a = angle + turn * j;
    const bool pod = dry || (!buds && j < 3);
    const V3 joint = base + up * (r * j * 0.8);
    const V3 end = at(joint, a, r * (3 - 0.22 * j), pod ? -0.45 * r : r * (2 + 0.53 * (9 - j)));
    draw.tube(joint, end, 0.0011, 0.0007, stalk, 3);
    if (pod) draw.bead(end, radial(a), r * 0.87, 0.16 * r, stalk, 9, 3);
    else if (buds || j > 7) draw.bead(end, up, r * 0.41, r * 0.55, stalk, 5, 3);
    else floret(end, a, r, 1.13 - 0.1 * j);
  }
}

void Umbels::umbel(const V3& base, double angle, double r) {
  const int rays = int(rounded(count * r / size));
  const Colour centre = ripe ? Colour("#a18b45") : dry ? core : buds ? stalk : tips;
  const double length = r * (dry && cicely ? 0.18 : 0.08);
  for (int j = 0; j < rays; ++j) {
    const double a = angle + turn * j;
    const double t = sqrt((j + 0.5) / rays);
    const V3 joint = at(base, a, r * t * (buds ? 0.45 : 1), r * (1 - 0.34 * t * t) * vary());
    draw.tube(base, joint, 0.0011, 0.0007, stalk, 3);
    if (rank == 1)
      draw.blade(base, up, radial(a), r * 0.32, 0.0015, -0.004, 0.002, leaf, {.rows = 4, .cols = 2});
    for (int k = 0; k < 7; ++k) {
      const double b = a + turn * k;
      const V3 end = at(joint, b, 0.08 * r * sqrt(k), r * (0.24 - 0.018 * k));
      draw.tube(joint, end, 0.00055, 0.00035, stalk, 3);
      if (ripe || dry || buds || k < 2) draw.bead(end, up, r * 0.056, length, centre, 5, 3);
      else floret(end, b, r * (fennel ? 0.082 : 0.105), 0.1 * k);
    }
  }
}

void Umbels::grow() {
  const double density = p.density * (p.variant == "sparse" ? 0.5 : p.variant == "peak" ? 1.45 : 1);
  const int stems = density ? max(1, int(rounded(s.number("stems") * density))) : 0;
  // A stem narrower than one texel can disappear on small cards.
  const double line = p.detail == "balanced" ? 2.15 * s.number("spread") / p.resolution : 0;
  const double phase = random() * 2 * PI;
  const double drift = p.variant == "windswept" ? 0.21 * p.spread : 0;
  const int nodes = marjoram ? 12 : 9;
  const auto girth = [&](int j) { return max(line, 0.0055 - 0.003 * j / nodes); };
  for (int i = 0; i < stems; ++i) {
    const double a = phase + turn * i + 0.34 * random();
    const double spread = p.spread * sqrt((i + 0.1) / stems) * vary(0.28);
    const double height = s.number("stature") * (i ? 0.67 + 0.31 * random() : 1);
    const double bend = 0.085 * (random() - 0.5);
    const auto stem = [&](double t) {
      V3 point = radial(a) * (spread * (0.12 + 0.43 * t + 0.09 * sin(PI * t)));
      point += radial(a + PI / 2) * (bend * sin(PI * t));
      point.y = height * t;
      point.x += p.lean * height * t + drift * t * t;
      return point;
    };
    for (int j = 0; j < nodes; ++j) {
      const double t = double(j) / nodes;
      draw.tube(stem(t), stem(double(j + 1) / nodes), girth(j), girth(j + 1), stalk, marjoram ? 4 : 6);
      if (j >= nodes - 2) continue;
      const double length = blade_length * (1 - (marjoram ? 0.53 : 0.87) * t) * vary(0.22);
      const double angle = a + j * (marjoram ? PI / 2 : turn);
      const V3 node = stem(0.036 + t);
      const double rise = length * (0.04 + 0.44 * t + 0.42 * random());
      foliage(node, angle, length, rise, j > 4 ? min(rank, 1) : rank);
      if (marjoram) foliage(node, angle + PI, length, rise, rank);
    }
    const V3 top = stem(1);
    head(top, a, size);
    for (int side : {-1, 1}) {
      const V3 joint = stem(marjoram ? 0.7 : 0.6 + side * 0.09);
      const double direction = a + side * 1.36 * vary();
      const double reach = p.spread * 0.27 * vary(0.32);
      const double rise = (top.y - joint.y) * (0.64 + 0.3 * random());
      const V3 branch = at(joint, direction, reach, rise);
      const V3 elbow = joint.lerp(branch, 0.64) + radial(direction) * 0.026;
      draw.tube(joint, elbow, max(line, 0.003), max(line, 0.0024), stalk, 5);
      draw.tube(elbow, branch, max(line, 0.0024), max(line, 0.0017), stalk, 5);
      foliage(elbow, direction, blade_length * 0.36, 0.037, min(1, rank));
      if (marjoram) foliage(elbow, direction + PI, 0.034, 0.026, rank);
      head(branch, a + side, size * 0.79);
    }
  }
}

}  // namespace

void drawUkUmbels(const Recipe& p, const Row& s, Sink& sink, Random& random, bool /*is_picture*/) {
  Umbels{p, s, Surfaces(sink, p), random}.grow();
}

}  // namespace treegen
