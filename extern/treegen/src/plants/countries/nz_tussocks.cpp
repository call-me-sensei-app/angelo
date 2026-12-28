// Tussocks, sedges and rushes of New Zealand. Lengths are metres on a plant of its natural height. Ported from the
// tussocks in plants/countries/new-zealand/scrub-models.js.
#include "plants/directions.hpp"
#include "plants/flowers.hpp"
#include "table.hpp"

namespace treegen {
namespace {

using std::cos, std::max, std::min, std::pow, std::sin, std::sqrt;

// From the foot of a blade to its tip.
struct Tones {
  Colour from, to;
  Tones(const Colour& from, const Colour& to) : from(from), to(to) {}
  Tones(std::string_view from, std::string_view to) : from(from), to(to) {}
};

struct Range {
  double low, high;
  double at(double t) const { return low + (high - low) * t; }
};

struct RibbonStyle {
  int rows = 7, cols = 1, panel = 0;
  double bow = 1.7;  // the larger, the closer to the tip it bends
  double fold = 0, taper = 0.62;  // where it starts to grow narrow
  double low = 0.72;              // the light at its foot
  double twist = 0, sway = 0, light = 1;
};

struct Clump {
  double root;
  Range tilt, bend, length;
  double half;  // of the width of a blade
  std::vector<Tones> palette;
  std::optional<Colour> dead{};  // the old blades lie lowest and are bleached
  double dead_share = 0.1, twist = 1.4, spread = 1.4;
  V3 place{};
  double lean = 0, lean_to = 0;
  RibbonStyle style{};
};

// One of the rings that a stalk is drawn through.
struct Ring {
  double t, radius;
  Colour colour;
  double light = 1;
};

struct StalkStyle {
  int sides = 3;
  double bow = 1.7, sway = 0;
};

struct Panicle {
  double length, open;  // `open` is the reach of its side branches
  int tiers, each, grains;
  double grain_length, grain_radius;
  Colour stem, colour;
  double radius, droop = 0.6;
};

class Tussock {
 public:
  Tussock(const Recipe& p, const Row& s, Sink& sink, Random& random, bool is_picture)
      : p_(p),
        sink_(sink),
        random_(random),
        height_(p.height * (!is_picture && p.variant == "short" ? 0.58 : 1) / s.number("height")),
        width_(height_ * p.spread / s.number("spread")),
        wind_(p.lean + (p.variant == "windswept" ? 0.24 : 0)),
        // Fine strokes must stay about a texel wide on the cards.
        line_(is_picture ? 2.3 * s.number("spread") * s.number("height") / p.resolution : 0) {
    const Colour straw("#cbb07a");
    const double faded = p.variant == "dry" ? 0.8 : p.variant == "faded" ? 0.45 : 0;
    leaf_ = Colour(p.leaf).lerp(straw, faded);
    tips_ = Colour(p.tips).lerp(straw, faded);
    phase_ = random_() * 2 * PI;
  }

  void redTussock();
  void hardTussock();
  void silverTussock();
  void pingao();
  void oioi();
  void pukio();
  void toetoe();

 private:
  bool is(std::string_view variant) const { return p_.variant == variant; }
  // How many blades and how many flowering stems there are.
  int many(int n) const { return int(rounded(n * p_.density * (is("sparse") ? 0.5 : is("lush") ? 1.25 : 1))); }
  int some(int n) const {
    return int(rounded(n * p_.density * (is("seeded") ? 1.6 : is("lush") ? 0.6 : is("sparse") ? 0.5 : 1)));
  }
  double vary(double range = 0.5) { return 1 + (random_() - 0.5) * p_.variation * range; }
  // The leaves of a dry plant all look the same.
  std::vector<Tones> palette(std::vector<Tones> usual, const Colour& dry_tips) const {
    return p_.variant == "dry" || p_.variant == "faded" ? std::vector<Tones>{{leaf_, dry_tips}} : std::move(usual);
  }
  std::vector<Tones> palette(std::vector<Tones> usual) const { return palette(std::move(usual), tips_); }

  void put(const V3& at, int panel, double u, double v, const Colour& colour);
  // Joins the last corner with the row before, `width` pieces wide.
  void join(int width) {
    const uint32_t i = sink_.count - 1, w = uint32_t(width);
    sink_.quad(i - w - 2, i - w - 1, i, i - 1);
  }

