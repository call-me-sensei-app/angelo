#include "plants/meadow.hpp"

#include "plants/directions.hpp"
#include "plants/seed_heads.hpp"

namespace treegen {

using std::ceil, std::cos, std::max, std::pow, std::sin, std::sqrt;

namespace {

// How a tuft grows: `tuft` in meadow.js. The length of the blades and how far the outer ones bend over have
// nothing to do with the height of the stems that carry the flowers.
struct Tuft {
  std::string_view habit, form;  // what the species looks like, and how its heads are built
  double spread, count, size, rise, arch, heads, panicle;
};

// Older species say only how many strokes of which width they were once painted with. This is what those mean for
// folded leaves: how the heads are built, then rise, arch, number of heads and their length.
struct Habit {
  std::string_view name, form;
  double rise, arch, heads, panicle;
};
constexpr Habit habits[] = {
    {"reed", "fan", 0.47, 0.1, 12, 0.24},
    {"mist", "cloud", 0.51, 0.19, 38, 0.33},
    {"plume", "fan", 0.58, 0.29, 24, 0.34},
    {"hummock", "spike", 0.78, 0.08, 7, 0.15},
    {"cascade", "silk", 0.62, 0.35, 10, 0.22},
    {"natal", "cloud", 0.52, 0.13, 25, 0.22},
    {"basket", "drooping", 0.8, 0.16, 6, 0.15},
    {"millet", "cloud", 0.62, 0.14, 11, 0.28},
    {"awn", "forked", 0.69, 0.09, 15, 0.19},
    {"rice", "cloud", 0.54, 0.18, 20, 0.21},
    {"hakone", "silk", 0.66, 0.31, 8, 0.18},
    {"weeping", "drooping", 0.63, 0.33, 17, 0.26},
    {"turkeyFoot", "digits", 0.54, 0.13, 14, 0.16},
    {"moor", "fine", 0.43, 0.18, 22, 0.22},
    {"tumble", "digits", 0.64, 0.1, 7, 0.13},
    {"paired", "bluestem", 0.66, 0.14, 15, 0.14},
    {"sasa", "fine", 0.86, 0.09, 0, 0.1},
    {"floating", "carpet", 0.5, 0.21, 9, 0.19},
    {"brush", "brush", 0.58, 0.18, 12, 0.23},
    {"spike", "spike", 0.61, 0.12, 16, 0.21},
    {"fine", "fine", 0.75, 0.06, 12, 0.16},
    {"fan", "fan", 0.72, 0.25, 15, 0.23},
    {"silk", "silk", 0.67, 0.15, 28, 0.23},
    {"oats", "pendant", 0.63, 0.21, 13, 0.26},
    {"trident", "digits", 0.71, 0.14, 17, 0.16},
    {"spray", "cloud", 0.67, 0.12, 24, 0.26},
    {"rye", "drooping", 0.68, 0.16, 14, 0.2},
    {"comb", "comb", 0.42, 0.11, 22, 0.15},
    {"pennant", "comb", 0.58, 0.16, 19, 0.29},
    {"pendant", "pendant", 0.45, 0.17, 18, 0.28},
    {"crest", "spike", 0.52, 0.1, 19, 0.14},
    {"bunny", "brush", 0.57, 0.12, 18, 0.086},
    {"feather", "featherAwn", 0.45, 0.12, 15, 0.24},
    {"flameBlade", "spike", 0.91, 0.055, 0, 0.16},
    {"tier", "fan", 0.69, 0.18, 8, 0.19},
    {"brome", "drooping", 0.62, 0.19, 11, 0.27},
    {"waterfall", "silk", 0.66, 0.32, 23, 0.25},
    {"flocks", "brush", 0.53, 0.19, 18, 0.21},
    {"whip", "drooping", 0.64, 0.22, 14, 0.21},
    {"twin", "bluestem", 0.71, 0.085, 13, 0.16},
    {"spokes", "digits", 0.48, 0.2, 10, 0.28},
    {"needleFan", "silk", 0.68, 0.13, 22, 0.19},
    {"tassel", "fine", 0.73, 0.073, 17, 0.14},
    {"buffel", "brush", 0.6, 0.12, 21, 0.18},
    {"sevan", "spike", 0.69, 0.11, 15, 0.21},
};

Tuft tuftOf(const Row& cover) {
  const std::string_view form = cover.text("form");
  const double spread = cover.number("spread"), count = cover.number("count"), size = cover.number("size");
  if (cover.has("panicle"))
    return {{},
            form,
            spread,
            count,
            size,
            cover.number("rise"),
            cover.number("arch"),
            cover.number("heads"),
            cover.number("panicle")};
  const Habit& habit = *std::ranges::find(habits, form, &Habit::name);
  return {form, habit.form, spread, count * 3, size * 0.62, habit.rise, habit.arch, habit.heads, habit.panicle};
}

// Corrections to the leaves of a tuft: `tussocks` in seed-heads.js.
struct Tussock {
  explicit Tussock(const Row& row)
      : count(row.number("count", 1)),
        size(row.number("size", 1)),
        rise(row.number("rise", 1)),
        arch(row.number("arch", 1)),
        root(row.number("root", 1)),
        low(int(row.number("low", 5))),
        push(row.maybe("push")),
        upright(row.maybe("upright")) {}
  double count, size, rise, arch, root;
  int low;  // one of so many leaves lies on the ground
  std::optional<double> push, upright;
};

// Leafy shoots take the place of the tuft on canes, creepers and annuals whose leaves stand on their stems.
struct Shoots {
  explicit Shoots(const Row& row)
      : count(row.number("shoots")),
        low(row.number("tall.0")),
        high(row.number("tall.1")),
        tilt(row.number("tilt")),
        leaves(int(row.number("leaves"))),
        from(row.number("from")),
        leaf_length(row.number("leaf.0")),
        leaf_width(row.number("leaf.1")),
        droop(row.number("leaf.2")),
        angle(row.number("angle")),
        stem(row.number("stem")),
        root(row.number("root", 0.3)),
        runner(row.number("runner")),
        ropes(row.number("ropes", stem * 0.9)),
        tuft(int(row.number("tuft"))),
        is_fan(row.number("fan") != 0),
        margin(row.text("margin")),
        shape(row.number("shape", 0.42)),
        wave(row.number("wave", 0.06)),
        old(row.number("old", 0.3)),
        light(row.number("light", 1)) {}
  double count, low, high, tilt;  // their number, and how high they are
  int leaves;
  double from, leaf_length, leaf_width, droop;  // the first leaf, and what each is like
  double angle;                                 // of the leaves to the stem
  double stem, root;
  double runner, ropes;  // how far stems creep that root at their joints, and how thick these are
  int tuft;              // shoots of one joint
  bool is_fan;           // the leaves crowd at the tip
  std::string_view margin;
  double shape, wave;
  double old, light;  // share of withered lower leaves, and how bright hairy ones are
};

// The tip of a shoot, and where it points.
struct Top {
  V3 point, way;
};

// One flowering stem, from where its head begins.
struct Head {
  V3 base, axis;
  Frame around;
  double angle, length, radius;
  Colour seed, stem;
  V3 at(double t) const { return base + axis * (length * t); }
};

class Meadow {
 public:
  Meadow(Sink& sink, const Recipe& recipe, const Row& cover, Random& random, bool is_picture)
      : p_(recipe),
        s_(tuftOf(cover)),
        height_(cover.number("height")),
        line_(is_picture ? 1.2 * s_.spread / recipe.resolution : 0),
        draw_(sink, recipe),
        random_(random) {
    if (p_.variant != "dry") return;
    leaf_ = leaf_.lerp(straw_, 0.84);
    seed_ = seed_.lerp(straw_, 0.62);
  }
  void draw();