  // Leaves its root at `tilt` from upright and bends by `bend` more towards the tip. Returns where it ends.
  V3 ribbon(V3 at, double angle, double tilt, double bend, double length, double half, const Tones& tones,
            const RibbonStyle& style);
  V3 stalk(V3 at, double angle, double tilt, double bend, double length, const std::vector<Ring>& rings,
           const StalkStyle& style = {});
  // Spikelets, seeds and clusters of flowers: a short spindle along any direction, thickest at `fat`.
  void seed(const V3& base, const V3& direction, double length, double radius, const Tones& tones, double fat = 0.4);
  void clump(int count, const Clump& o);
  // An airy panicle on its culm.
  void panicle(const V3& foot, double angle, double tilt, double bend, double height, const Panicle& o);

  const Recipe& p_;
  Sink& sink_;
  Random& random_;
  double height_, width_, wind_, line_, phase_;
  Colour leaf_, tips_;
};

// Along a stem that leans over by `tilt`.
V3 leaning(double angle, double tilt) { return {sin(tilt) * cos(angle), cos(tilt), sin(tilt) * sin(angle)}; }

void Tussock::put(const V3& at, int panel, double u, double v, const Colour& colour) {
  const double y = max(0.002, at.y);
  sink_.vertex({at.x * width_ + wind_ * y * height_, y * height_, at.z * width_}, {0, 1, 0},
               0.5 + 0.25 * (panel % 2 + 0.055 + 0.89 * u), 0.5 + 0.25 * ((panel >> 1) + 0.055 + 0.89 * v), colour);
}

V3 Tussock::ribbon(V3 at, double angle, double tilt, double bend, double length, double half, const Tones& tones,
                   const RibbonStyle& o) {
  half = max(half, line_);
  double a = angle;
  for (int j = 0; j <= o.rows; j++) {
    const double t = double(j) / o.rows, lean = tilt + bend * pow(t, o.bow);
    if (j) {
      a = angle + o.sway * t;
      at += leaning(a, tilt + bend * pow(t - 0.5 / o.rows, o.bow)) * (length / o.rows);
      at.y = max(at.y, 0.004);
    }
    const double w = half * (t < o.taper ? 0.72 + 0.28 * sin(PI / 2 * min(1.0, t * 4))
                                         : max(0.06, 1 - pow((t - o.taper) / (1 - o.taper), 1.6)));
    const double roll = o.twist * (0.4 + t);
    // The way its upper face looks, and across the blade.
    const V3 normal{-cos(lean) * cos(a), sin(lean), -cos(lean) * sin(a)};
    const V3 across = V3{-sin(a), 0, cos(a)} * cos(roll) + normal * sin(roll);
    const Colour colour = tones.from.lerp(tones.to, pow(t, 1.3));
    const double light = o.light * (o.low + (1.08 - o.low) * sqrt(t));
    for (int i = 0; i <= o.cols; i++) {
      const double q = 2.0 * i / o.cols - 1;
      put(at + across * (q * w) + normal * (o.fold * w * std::abs(q)), o.panel, double(i) / o.cols, t,
          colour * (light * (o.cols > 1 && !q ? 1.14 : 1)));
      if (i && j) join(o.cols);
    }
  }
  return at;
}

V3 Tussock::stalk(V3 at, double angle, double tilt, double bend, double length, const std::vector<Ring>& rings,
                  const StalkStyle& o) {
  double last = 0;
  bool is_first = true;
  for (const Ring& ring : rings) {
    const double t = ring.t, a = angle + o.sway * t, lean = tilt + bend * pow(t, o.bow);
    at += leaning(a, tilt + bend * pow((t + last) / 2, o.bow)) * (length * (t - last));
    last = t;
    const double r = max(ring.radius, line_ * 0.8);
    const V3 side{-sin(a), 0, cos(a)}, normal{-cos(lean) * cos(a), sin(lean), -cos(lean) * sin(a)};
    for (int i = 0; i <= o.sides; i++) {
      const double q = i * 2 * PI / o.sides;
      put(at + side * (cos(q) * r) + normal * (sin(q) * r), 0, double(i) / o.sides, t, ring.colour * ring.light);
      if (i && !is_first) join(o.sides);
    }
    is_first = false;
  }
  return at;
}

void Tussock::seed(const V3& base, const V3& direction, double length, double radius, const Tones& tones, double fat) {
  radius = max(radius, line_);
  const V3 d = direction.normalized(), level{-d.z, 0, d.x};
  const V3 u = level.length() < 0.01 ? V3{1, 0, 0} : level.normalized(), v = d.cross(u);
  constexpr int sides = 3;
  for (int j = 0; j < 3; j++) {
    const double t = j == 1 ? fat : j / 2, w = radius * (j == 1 ? 1 : j ? 0.08 : 0.3);
    const Colour colour = tones.from.lerp(tones.to, t) * (0.8 + 0.26 * t);
    for (int i = 0; i <= sides; i++) {
      const double q = i * 2 * PI / sides;
      put(base + d * (length * t) + u * (cos(q) * w) + v * (sin(q) * w), 3, double(i) / sides, t, colour);
      if (i && j) join(sides);
    }
  }
}

void Tussock::clump(int count, const Clump& o) {
  RibbonStyle style = o.style;
  for (int i = 0; i < count; i++) {
    const double q = (i + random_()) / count, a = phase_ + i * turn + 0.5 * (random_() - 0.5);
    const double r = o.root * sqrt(q) * (0.7 + 0.5 * random_()), length = o.length.at(random_());
    const bool is_dead = o.dead && random_() < o.dead_share * (0.3 + 1.6 * q);
    const Tones& living = o.palette[size_t(random_() * double(o.palette.size()))];
    double tilt = o.tilt.at(pow(q, o.spread)) + 0.12 * (random_() - 0.5);
    if (is_dead) tilt += 0.3;
    tilt += o.lean * cos(a - o.lean_to);
    const double bend = o.bend.at(random_()) * (0.55 + 0.6 * q), half = o.half * (0.75 + 0.5 * random_());
    style.twist = o.twist * (2 * random_() - 1);
    style.sway = 0.5 * (random_() - 0.5);
    style.light = vary(0.75);
    ribbon(o.place + ray(a, r), a, tilt, bend, length * (is_dead ? 0.8 : 1), half,
           is_dead ? Tones(*o.dead, *o.dead) : living, style);
  }
}

void Tussock::panicle(const V3& foot, double angle, double tilt, double bend, double height, const Panicle& o) {
  const double r = o.radius;
  stalk(foot, angle, tilt, bend, height,
        {{0, r * 1.5, o.stem, 0.8}, {0.35, r * 1.3, o.stem}, {0.7, r, o.stem}, {1, r * 0.5, o.colour}}, {.bow = 2});
  // Follows the same curve again, to seat each branch on the culm.
  constexpr int steps = 48;
  const double first = 1 - o.length / height;
  V3 node = foot;
  for (int i = 0, j = 0; i < steps; i++) {
    node += leaning(angle, tilt + bend * square((i + 0.5) / steps)) * (height / steps);
    for (; j < o.tiers && first + (1 - first) * (double(j) / o.tiers) <= double(i + 1) / steps; j++)
      for (int m = 0; m < o.each; m++) {
        const double a = angle + j * turn + m * 2 * PI / o.each + random_();
        const double reach = o.open * (1 - 0.72 * j / o.tiers) * vary(0.8);
        const V3 end = ribbon(node, a, 0.45 + 0.35 * random_(), o.droop, reach, r * 0.45, {o.stem, o.colour},
                              {.rows = 2, .panel = 3, .taper = 0.9});
        for (int q = 0; q < o.grains; q++) {
          const double x = cos(a) + 0.8 * (random_() - 0.5), z = sin(a) + 0.8 * (random_() - 0.5);
          seed(node + (end - node) * (1 - q * 0.27), {x, 1.1 - o.droop, z}, o.grain_length * vary(), o.grain_radius,
               {o.colour, o.colour});
        }
      }
  }
}

// Tall, flowing and copper red, with bleached tips as thin as threads.
void Tussock::redTussock() {
  clump(many(1500), {.root = 0.16,
                     .tilt = {0.02, 0.74},
                     .bend = {0.6, 1.7},
                     .length = {0.85, 1.4},
                     .half = 0.0027,
                     .palette = palette({{leaf_, tips_},
                                         {leaf_, Colour("#d39a55")},
                                         {"#b5662f", "#e0b070"},
                                         {"#9a5a2c", "#cc8544"},
                                         {"#9a7f3f", "#d8b06c"}}),
                     .dead = Colour("#d3b483"),
                     .dead_share = 0.16,
                     .lean = 0.16,
                     .lean_to = phase_,
                     .style = {.rows = 8, .bow = 2.1, .taper = 0.5, .low = 0.5}});
  for (int i = 0; i < some(7); i++) {
    const double a = phase_ + 1 + i * turn, tilt = 0.1 + 0.3 * random_(), height = 1.28 + 0.2 * random_();
    panicle(ray(a, 0.06), a, tilt, 0.55, height,
            {0.28, 0.09, 9, 2, 2, 0.012, 0.0016, Colour("#b98d50"), Colour("#dcc190"), 0.0014});
  }
}

// Knee high, wiry and stiff: straight brown needles in a narrow brush.
void Tussock::hardTussock() {
  clump(many(950), {.root = 0.075,
                    .tilt = {0, 0.86},
                    .bend = {0.02, 0.34},
                    .length = {0.3, 0.52},
                    .half = 0.0012,
                    .palette = palette({{leaf_, tips_},
                                        {"#7f7236", "#b5974f"},
                                        {"#6c6f35", "#a48f4a"},
                                        {"#94733a", "#c9a565"}}),
                    .dead = Colour("#a98f61"),
                    .dead_share = 0.2,
                    .spread = 0.9,
                    .style = {.rows = 4, .bow = 1.4, .taper = 0.55, .low = 0.45}});
  for (int i = 0; i < some(24); i++) {
    const double a = phase_ + 1 + i * turn;
    panicle(ray(a, 0.04), a, 0.05 + 0.5 * sqrt(i / 24.0), 0.2, 0.62 + 0.2 * random_(),
            {0.15, 0.02, 22, 1, 2, 0.0115, 0.0012, Colour("#ad8f50"), Colour("#cfb278"), 0.0008, -0.3});
  }
}

// Waist high, soft and shining: fine pale blades that arch over at the tip.
void Tussock::silverTussock() {
  clump(many(1500), {.root = 0.12,
                     .tilt = {0.02, 0.66},
                     .bend = {0.75, 1.75},
                     .length = {0.58, 0.98},
                     .half = 0.0018,
                     .palette = palette({{leaf_, tips_},
                                         {leaf_, Colour("#dcdab0")},
                                         {"#8a9b5c", "#dfe0bc"},
                                         {"#b7ab6c", "#f1e8c6"},
                                         {"#6f8a49", "#bcc792"}}),
                     .dead = Colour("#e3d8b2"),
                     .dead_share = 0.2,
                     .lean = -0.1,
                     .lean_to = phase_,
                     .style = {.rows = 8, .bow = 2.3, .taper = 0.45, .low = 0.55}});
  for (int i = 0; i < some(20); i++) {
    const double a = phase_ + 1 + i * turn;
    panicle(ray(a, 0.06), a, 0.04 + 0.34 * sqrt(i / 20.0), 0.45, 0.86 + 0.2 * random_(),
            {0.22, 0.085, 8, 2, 3, 0.009, 0.0016, Colour("#c6bd83"), Colour("#eadfbd"), 0.0009, 0.5});
  }
}

// Orange tufts on creeping stems. The ends of the leaves curl over like wire.
void Tussock::pingao() {
  const std::vector<Tones> leaves = palette({{leaf_, tips_},
                                             {leaf_, tips_},
                                             {"#8f8a22", "#dd8d1f"},
                                             {"#6f8427", "#c9a02c"},
                                             {"#c8741a", "#e9a63c"}});
  const Colour stem("#a68a35"), brown("#5a3423"), rust("#a87148"), chaff("#d0a873");
  const int tufts = max(1, many(15));
  for (int i = 0; i < tufts; i++) {
    const double a = phase_ + i * turn, r = 0.4 * sqrt((i + 0.1) / tufts);
    const V3 foot = ray(a, r);
    clump(58, {.root = 0.045,
               .tilt = {0.05, 1.12},
               .bend = {0.9, 3.3},
               .length = {0.42, 0.84},
               .half = 0.003,
               .palette = leaves,
               .dead = Colour("#b98a4a"),
               .dead_share = 0.12,
               .twist = 0.8,
               .place = foot,
               .lean = 0.34 * (r / 0.4),
               .lean_to = a,
               .style = {.rows = 10, .cols = 2, .bow = 3, .fold = 0.7, .taper = 0.3, .low = 0.55}});
    if (i >= some(9)) continue;
    // The dark head winds up the stalk between long leafy bracts.
    const double height = 0.52 + 0.16 * random_(), tilt = 0.06 + 0.3 * (r / 0.4), head = 0.17 + 0.05 * random_();
    stalk(foot, a, tilt, 0, height + head,
          {{0, 0.003, stem, 0.7}, {0.6, 0.0028, stem}, {1, 0.0016, stem}}, {.sides = 4});
    // Its small round clusters are tufts of tiny florets that point every way.
    constexpr int knots = 17;
    for (int j = 0; j < knots; j++) {
      const double t = (j + 0.3 * random_()) / knots, q = a + j * 1.15 + 0.35 * random_(), size = 1 - 0.35 * t;
      const V3 centre = foot + leaning(a, tilt) * (height + head * t) + ray(q, 0.0068 * size);
      for (int l = 0; l < 10; l++) {
        const double e = q + (l % 5 - 2) * 0.62, lift = -0.35 + 0.28 * l + 0.3 * random_();
        seed(centre + V3{0, 0.0012 * (l - 4), 0}, {cos(e), lift, sin(e)}, 0.0125 * size * (0.75 + 0.5 * random_()),
             0.0027, {brown, l % 3 ? rust : chaff}, 0.55);
      }
      if (j % 2) continue;
      const double rise = 0.4 + 0.3 * random_(), bend = 0.7 + 0.9 * random_();
      ribbon(centre, q, rise, bend, (0.24 - 0.13 * t) * (0.7 + 0.6 * random_()), 0.0021,
             leaves[size_t(i + j) % leaves.size()], {.rows = 6, .taper = 0.2});
    }
  }
}

// Wands without leaves. A dark sheath wraps every joint.
void Tussock::oioi() {
  const Colour band("#4b2b1c"), rust("#a5673a"), grain("#a56a3e");
  const Colour greens[] = {leaf_, Colour("#87a659"), Colour("#a3a551"), Colour("#9cb581")};
  const int count = many(340);
  for (int i = 0; i < count; i++) {
    const double q = (i + random_()) / count, a = phase_ + i * turn;
    const V3 foot = ray(a, 0.29 * sqrt(q) * (0.75 + 0.4 * random_()));
    const double height = (1.02 - 0.2 * q) * (0.82 + 0.3 * random_()), tilt = 0.03 + 0.26 * q * (0.5 + random_());
    const double curl = random_(), bend = 0.15 + 0.75 * curl * random_() + 0.3 * q;
    const Colour colour = greens[i % 4].lerp(rust, 0.35 * square(random_()));
    const double w = 0.002 * (0.85 + 0.4 * random_()), shift = 0.6 * random_();
    constexpr int joints = 6;
    std::vector<Ring> rings{{0, w * 1.2, colour, 0.55}};
    for (int j = 1; j < joints; j++) {
      const double t = (j + shift - 0.4) / joints, thin = w * (1 - 0.62 * t), d = 0.021 / height;
      const double light = 0.72 + 0.4 * t;
      rings.push_back({t, thin, colour, light});
      rings.push_back({t + 0.001, thin * 1.55, band, 0.8});
      rings.push_back({t + d, thin * 1.25, band, 1.3});
      rings.push_back({t + d + 0.001, thin * 0.95, colour, light});
    }
    rings.push_back({1, w * 0.25, colour, 1.05});
    const double sway = 0.4 * (random_() - 0.5);
    stalk(foot, a, tilt, bend, height, rings, {.bow = 1.8, .sway = sway});
    // Small brown spikelets sit against the last joints of most wands.
    if (i % 5 > some(3)) continue;
    constexpr int steps = 14;
    V3 node = foot;
    for (int j = 0; j < steps; j++) {
      const double t = (j + 0.5) / steps;
      node += leaning(a + sway * t, tilt + bend * pow(t, 1.8)) * (height / steps);
      if (j < 9 || random_() < 0.2) continue;
      for (int l = 0; l < 2; l++) {
        const double e = i * 2 + j * turn + l;
        seed(node + V3{0, 0.012 * l, 0}, {cos(e) * 0.9, 1, sin(e) * 0.9}, 0.013, 0.0026, {tips_, grain});
      }
    }
  }
}

// A fountain of narrow leaves on a trunk of matted dead roots.
void Tussock::pukio() {
  constexpr double height = 0.62;
  constexpr int rows = 14, cols = 40;
  const Colour dark("#33241a"), fibre("#6b5038"), pale_fibre("#94754f");
  for (int j = 0; j <= rows; j++) {
    const double t = double(j) / rows;
    const double cap = t > 0.86 ? sqrt(max(0.0004, 1 - square((t - 0.86) / 0.14))) : 1;
    for (int i = 0; i <= cols; i++) {
      const double a = i % cols * (2 * PI / cols);
      const double cord = 0.5 + 0.5 * sin(a * 11 + 2.2 * sin(3 * t + a) + 1.3 * sin(9 * t + 4 * a));
      const double r = 0.2 + 0.05 * pow(1 - t, 3) + 0.035 * t + 0.022 * cord + 0.018 * sin(2 * a + 3 * t);
      put(ray(a, r * cap) + V3{0, height * t, 0}, 0, double(i * 4 % cols) / cols, std::fmod(t * 3, 1),
          dark.lerp(fibre, 0.15 + 0.8 * cord) * (0.55 + 0.35 * t));
      if (i && j) join(cols);
    }
  }
  // Loose roots and the feet of old leaves hang down the sides.
  for (int i = 0; i < 190; i++) {
    const double a = i * turn, y = height * (0.35 + 0.6 * random_());
    const double tilt = 2.4 + 0.3 * random_(), length = y * (0.5 + 0.6 * random_()), light = vary(0.8);
    ribbon(ray(a, 0.235) + V3{0, y, 0}, a, tilt, 0.62, length, 0.0035,
           {i % 3 ? fibre : dark, i % 4 ? fibre : pale_fibre}, {.rows = 4, .twist = random_() - 0.5, .light = light});
  }
  // The bleached skirt first, then the living crown above it.
  const Colour old("#a5713f");
  clump(many(620), {.root = 0.21,
                    .tilt = {0.85, 1.5},
                    .bend = {1.45, 1.75},
                    .length = {0.42, 0.88},
                    .half = 0.0026,
                    .palette = {{old, Colour("#c79c66")}, {"#8c6238", "#b98d58"}, {"#80713a", "#b5985a"}},
                    .twist = 0.8,
                    .spread = 0.7,
                    .place = {0, height * 0.9, 0},
                    .style = {.bow = 0.55, .taper = 0.4, .low = 0.55}});
  clump(many(1250), {.root = 0.17,
                     .tilt = {0.03, 1.05},
                     .bend = {1.7, 2.6},
                     .length = {0.68, 1.15},
                     .half = 0.0026,
                     .palette = palette({{leaf_, tips_},
                                         {leaf_, tips_},
                                         {"#4f7a2c", "#8fa448"},
                                         {"#6d8a34", "#b0a852"},
                                         {"#5b7d31", "#a88a45"}}),
                     .dead = old,
                     .dead_share = 0.05,
                     .twist = 0.9,
                     .spread = 0.85,
                     .place = {0, height * 0.92, 0},
                     .style = {.rows = 9, .bow = 1.15, .taper = 0.4, .low = 0.5}});
  // Long brown flower stems droop out between the leaves.
  const Colour stem("#8f8a45"), husk("#7c5230"), grain("#c39a63");
  for (int i = 0; i < some(18); i++) {
    const double a = phase_ + i * turn, tilt = 0.15 + 0.5 * random_(), length = 0.85 + 0.25 * random_();
    constexpr double bend = 1.7;
    V3 node = ray(a, 0.1) + V3{0, height * 0.92, 0};
    stalk(node, a, tilt, bend, length, {{0, 0.0016, stem}, {0.4, 0.0014, stem}, {0.7, 0.0011, stem}, {1, 0.0005, stem}},
          {.bow = 1.35});
    constexpr int steps = 24;
    for (int j = 0; j < steps; j++) {
      const V3 along = leaning(a, tilt + bend * pow((j + 0.5) / steps, 1.35));
      node += along * (length / steps);
      if (j < 12) continue;
      for (int l = 0; l < 2; l++)
        seed(node, along + ray(j * turn + l * PI, 0.6) + V3{0, 0.3, 0}, 0.017, 0.0032, {husk, grain});
    }
  }
}

// Tall culms bow at the top, and all of the plume hangs from one side.
void Tussock::toetoe() {
  clump(many(330), {.root = 0.24,
                    .tilt = {0.04, 0.95},
                    .bend = {0.9, 2.3},
                    .length = {1.0, 1.85},
                    .half = 0.0105,
                    .palette = palette({{leaf_, Colour("#7f9450")},
                                        {"#4d7034", "#8a9a55"},
                                        {"#668244", "#a39c5c"},
                                        {"#577a45", "#93a46a"}},
                                       Colour("#c7a86a")),
                    .dead = Colour("#b79a63"),
                    .dead_share = 0.14,
                    .twist = 0.7,
                    .style = {.rows = 11, .cols = 2, .bow = 2, .fold = 0.34, .taper = 0.3, .low = 0.5}});
  clump(many(70), {.root = 0.26,
                   .tilt = {0.9, 1.35},
                   .bend = {0.5, 1},
                   .length = {0.5, 0.95},
                   .half = 0.009,
                   .palette = {{"#a68a56", "#cdb485"}, {"#8f754a", "#bfa273"}},
                   .twist = 1.2,
                   .style = {.rows = 6, .taper = 0.2, .low = 0.55}});
  const Colour stem("#c2ad68"), joint("#a59352"), buff("#dcbd7c");
  const Colour silk[] = {tips_, Colour("#fbf1d3"), Colour("#ecd79c"), Colour("#f6e7bd")};
  const int count = some(14);
  for (int i = 0; i < count; i++) {
    const double a = phase_ + 0.4 + i * turn, q = sqrt((i + 0.5) / count);
    const double height = 2.25 * (0.86 + 0.2 * random_()) - 0.18 * q, bend = 0.1 + 0.08 * random_();
    const double tilt = 0.03 + 0.24 * q;
    V3 node = stalk(ray(a, 0.16 * q), a, tilt, bend, height,
                    {{0, 0.0048, joint, 0.7}, {0.3, 0.0044, stem}, {0.6, 0.0038, stem}, {1, 0.0026, stem}},
                    {.sides = 5});
    // The head turns away from the clump and a little down the wind.
    const double around = a + 0.5 * sin(phase_ + 0.6 - a) + 0.3 * (random_() - 0.5);
    const double span = 0.6 + 0.16 * random_(), start = tilt + bend, over = 1.35 + 0.35 * random_();
    stalk(node, around, start, over, span,
          {{0, 0.0026, stem}, {0.35, 0.002, stem}, {0.7, 0.0014, stem}, {1, 0.0007, stem}}, {.sides = 4, .bow = 1.3});
    constexpr int rows = 26;
    for (int j = 0; j < rows; j++) {
      const double t = (j + 0.5) / rows, lean = start + over * pow(t, 1.3);
      node += leaning(around, lean) * (span / rows);
      // Branches rise with the stalk, fall over its outer side and hang.
      const double reach = (0.13 + 0.2 * sin(PI * min(1.0, 0.18 + 0.9 * t))) * (1 - 0.35 * t);
      for (int l = 0; l < 12; l++) {
        const double side = around + 1.5 * (random_() - 0.5) * (1 - 0.3 * t);
        RibbonStyle style{.rows = 5, .panel = 1, .bow = 0.75, .taper = 0.45, .low = 0.8, .light = vary(0.35)};
        const double rise = min(1.9, lean * 0.75 + 0.35 * random_() + 0.1), fall = 2.95 - rise - 0.3 * random_();
        const double length = reach * (0.55 + 0.7 * random_()), half = 0.0028 * (0.7 + 0.6 * random_());
        style.twist = 2.4 * (random_() - 0.5);
        style.sway = 0.8 * (random_() - 0.5);
        ribbon(node, side, rise, fall, length, half, {l % 4 ? silk[(l + j) % 4] : buff, silk[l % 4]}, style);
      }
    }
  }
}

}  // namespace

void drawNewZealandTussock(const Recipe& p, const Row& s, Sink& sink, Random& random, bool is_picture) {
  if (!p.density) return;
  Tussock plant(p, s, sink, random, is_picture);
  constexpr std::pair<std::string_view, void (Tussock::*)()> forms[] = {
      {"redTussock", &Tussock::redTussock},       {"hardTussock", &Tussock::hardTussock},
      {"silverTussock", &Tussock::silverTussock}, {"pingao", &Tussock::pingao},
      {"oioi", &Tussock::oioi},                   {"pukio", &Tussock::pukio},
      {"toetoe", &Tussock::toetoe},
  };
  for (const auto& [form, draw] : forms)
    if (s.is("form", form)) (plant.*draw)();
}

}  // namespace treegen