 private:
  // How much one part differs from the next.
  double varied() { return 1 + (random_() - 0.5) * p_.variation; }
  void blades(double share);
  void shoots(const Shoots& o);
  V3 runner(const Shoots& o, int k, double t) const;
  void heads();
  void seedHead(const SeedHead& o, const V3& side, int i, int count);
  void head(const Head& h);
  void matRush(const Head& h);
  void bluestem(const Head& h);
  void brush(const Head& h, bool is_plume);
  void forked(const Head& h);
  void panicle(const Head& h);

  static constexpr int runners = 7;
  const Recipe& p_;
  const Tuft s_;
  const double height_;  // of the species, in metres
  const double line_;    // strokes of a picture keep enough width to be seen in a small tile
  Surfaces draw_;
  Random& random_;
  const Tussock tussock_{tables::tussocks(p_.species)};
  const Row& head_ = tables::seed_heads(p_.species);
  const bool is_lush_ = p_.variant == "lush";
  const bool is_stiff_ = s_.form == "fine" || s_.form == "spike";
  // All lean to one side.
  const double push_ = tussock_.push.value_or(head_ ? 0 : s_.form == "silk" ? 0.156 : s_.form == "spike" ? 0.05 : 0);
  double phase_ = 0;
  const Colour straw_{"#bea061"};
  Colour leaf_{p_.leaf}, seed_{p_.tips};
  std::vector<Top> tops_;
};

void Meadow::draw() {
  phase_ = 2 * PI * random_();
  const Row& row = tables::leafy_shoots(p_.species);
  blades(row ? row.number("tufted") : 1);
  if (row) shoots(Shoots(row));
  heads();
}

void Meadow::blades(double share) {
  const bool is_carpet = s_.form == "carpet";
  const double size = s_.size * tussock_.size;
  BladeStyle style;
  style.rows = is_stiff_ || is_carpet || (head_ && size * height_ < 0.0075) ? 8 : 12;
  style.ripple = is_stiff_ ? 0.035 : 0.112;
  style.cols = 2;
  style.fold = s_.form == "spike" ? 0.87 : 0.34;
  style.shape = 0.42;
  style.flare = -0.65;
  const int count = int(ceil(s_.count * tussock_.count * (is_carpet ? 1.65 : 1) * share * p_.density *
                             (is_lush_ ? 1.28 : 1)));
  for (int i = 0; i < count; i++) {
    const double a = i * turn + phase_;
    const double outer = sqrt((i + random_()) / count);
    V3 foot = ray(a, s_.spread * outer * (0.05 + 0.15 * random_()) * tussock_.root);
    if (is_carpet) {
      // Creeping stolons root at their nodes, half sunk in the soil. Leaves stand on the nodes and on side shoots that
      // close the mat between the runners.
      const double bearing = i % 9 * turn;
      const int node = i / 27 % 10 + 1;
      const auto at = [&](int n) { return ray(bearing + 0.16 * sin(n * 1.7 + bearing), n * 0.073 * s_.spread); };
      if (i % 27 < 9) {
        foot = at(node);
        if (i < 270) draw_.tube(at(node - 1), foot, 0.004, 0.0035, leaf_, 4);
      } else foot = ray(i * turn * 7, 0.76 * s_.spread * sqrt(random_()));
      foot += ray(a, 0.02 * s_.spread * random_());
      foot.y = -0.02;
    }
    // Low leaves of every length hide the foot of the tuft and trail on the soil.
    const bool is_low = i % tussock_.low == 2;
    const double age = is_low ? 0.93 + 0.07 * random_() : pow(outer, is_stiff_ ? 3.1 : 2.36);
    double reach = s_.spread * (0.04 + pow(outer, 1.7) * (0.37 + 0.42 * random_()));
    if (is_low) reach *= 0.45 + 0.55 * random_();
    V3 direction = ray(a + 0.63 * (random_() - 0.5));
    direction.x += push_ / max(0.21, reach);
    const double fall = is_low ? 0.96 : tussock_.upright.value_or(is_stiff_ ? 0.69 : 0.96);
    const double rise = s_.rise * tussock_.rise * (0.72 + 0.34 * random_()) * (1 - age * fall);
    double arch = s_.arch * tussock_.arch * outer * (0.54 + 0.74 * random_()) * (p_.arching ? 1.6 : 1);
    if (is_low) arch *= 0.35 + 0.5 * random_();
    const bool is_dry = age > (is_lush_ ? 0.92 : 0.68) + random_() * 0.32;
    const double faded = is_dry ? 0.24 + 0.5 * random_() : 0.057 * random_();
    const Colour colour = leaf_.lerp(is_dry ? straw_ : seed_, faded) * varied();
    // Dead leaves roll up as they dry.
    const double width = size * (0.54 + 0.68 * random_()) * (is_dry ? 0.6 : 1);
    // Only the tall leaves reach the light that turns them red.
    if (s_.habit == "flameBlade") style.tip_colour = is_low ? std::nullopt : std::optional(seed_);
    style.phase = a;
    style.torsion = (random_() - 0.5) * (is_stiff_ ? 0.67 : 1.71) * (is_dry ? 1.5 : 1);
    draw_.blade(foot, up, direction, reach, width, rise, arch, colour, style);
  }
}

// Each runner sets out from a point of its own and wanders, so that they do not look like the spokes of a wheel.
V3 Meadow::runner(const Shoots& o, int k, double t) const {
  const double a = phase_ + (k + 0.32 * sin(k * 5.1)) * 2 * PI / runners;
  const double drift = 0.2 * sin(2.6 * t + k * 2.1) + 0.05 * sin(9 * t + k * 3.7);
  return ray(a + 1.3, 0.16 * s_.spread * (0.4 + 0.6 * square(sin(k * 3.3)))) +
         ray(a, (0.1 + 0.9 * t) * s_.spread * o.runner * (0.76 + 0.24 * sin(k * 7.3))) +
         ray(a + PI / 2, drift * s_.spread * t);
}

// Leaves in two ranks along each stem. Creeping plants send their stems up from the joints of runners, others from a
// loose crown.
void Meadow::shoots(const Shoots& o) {
  const int count = int(ceil(o.count * p_.density * (is_lush_ ? 1.2 : 1)));
  const bool is_creeping = o.runner > 0, is_bent = is_creeping && !o.tuft;
  const Colour cane = leaf_.lerp(straw_, 0.28);
  for (int k = 0; k < runners && is_creeping; k++) {
    const double width = max(line_, o.ropes);
    // They lie on the ground and dip under it here and there.
    const auto at = [&](double t) { return runner(o, k, t) + up * (width * (0.35 + 0.6 * sin(8 * t + k * 2))); };
    for (int j = 0; j < 9; j++)
      draw_.tube(at(j / 9.0), at((j + 1) / 9.0), width * (1 - 0.05 * j), width * (0.95 - 0.05 * j), cane * 0.9, 4);
  }
  BladeStyle style;
  style.rows = o.leaf_length > 0.3 ? 9 : 7;
  style.cols = o.margin.empty() ? 2 : 4;
  style.fold = 0.3;
  style.shape = o.shape;
  style.flare = -0.7;
  if (!o.margin.empty()) style.margin = Colour(o.margin) * 1.25;
  style.ripple = o.wave;
  const int per_row = is_creeping ? runners : 1;
  for (int i = 0; i < count; i++) {
    const double row = (i / per_row) / ceil(double(count) / per_row);
    // Several shoots share a joint where a runner carries tufts.
    const int node = o.tuft ? i / o.tuft : i, k = node % runners;
    const double place = o.tuft ? 0.12 + 0.88 * std::fmod(node * 0.618 + 0.13 * square(sin(node * 4.3)), 1)
                                : 0.08 + 0.92 * (1 - row) * (0.8 + 0.2 * random_());
    V3 foot;
    if (is_creeping) {
      foot = runner(o, k, place);
      if (o.tuft) foot += ray(i * turn, 0.035 * s_.spread * random_());
    } else foot = ray(phase_ + i * turn, s_.spread * o.root * sqrt((i + 0.4) / count) * (0.7 + 0.3 * random_()));
    const double heading = phase_ + i * turn + (is_creeping ? 2.4 * random_() : 0.7 * (random_() - 0.5));
    const V3 out = ray(heading);
    const double length = o.low + (o.high - o.low) * random_(), tilt = o.tilt * (0.35 + 0.95 * random_());
    // Stems lean out at the base and turn up towards the light. A shoot leaves its runner along the ground and bends
    // smoothly upright.
    const V3 run = is_creeping ? (runner(o, k, place + 0.02) - runner(o, k, place)).normalized() : out;
    const auto at = [&](double t) {
      const double bend = is_bent ? 1 - std::exp(-7 * t) : 0;
      return foot + run * (0.13 * length * bend) + up * (-0.11 * length * bend) +
             out * (length * sin(tilt) * t * (1.3 - 0.45 * t)) +
             up * (length * t * (cos(tilt) + (1 - cos(tilt)) * 0.6 * t));
    };
    const double girth = max(line_, o.stem);
    const Colour shade = cane * varied();
    static constexpr double bent[] = {0, 0.08, 0.18, 0.34, 0.6, 1}, straight[] = {0, 0.25, 0.5, 0.75, 1};
    const std::span<const double> joints = is_bent ? std::span<const double>(bent) : straight;
    for (size_t j = 1; j < joints.size(); j++)
      draw_.tube(at(joints[j - 1]), at(joints[j]), girth * (1 - 0.52 * joints[j - 1]), girth * (1 - 0.52 * joints[j]),
                 shade, is_creeping ? 4 : 5);
    const double plane = heading + (random_() - 0.5) * 2.2 + PI / 2;
    for (int j = 0; j < o.leaves; j++) {
      const double t = o.from + (1 - o.from) * (j + (o.is_fan ? 1 : 0.5 + 0.4 * random_())) / o.leaves;
      const double bearing = plane + j % 2 * PI + (random_() - 0.5) * (o.is_fan ? 1.9 : 0.8);
      const double size = o.leaf_length * (0.72 + 0.4 * random_()) * (1 - 0.35 * std::abs(2 * t - 1.1));
      const double angle = o.angle * (1.2 - 0.45 * t) * (0.8 + 0.4 * random_());
      const bool is_old = t < 0.34 && random_() < o.old && !is_lush_;
      const Colour faded = leaf_.lerp(straw_, is_old ? 0.6 : 0.06 * random_());
      const Colour colour = faded * (varied() * o.light);
      const double sink = o.droop * (0.7 + 0.6 * random_());
      const double width = max(line_, o.leaf_width * (0.8 + 0.3 * random_()));
      style.phase = bearing;
      style.torsion = (random_() - 0.5) * 1.1;
      draw_.blade(at(t), up, ray(bearing), size * sin(angle), width, size * (cos(angle) - 0.62 * sink),
                  size * 0.27 * sink, colour, style);
    }
    tops_.push_back({at(1), (at(1) - at(0.9)).normalized()});
  }
}

void Meadow::heads() {
  const std::string_view form = s_.form;
  const bool is_silk = form == "silk";
  const SeedHead own(head_);
  const int count = int(ceil(s_.heads * own.heads * p_.density *
                             (p_.variant == "seeded" ? 1.65 : is_lush_ ? 0.34 : 1)));
  for (int i = 0; i < count; i++) {
    const double a = phase_ + turn * i;
    const V3 side = ray(a);
    if (head_) {
      seedHead(own, side, i, count);
      continue;
    }
    const V3 foot = ray(a, random_() * s_.spread * 0.19);
    const double length = s_.panicle * (0.81 + 0.31 * random_());
    const double lean = (is_stiff_ ? 0.34 : 0.58) * s_.spread * (0.1 + 0.9 * sqrt((i + 0.2) / count));
    const double any = random_();
    const double tall = form == "matRush" ? 0.48 + 0.345 * any
                        : is_silk         ? 0.61 + 0.39 * any - lean * 0.37
                                          : 0.77 + 0.211 * any;
    const Colour seed = seed_ * varied();
    V3 neck = ray(a, lean * 0.74);
    neck.x += push_;
    neck.y = tall - length;
    V3 axis = side * (lean * 1.6);
    axis.x += is_silk ? push_ * 2.5 + lean * 0.61 : push_;
    axis.y = 1;
    axis = axis.normalized();
    const Head h{foot + neck, axis, Frame(axis), a, length, is_silk ? 0.0011 : 0.0023, seed, leaf_.lerp(seed, 0.41)};
    draw_.tube(foot, h.base, h.radius * 1.2, h.radius, h.stem, 4);
    head(h);
  }
}

// A stem with a head that is described in a table: `placeHead` in meadow.js.
void Meadow::seedHead(const SeedHead& o, const V3& side, int i, int count) {
  const double length = o.length.value_or(s_.panicle) * (0.82 + 0.32 * random_());
  const double lean = 0.5 * s_.spread * o.lean * (0.1 + 0.9 * sqrt((i + 0.2) / count)) * (0.8 + 0.4 * random_());
  V3 axis = up + side * (lean * 1.15);
  axis.x += o.sweep * 3;
  axis = axis.normalized();
  // The highest point of the bent head stands at its height on the plant.
  double rise = 0;
  for (int j = 0; j <= 8; j++) {
    const double t = j / 8.0;
    const double branch = t <= o.last ? o.reach * (1 - o.taper * t) * max(0.0, cos(o.open)) * 0.85 : 0;
    rise = max(rise, axis.y * t * (1 - 0.3 * o.nod * t) - 0.62 * o.nod * pow(t, 3) + branch);
  }
  const double tall = o.low + (o.high - o.low) * (i ? random_() : 1);
  const double crest = std::min(tall, 1.0) - length * rise;
  V3 foot, base, bend;
  if (!tops_.empty()) {
    // The stem goes on in the direction of its leafy shoot and curves into the head.
    const Top& top = tops_[size_t((i + 0.5) * double(tops_.size()) / count)];
    foot = top.point;
    axis = axis.lerp(top.way, 0.5).normalized();
    const double half = max(0.03, crest - foot.y) / (top.way.y + axis.y);
    bend = foot + top.way * half;
    base = bend + axis * half;
  } else {
    foot = side * (random_() * s_.spread * 0.15);
    base = foot + side * (lean * 0.6);
    base.x += o.sweep;
    base.y = max(foot.y + 0.03, crest);
    bend = base + axis * (-foot.distanceTo(base) * 0.42);
  }
  const Colour seed = seed_.lerp(leaf_, o.green) * varied(), stem = leaf_.lerp(seed, 0.4);
  const double girth = max(line_, std::min(0.0024, 0.0016 / sqrt(height_)));
  const auto at = [&](double t) { return foot * square(1 - t) + bend * (2 * t * (1 - t)) + base * (t * t); };
  for (int j = 0; j < 3; j++)
    draw_.tube(at(j / 3.0), at((j + 1) / 3.0), girth * (1.25 - 0.1 * j), girth * (1.15 - 0.1 * j), stem, 3);
  BladeStyle style{.shape = 0.42, .fold = 0.34, .flare = -0.65, .rows = 7, .cols = 2};
  for (int j = 0; j < o.leaves; j++) {
    const double t = 0.3 + 0.4 * (j + 0.5 * random_()) / o.leaves;
    const V3 out = ray(std::atan2(side.z, side.x) + 1.4 + j * PI + random_());
    const double size = 0.13 + 0.1 * random_();
    const Colour colour = leaf_ * varied();
    style.torsion = random_() - 0.5;
    draw_.blade(at(t), up, out, size * 0.75, max(line_, s_.size * 0.62), size * 0.35, size * 0.3, colour, style);
  }
  drawSeedHead(draw_, o, {base, axis, side, length, height_, seed, stem, line_}, p_.variation, random_);
}

void Meadow::head(const Head& h) {
  const std::string_view form = s_.form;
  if (form == "matRush") return matRush(h);
  if (form == "bluestem") return bluestem(h);
  draw_.tube(h.base, h.at(1), h.radius, h.radius * 0.36, h.seed, 4);
  if (form == "brush" || form == "spike") return brush(h, form == "brush");
  if (form == "forked") return forked(h);
  panicle(h);
}

// Small clusters with gaps between them, each below a pointed bract.
void Meadow::matRush(const Head& h) {
  draw_.tube(h.base, h.at(1), 0.0034, 0.0012, h.stem, 5);
  for (int j = 0; j < 7; j++) {
    const V3 node = h.at(j / 7.0);
    const double bearing = j * turn + h.angle;
    draw_.tube(node, node + h.around(bearing) * 0.023 + h.axis * 0.058, 0.0047, 0.00025, h.stem, 4);
    for (int k = 0; k < 8; k++) {
      V3 end = node + h.around(bearing + k * turn) * (0.009 + 0.009 * random_());
      end += h.axis * (0.009 + 0.017 * random_());
      draw_.tube(node, end, 0.0042, 0.0029, h.seed, 5);
    }
  }
}

// Short racemes with gaps between them, along an upright stem of rust colour.
void Meadow::bluestem(const Head& h) {
  const Colour pale = h.seed.lerp(Colour("#ffefd8"), 0.62);
  draw_.tube(h.base, h.at(1), 0.0019, 0.00067, h.seed, 4);
  for (int j = 0; j < 6; j++) {
    const V3 node = h.at(0.156 * j), tip = node + h.around(turn * j) * 0.023 + h.axis * 0.081;
    draw_.tube(node, tip, 0.0022, 0.00042, h.seed, 4);
    for (int k = 0; k < 9; k++) {
      const V3 root = node.lerp(tip, k / 10.0);
      draw_.tube(root, root + h.around(k * turn) * 0.0073 + h.axis * 0.023, 0.00116, 0.00027, pale, 3);
    }
  }
}

void Meadow::brush(const Head& h, bool is_plume) {
  const int count = is_plume ? 112 : 39;
  for (int j = 0; j < count; j++) {
    const double t = double(j) / count;
    const V3 start = h.at(t);
    const double width = (is_plume ? 0.023 : 0.008) * (0.56 + 0.45 * sin(PI * t)) * (1 - 0.62 * pow(t, 5));
    V3 end = start + h.around(j * turn) * (width * varied());
    end += h.axis * (0.026 * varied());
    draw_.tube(start, end, is_plume ? 0.0036 : 0.003, 0.00049, h.seed, 3);
    if (is_plume) draw_.tube(end, end.lerp(start, -0.47), 0.00093, 0.00016, h.seed, 3);
  }
}

// Sheaths of rust colour and bent dark awns, with gaps between them.
void Meadow::forked(const Head& h) {
  const Colour black = h.seed * 0.26;
  for (int k = 0; k < 6; k++) {
    const V3 node = h.at(k / 6.0), out = h.around(k * turn);
    const V3 elbow = node + out * (0.044 * varied()) + h.axis * 0.035;
    draw_.tube(node, elbow, 0.003, 0.0015, h.stem, 3);
    for (int b = 0; b < 5; b++) {
      V3 tip = elbow + h.around(b * turn) * (0.022 * varied());
      tip += h.axis * (0.049 * varied());
      draw_.tube(elbow, tip, 0.0064, 0.0009, h.seed, 4);
      const V3 knee = tip + out * 0.016 + h.axis * 0.017;
      draw_.tube(tip, knee, 0.0012, 0.00061, black, 3);
      draw_.tube(knee, knee + h.axis * 0.032, 0.00062, 0.00018, black, 3);
    }
  }
}

// Branches that grow shorter toward the tip, each with hairs or grains on it.
void Meadow::panicle(const Head& h) {
  const bool is_silk = s_.form == "silk";
  const int count = is_silk ? 14 : 9;
  for (int j = 0; j < count; j++) {
    const double t = double(j) / count;
    const V3 start = h.at(t * 0.89);
    const double width = h.length * (is_silk ? 0.156 : 0.124) * (1 - 0.72 * t) * varied();
    const V3 branch = h.around(turn * j) * width + h.axis * (h.length * (1 - t) * (is_silk ? 0.91 : 0.41));
    const Colour colour = h.seed * varied();
    draw_.tube(start, start + branch, 0.00119, 0.00054, colour, 3);
    for (int k = 0; k < 5; k++) {
      const V3 node = start + branch * (0.18 + 0.79 * random_());
      V3 hair = node + h.around(turn * k) * (0.011 * varied());
      hair += h.axis * ((is_silk ? 0.072 : 0.024) * varied());
      draw_.tube(node, hair, 0.00196, 0.00022, colour, 3);
    }
  }
}

}  // namespace

void drawMeadow(const Recipe& recipe, const Row& cover, Sink& sink, Random& random, bool is_picture) {
  Meadow(sink, recipe, cover, random, is_picture).draw();
}

}  // namespace treegen
