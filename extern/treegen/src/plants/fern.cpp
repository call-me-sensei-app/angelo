// Ferns, frond by frond, in units of their height. Ported from plants/fern-geometry.js and plants/fern-surfaces.js.
#include <iterator>

#include "plants/atlas.hpp"
#include "plants/kinds.hpp"
#include "plants/paint.hpp"
#include "plants/surfaces.hpp"
#include "table.hpp"

namespace treegen {

using std::abs, std::cos, std::exp, std::max, std::min, std::pow, std::sin, std::sqrt;

namespace {

// How the fronds of a species look: `form` in plants/ferns.js.
enum class Form {
  sword, boston, ostrich, deer, delta, pedatum, painted, copper, lady, bracken, leather, royal, nest, tongue, blue,
  paw, sensitive
};
using enum Form;
constexpr std::string_view form_names[] = {"sword",   "boston", "ostrich", "deer",    "delta",   "pedatum",
                                           "painted", "copper", "lady",    "bracken", "leather", "royal",
                                           "nest",    "tongue", "blue",    "paw",     "sensitive"};

Form formOf(const Recipe& recipe) {
  return Form(std::ranges::find(form_names, tables::cover(recipe.species).text("form")) - std::begin(form_names));
}

// The smallest divisions of a frond.
enum class Segment { small, round, saw, fan };

// The curve of one frond from its root to its tip.
struct Frond {
  V3 base, out, side;
  double reach, rise, lift, skew;

  V3 at(double t) const {
    return base + out * (reach * t * (0.64 + 0.36 * t)) + up * max(0.018 * t, rise * t + lift * sin(PI * t)) +
           side * (skew * sin(PI * t));
  }
  V3 tangent(double t, double step = 0.002) const {
    return (at(min(1.0, t + step)) - at(max(0.0, t - step))).normalized();
  }
  V3 normal(double t) const { return tangent(t).cross(side).normalized(); }
};

const double turn = PI * (3 - sqrt(5.0));  // from one frond to the next
const Colour bronze("#926133"), straw("#b98e4b"), charcoal("#382720"), purple("#6b2942"), brown("#56361e");

// Draws the same stalks, pinnae and blades into a mesh or into a picture.
class Fern {
 public:
  Fern(Sink& sink, const Recipe& recipe);
  void draw();

  // Long undivided blades lie across three pictures. Each of these corners starts a row that repeats the one
  // before it with other places in the picture.
  std::vector<uint32_t> seams;
  static constexpr int blade_columns = 12;

 private:
  double jitter() { return (rng_() - 0.5) * p_.variation * 2; }
  int bladeTile();
  void vertex(const V3& position, const Colour& colour, int panel, double u, double v, int column, int row,
              int columns);
  // `path(t)` gives the middle of the stalk from 0 to 1.
  template <typename Path>
  void stem(const Path& path, const V3& side, double radius, double tip, const Colour& colour, int rows, int sides = 5);
  void segment(const V3& root, const V3& axis, const V3& normal, double length, double width, const Colour& colour,
               Segment kind, double roll);
  void simpleBlade(const Frond& frond, const Colour& colour, double phase, double scale);
  void feather(const V3& root, const V3& direction, const V3& normal, double length, const Colour& colour, Segment kind,
               int segments, double half_width);
  void maidenhair(const Frond& frond, const Colour& colour, double open);
  void pinnae(const Frond& frond, const Colour& colour, double azimuth, double age, double open, double scale,
              bool is_fertile);
  void frond(int i, int count, double start);

  Sink& sink_;
  const Recipe& p_;
  Random rng_;
  Form form_;
  double spread_, stipe_, width_, frond_width_, frond_arch_, unfurl_;
  int pairs_, usual_count_;
  bool is_christmas_, is_cinnamon_, is_dry_;
  bool is_maiden_, is_strap_, is_lobed_, is_fine_;
  Colour green_, tip_;
  int64_t surface_;
};

Fern::Fern(Sink& sink, const Recipe& recipe)
    : sink_(sink), p_(recipe), rng_(recipe.seed), form_(formOf(recipe)), surface_(int64_t(recipe.seed)) {
  const Row& cover = tables::cover(recipe.species);
  spread_ = cover.number("spread");
  stipe_ = cover.number("stipe");
  width_ = cover.number("width");
  pairs_ = int(cover.number("pairs"));
  usual_count_ = int(cover.number("count"));
  frond_width_ = recipe.frond_width.value_or(1);
  frond_arch_ = recipe.frond_arch.value_or(1);
  unfurl_ = recipe.unfurl.value_or(1);
  is_christmas_ = recipe.species == "Christmas Fern";
  is_cinnamon_ = recipe.species == "Cinnamon Fern";
  is_dry_ = recipe.variant == "dry";
  is_maiden_ = form_ == delta || form_ == pedatum;
  is_strap_ = form_ == nest || form_ == tongue;
  is_lobed_ = form_ == blue || form_ == paw;
  is_fine_ = form_ == lady || form_ == copper || form_ == painted || form_ == leather || form_ == bracken ||
             form_ == royal;
  green_ = Colour(recipe.leaf).lerp(straw, is_dry_ ? 0.81 : 0);
  tip_ = Colour(recipe.tips).lerp(straw, is_dry_ ? 0.91 : 0);
}

void Fern::draw() {
  if (p_.density == 0) return;
  const double share = p_.variant == "sparse" ? 0.55 : p_.variant == "lush" ? 1.32 : 1;
  const int count = int(max(1.0, rounded(p_.density * usual_count_ * share)));
  const double start = rng_() * 2 * PI;
  for (int i = 0; i < count; i++) frond(i, count, start);
}

// Which picture a blade is covered with. Independent of the random numbers of the shape. One of the four is kept
// for stalks.
int Fern::bladeTile() {
  const int64_t tile = (surface_ + int64_t(std::floor(double(surface_) * 0.618))) % 3;
  surface_++;
  return tile == 2 ? 3 : int(tile);
}

void Fern::vertex(const V3& position, const Colour& colour, int panel, double u, double v, int column, int row,
                  int columns) {
  sink_.vertex(position, up, 0.5 + 0.25 * (panel % 2 + 0.05 + 0.9 * u), 0.5 + 0.25 * ((panel >> 1) + 0.05 + 0.9 * v),
               colour);
  if (!column || !row) return;
  const uint32_t k = sink_.count - 1, below = k - uint32_t(columns) - 1;
  sink_.quad(below - 1, below, k, k - 1);
}

template <typename Path>
void Fern::stem(const Path& path, const V3& side, double radius, double tip, const Colour& colour, int rows,
                int sides) {
  for (int j = 0; j <= rows; j++) {
    const double t = double(j) / rows;
    const V3 base = path(t);
    const V3 tangent = (path(min(t + 0.002, 1.0)) - path(max(t - 0.002, 0.0))).normalized();
    const V3 normal = tangent.cross(side).normalized(), across = normal.cross(tangent);
    const double r = radius + (tip - radius) * t;
    for (int i = 0; i <= sides; i++) {
      const double a = 2 * PI * i / sides;
      vertex(base + across * (r * cos(a)) + normal * (r * sin(a)), colour * (0.69 + 0.32 * t + 0.12 * cos(a)), 2,
             double(i) / sides, t, i, j, sides);
    }
  }
}

// A radial fan has a narrow attachment and a scalloped outer edge. The others taper into a fine point.
void Fern::segment(const V3& root, const V3& axis, const V3& normal, double length, double width, const Colour& colour,
                   Segment kind, double roll) {
  const V3 across = axis.cross(normal).normalized();
  const bool is_fan = kind == Segment::fan, is_round = kind == Segment::round, is_saw = kind == Segment::saw;
  const int panel = bladeTile();
  const double phase = 57 * root.y + 31 * root.x - 23 * root.z;
  const double twist = p_.variation * sin(phase);
  // The lobes of sensitive fern keep their full width down to the winged rachis.
  const bool is_winged = form_ == sensitive && is_round && length > 0.03;
  const int rows = is_winged ? 12 : is_saw ? 10 : is_round ? 6 : 5, columns = is_fan ? 12 : is_winged ? 4 : 2;
  for (int j = 0; j <= rows; j++) {
    const double t = is_round ? 0.5 - 0.5 * cos(PI * j / rows) : double(j) / rows;
    double span;
    if (is_fan) span = 0.05 + 0.88 * sin(1.77 * t);
    else if (is_winged)
      span = sqrt(max(0.0004, 1 - pow(t, 2.6))) * (0.78 + 0.5 * pow(1 - t, 7) + 0.16 * sin(PI * t));
    else
      span = 0.025 + pow(max(0.0, sin(PI * t)), is_round ? 0.37 : is_saw ? 0.54 : 0.62) * (1.19 - 0.46 * t) *
                         (is_saw && j % 2 ? 0.81 : 1);
    for (int i = 0; i <= columns; i++) {
      const double x = 2.0 * i / columns - 1;
      const double notch =
          is_fan ? 0.31 * x * x * t + 0.108 * pow(0.5 + 0.5 * cos(x * 4 * PI), 3) * pow(t, 4) : 0;
      const double lobule = is_winged                ? 1 + 0.1 * sin(9 * PI * t + 1) * std::abs(x)
                            : kind == Segment::small ? 1 + 0.12 * sin(j * PI * 0.92 + x * 1.74 + roll * 4)
                                                     : 1;
      // A forward toe above the attachment, then a blade whose sides are almost parallel.
      const double ear = is_christmas_ ? (x > 0 && j == 2 ? 1.85 : 1) * (j > 0 && j < rows ? 1 / sqrt(span) : 1) : 1;
      const double edge = ear * width * x * span * lobule * (1 + 0.078 * twist * sin(9 * t + x));
      const V3 point = root + axis * (length * (t - notch) + edge * ((is_fan ? -0.04 : 0.14) * x + 0.09 * roll)) +
                       across * (length * 0.069 * sin(t * PI) * sin(roll * 8)) + across * edge +
                       normal * (length * (0.061 * sin(PI * t) - 0.072 * t * t) +
                                 edge * (roll + 0.15 * x + twist * (0.54 * t - 0.11)));
      Colour c = colour * ((0.74 + 0.37 * t) * (0.96 - 0.084 * x * x + 0.04 * sin(13 * t + roll)));
      if (is_christmas_ && !i) c *= 1.13;
      c.r *= 1 + 0.16 * twist;
      c.b *= 1 - 0.18 * twist;
      if (form_ == painted && !is_dry_) c = c.lerp(green_, 0.48 * t * t).lerp(purple, 0.43 * pow(1 - t, 3));
      vertex(point, c, panel, double(i) / columns, t * (0.93 + 0.07 * cos(phase)), i, j, columns);
    }
  }
}

// One continuous blade, without a stalk lying on it. The lobes of blue star and kangaroo ferns reach forward along
// the midrib, never across the next lobe.
void Fern::simpleBlade(const Frond& frond, const Colour& colour, double phase, double scale) {
  const bool is_young_paw = form_ == paw && sin(phase * 2.6) > 0.24;
  const double pairs = form_ == paw ? max(1.0, 2 + rounded(1.54 * jitter())) : pairs_;
  const int rows = is_lobed_ ? int(pairs) * 6 + 6 : 24;
  constexpr int columns = blade_columns;
  const int handedness = sin(phase) < 0 ? -1 : 1;
  for (int section = 0; section < 3; section++) {
    const int panel = section == 2 ? 3 : section;
    if (section) seams.push_back(sink_.count);
    for (int j = 0; j <= rows; j++) {
      const double t = (section + double(j) / rows) / 3, u = stipe_ + (1 - stipe_) * t;
      const V3 middle = frond.at(u), normal = frond.normal(u), along = frond.tangent(u, 0.006);
      const double angle = phase + u * 4;
      for (int i = 0; i <= columns; i++) {
        // The columns lie closer together at the midrib.
        const double even = 2.0 * i / columns - 1, a = pow(abs(even), 1.62);
        const int sign = even > 0 ? 1 : even < 0 ? -1 : 0;
        const double x = sign * a;
        const double lobe = pow(0.5 + 0.5 * cos(2 * PI * (pairs * t + 0.058 * sin(7 * t) + 0.138 * sign)), 0.82);
        const double finger = is_young_paw ? 0 : lobe * clamp((0.84 - t) * 7) * clamp(t * 12);
        const double cut = is_lobed_ ? (0.224 + 0.91 * finger) * (0.95 + 0.24 * sin(phase + t * 14 + 3 * x)) : 1;
        const double heart = form_ == tongue ? 1.34 - 0.6 * t : form_ == nest ? 0.59 + 0.85 * t : 1;
        const double span =
            width_ * scale * cut * heart * (0.012 + pow(max(0.0, sin(PI * t)), form_ == tongue ? 0.33 : 0.53));
        const double wave = (33 + 4 * sin(phase)) * t + phase + 2.3 * x + 0.9 * sin(14 * t + phase);
        const double ripple = sin(wave) + 0.27 * sin(1.84 * wave + 6 * x);
        const double edge = span * x * (1 + 0.046 * ripple + 0.055 * sin(11 * t + 2 * phase + x));
        const double drift = is_lobed_         ? (0.58 + 0.85 * t) * abs(edge)
                             : form_ == tongue ? -0.57 * span * a * pow(1 - t, 8)
                                               : 0;
        const bool is_midrib = i == columns / 2;
        const V3 position = middle + frond.side * edge +
                            normal * (edge * (0.24 * x + 0.32 * sin(angle) + 0.065 * cos(wave)) +
                                      span * (0.14 * a * a * ripple + (is_midrib ? 0.023 * (1 - t) : 0))) +
                            along * drift;
        Colour c = colour * ((0.63 + 0.52 * sqrt(t)) * (1 + 0.04 * ripple - 0.07 * a));
        const double flush = sin(8 * t + phase + 1.7 * x) * (is_lobed_ ? 0.38 : 0.58);
        c.r *= 1 + 0.22 * flush;
        c.b *= 1 - 0.18 * flush;
        if (is_midrib) c = form_ == nest ? c.lerp(charcoal, 0.9 * pow(1 - t, 0.75)) : c.lerp(tip_, 0.22 * (1 - t));
        vertex(position, c, panel, 0.5 + handedness * x * 0.5, double(j) / rows, i, j, columns);
      }
    }
  }
}

// A pinna that is divided once more.
void Fern::feather(const V3& root, const V3& direction, const V3& normal, double length, const Colour& colour,
                   Segment kind, int segments, double half_width) {
  const V3 along = normal.cross(direction).normalized();
  const auto path = [&](double t) {
    return root + direction * (t * length) + normal * (0.062 * length * sin(t * PI));
  };
  stem(path, along, 0.0024, 0.00058, form_ == painted ? purple : colour, 5, 3);
  for (int k = 0; k < segments; k++)
    for (const int sign : {-1, 1}) {
      const double t = (k + 0.44 + 0.15 * sign + 0.105 * sin(k * turn + root.x * 41)) / segments;
      const double phase = k * turn + sign * 1.18 + root.y * 11;
      const V3 out = (along * sign + direction * (0.32 + 0.54 * t + 0.08 * sin(phase))).normalized();
      const double reach = min(0.47 * length, half_width) * (1 - 0.43 * t) * (0.67 + 0.33 * sin(PI * sqrt(t))) *
                           (1 + 0.091 * sin(phase));
      Colour shade = colour * (0.88 + 0.23 * t + 0.07 * cos(phase));
      if (form_ == painted) shade = shade.lerp(purple, 0.25 * pow(1 - t, 3));
      segment(path(t), out, normal, reach, length / segments * (kind == Segment::round ? 0.49 : 0.5), shade, kind,
              0.17 * sign + 0.18 * sin(phase));
    }
  segment(path(0.9), direction, normal, length * 0.21, length * 0.079, colour, Segment::small, 0);
}

// Wiry arms with a fan at the end of every little stalk.
void Fern::maidenhair(const Frond& frond, const Colour& colour, double open) {
  const bool is_northern = form_ == pedatum;
  const int arms = is_northern ? 8 : 6, pairs = is_northern ? 10 : 5;
  for (int k = 0; k < arms; k++) {
    const int sign = k % 2 ? 1 : -1;
    const double t = (k + 0.5) / arms;
    const V3 root = frond.at(is_northern ? 0.96 : 0.31 + 0.62 * t);
    const V3 direction = is_northern ? frond.out * cos(sign * t * 1.82) + frond.side * sin(sign * t * 1.82)
                                     : (frond.side * sign + frond.out * (0.36 + t * 0.65)).normalized();
    const double length = (is_northern ? 0.44 : 0.34) * (1 - 0.33 * t) * open;
    const V3 across = up.cross(direction).normalized();
    const auto pinna = [&](double u) {
      return root + direction * (length * u) +
             up * (length * (0.132 * sin(PI * u) + (is_northern ? -0.08 : 0.17) * u)) +
             across * (0.14 * sign * length * u * u);
    };
    stem(pinna, across, 0.0023, 0.0006, charcoal, 9, 4);
    for (int j = 0; j < pairs; j++)
      for (const int flank : {-1, 1}) {
        const double u = (j + 0.71 + 0.18 * flank) / pairs;
        const V3 node = pinna(u);
        const V3 axis = (across * flank + direction * (0.48 + 0.61 * u)).normalized();
        const double size = length * (is_northern ? 0.115 : 0.208) * (1.14 - 0.39 * u) * (1 + 0.11 * cos(j * turn + k));
        const V3 base = node + axis * (size * 0.54);
        stem([&](double s) { return node.lerp(base, s); }, direction, 0.0013, 0.00052, charcoal, 1, 3);
        segment(base, axis, up, size, size * (is_northern ? 0.57 : 0.77) * frond_width_, colour, Segment::fan,
                0.3 * sin(j * turn + k));
      }
  }
}

// The rows of leaflets along both sides of a frond.
void Fern::pinnae(const Frond& frond, const Colour& colour, double azimuth, double age, double open, double scale,
                  bool is_fertile) {
  const int pairs = int(max(3.0, rounded(pairs_ * (0.69 + 0.31 * open))));
  for (int k = 0; k < pairs; k++)
    for (const int sign : {-1, 1}) {
      const double stagger = 0.12 * sin(k * turn + sign + azimuth);
      const double v = 1 - pow(1 - (k + 0.47 + 0.135 * sign + stagger) / pairs, is_fine_ ? 1.08 : 1.25);
      const double u = stipe_ + (1 - stipe_) * v;
      const V3 root = frond.at(u), axis = frond.tangent(u), normal = frond.normal(u);
      const double pitch = (form_ == sword ? 0.41 : form_ == royal ? 0.48 : 0.21) + 0.7 * stagger;
      const V3 direction = (frond.side * sign + axis * (pitch + 0.45 * v * v) +
                            normal * (0.16 * sin(azimuth + v * 6) + 0.55 * stagger))
                               .normalized();
      double shape = (0.55 + 0.48 * pow(sin(PI * v), 0.67)) * (1 - 0.86 * pow(v, 4));
      if (form_ == ostrich) shape = pow(sin(PI * v), 0.58) * (0.48 + 0.94 * v);
      else if (form_ == deer) shape = pow(sin(PI * v), 0.43);
      else if (form_ == bracken || form_ == leather || (form_ == sensitive && !is_fertile)) shape = 1.32 - 1.19 * v;
      const bool is_contracted = is_christmas_ && v > 0.69 && age < 0.48;
      const double length = max(0.006, (is_contracted ? 0.53 : 1) * width_ * scale * shape * (1 + 0.14 * jitter()));
      Colour c = colour * ((0.83 + 0.25 * v) * (1 + 0.076 * sin(k * turn + sign)));
      if (form_ == painted) c = c.lerp(green_, 0.28 * square(sin(PI * v)));
      const double fullness = scale * (0.56 + 0.44 * shape);

      // Fertile fronds carry spores instead of leaflets. Those of the royal fern do so only towards the tip.
      if (is_fertile && form_ == sensitive) {
        for (int b = 0; b < 5; b++)
          segment(root + direction * (b * 0.014), direction, normal, 0.019, 0.011, brown, Segment::round, 0.2);
      } else if (is_fertile && form_ == royal && v > 0.58) {
        feather(root, direction, normal, length * 0.57, bronze, Segment::round, 5, 0.026);
      } else if (is_fertile && form_ != royal) {
        segment(root, direction, normal, length * (form_ == deer ? 0.58 : 0.31), form_ == ostrich ? 0.014 : 0.008,
                form_ == deer ? c : bronze, Segment::small, 0);
      } else if (is_fine_) {
        const int divisions = form_ == royal ? 5 : form_ == bracken ? 10 : form_ == lady ? 6 : 7;
        const double half = form_ == royal || form_ == bracken ? 0.056 : form_ == lady ? 0.036 : 0.045;
        const bool is_round = form_ == copper || form_ == royal || form_ == leather;
        feather(root, direction, normal, length, c, is_round ? Segment::round : Segment::small, divisions,
                half * fullness);
      } else {
        const double width = form_ == sensitive ? 0.034
                             : is_christmas_    ? 0.023
                             : form_ == sword   ? 0.013
                             : form_ == deer    ? 0.018
                             : form_ == boston  ? 0.016
                                                : 0.015;
        segment(root, direction, normal, length, width * fullness, c,
                form_ == sword || form_ == ostrich ? Segment::saw : Segment::round,
                0.33 * sin(u * 7 + azimuth + 0.65 * sign));
      }
    }
}

void Fern::frond(int i, int count, double start) {
  const double age = (i + 0.28) / count;
  bool is_fertile = false;
  if (form_ == sensitive) is_fertile = i == 0 && rng_() < 0.45;
  else if (form_ == deer || form_ == royal || form_ == ostrich)
    is_fertile = i < int(std::floor(count * (is_cinnamon_ ? 0.24 : 0.19)));
  const double azimuth = start + i * turn + jitter() * 0.25;
  // One frond of a full crown is still rolled up.
  const bool is_juvenile = !is_cinnamon_ && count > 5 && i == int(std::floor(count * 0.25)) && !is_dry_;
  const double open = clamp(unfurl_ * (is_juvenile ? 0.25 : p_.variant == "unfurling" ? 0.35 + 0.59 * age : 1));
  const double vigour = 1 + 0.115 * jitter();

  Frond frond;
  frond.out = {sin(azimuth), 0, cos(azimuth)};
  frond.side = {cos(azimuth), 0, -sin(azimuth)};
  const double root = form_ == sensitive ? 0.23 : form_ == bracken ? 0.244 : form_ == nest ? 0.099 : 0.055;
  frond.base = frond.out * (root * sqrt(age));
  const double spread = is_fertile ? 0.19 : is_christmas_ ? 0.42 + 0.64 * age : 0.14 + 0.86 * pow(age, 0.68);
  frond.reach = spread_ * (form_ == sensitive ? 0.43 : is_maiden_ ? 0.54 : is_fine_ ? 0.75 : 0.86) * spread *
                (0.25 + 0.75 * open) * vigour;
  const double slope = form_ == sensitive                                    ? 0.37
                       : is_fertile                                          ? 0.15
                       : is_maiden_                                          ? 0.38
                       : form_ == ostrich || form_ == royal                  ? 0.51
                       : form_ == sword                                      ? 0.825
                       : form_ == boston || form_ == deer || form_ == tongue ? 0.89
                                                                             : 0.765;
  frond.rise = ((is_christmas_ ? 0.72 : 0.899) - slope * age * min(1.04, frond_arch_) * open) * vigour *
               (0.69 + 0.31 * open);
  const double lift = is_fertile        ? 0.041
                      : is_maiden_      ? 0.108
                      : form_ == boston ? 0.16 + 0.198 * age
                      : form_ == deer   ? 0.08 + 0.108 * age
                                        : 0.084 + 0.166 * age;
  frond.lift = lift * frond_arch_ * open;
  frond.skew = 0.124 * jitter();

  const double freshness = form_ == copper    ? clamp(1.2 - 3.4 * age)
                           : form_ == painted ? 0.74
                                              : 0.025 + 0.29 * pow(1 - age, 1.4);
  Colour colour = green_.lerp(tip_, freshness) * (1.06 - 0.21 * age + 0.32 * jitter());
  const double hue = sin(azimuth * 3.1) * p_.variation * (is_lobed_ ? 0.51 : 1);
  colour.r *= 0.89 + 0.24 * hue;
  colour.b *= 1.13 - 0.27 * hue;
  const Colour stalk = is_maiden_                    ? charcoal
                       : form_ == painted            ? purple
                       : is_fertile && form_ != deer ? bronze
                                                     : green_.lerp(tip_, 0.44);
  const double thick = is_maiden_ ? 0.0025 : is_strap_ ? 0.008 : 0.0048;
  const bool is_undivided = is_strap_ || is_lobed_;
  if (is_undivided && open > 0.064)
    stem([&](double t) { return frond.at(t * stipe_); }, frond.side, thick, thick * 0.68, stalk,
         int(max(3.0, std::ceil(28 * stipe_))));
  else stem([&](double t) { return frond.at(t); }, frond.side, thick, thick * 0.19, stalk, 28);

  if (open < 0.99) {
    const V3 top = frond.at(1), axis = frond.tangent(1), normal = frond.normal(1);
    const double radius = (0.012 + 0.048 * (1 - open)) * (is_maiden_ ? 0.68 : 1);
    const auto curl = [&](double t) {
      const double a = t * PI * 3.39, r = radius * (1 - 0.89 * t);
      return top + normal * (radius - r * cos(a)) + axis * (r * sin(a));
    };
    stem(curl, frond.side, radius * 0.157, radius * 0.094, tip_, 38, 6);
  }
  if (open <= 0.064) return;
  const double scale = (0.25 + 0.75 * open) * frond_width_ * vigour;
  if (is_undivided) simpleBlade(frond, colour, azimuth, scale);
  else if (is_maiden_) maidenhair(frond, colour, open);
  else pinnae(frond, colour, azimuth, age, open, scale, is_fertile);
}

double ridge(double phase, double power) { return pow(abs(cos(phase * PI)), power); }

// Three pictures of leaves and, in the third place, one of fibrous stalks, each `size` wide. The first starts at
// `origin` on both sides.
void paintSurfaces(Canvas& canvas, const Recipe& p, int origin, int size) {
  const Noise field(p.seed + 13);
  const Form form = formOf(p);
  const int n = canvas.n;
  const bool is_fan = form == delta || form == pedatum, is_strap = form == nest || form == tongue;
  const bool is_broad = is_strap || form == blue || form == paw, is_waxy = is_strap || form == paw || form == leather;
  const bool is_dry = p.variant == "dry";
  const double roughness = 0.23 + 0.68 * p.roughness + (is_dry ? 0.12 : is_waxy ? -0.074 : is_fan ? 0.05 : 0);
  const int pairs = is_strap ? 39 : is_broad ? 24 : form == sword ? 12 : 7;
  for (int panel = 0; panel < 4; panel++) {
    const bool is_stalk = panel == 2, is_long = is_broad && !is_stalk;
    const int index = is_long ? 0 : panel;
    for (int j = 0; j < size; j++) {
      // Each picture has a border of 5%. The veins go on through it, so that a long blade shows no seam.
      const double y = (j + 0.5) / size;
      const double t = is_long ? ((panel == 3 ? 2 : panel) + (y - 0.05) / 0.9) / 3 : y;
      for (int i = 0; i < size; i++) {
        const double u = (i + 0.5) / size, x = abs(2 * u - 1);
        const double a = u + 0.317 * index, b = is_long ? 2.7 * t : t + 0.271 * index;
        const double pigment = field.noise(a, b, 5, 8) - 0.5, patches = field.noise(a, b, 14, 25) - 0.5;
        const double grain = field.noise(a, b, 73, 119) - 0.5;
        const double warp = 0.29 * pigment + 0.105 * patches;
        const double rib = is_stalk || is_fan ? 0 : exp(-x * (is_broad ? 49 : 21)) * (1 - 0.68 * t);
        // Side veins leave the midrib at a shallow angle and fork towards the rim. Those of maidenhair ferns
        // spread from the stalk.
        const double branch = is_stalk ? 11 * u
                              : is_fan ? 9 * u + 0.41 * sin(7 * u + panel) * t
                                       : t * (pairs + index * 0.63) - x * (is_broad ? 4.55 : 1.7) * (1.22 - 0.52 * x) +
                                             0.34 * sin(17 * t + index);
        const double fork = is_fan ? t : x;
        const double vein = p.veins * (ridge(branch + warp, 14) * (0.87 - 0.36 * fork) +
                                       0.48 * ridge(2 * (branch + warp) + 0.42 * fork, 11) * fork);
        const double edge = is_stalk ? 0 : clamp((x - 0.73) * 4 + patches) * (0.6 + 0.37 * sin(18 * t + index));
        const double fleck = clamp((field.noise(a, b, 37, 64) + 0.34 * patches + 0.19 * pigment - 0.88) * 9);
        const double wear = is_stalk ? 0 : p.spots * (fleck + edge * (0.54 + patches) + (is_dry ? 0.29 : 0));
        const double lift = p.veins * rib;
        const double shade = 0.87 + 0.18 * pigment + 0.12 * patches + 0.056 * grain + (is_broad ? 0.21 : 0.14) * vein +
                             (form == nest ? -0.53 : 0.26) * lift - 0.046 * edge;
        const double warmth = 0.074 * pigment + 0.056 * patches + 0.05 * vein;
        const int column = origin + panel % 2 * size + i, row = origin + (panel >> 1) * size + j;
        const size_t pixel = size_t(row) * size_t(n) + size_t(column);
        const size_t k = 4 * pixel;
        canvas.albedo[k] = toByte(255 * (shade + warmth + 0.12 * wear));
        canvas.albedo[k + 1] = toByte(255 * (shade - 0.34 * wear));
        canvas.albedo[k + 2] = toByte(255 * (shade - warmth - 0.37 * wear));
        canvas.albedo[k + 3] = 255;
        canvas.orm[k] = toByte(255 * (0.96 + 0.04 * patches - 0.07 * wear));
        canvas.orm[k + 1] =
            toByte(255 * (roughness + 0.14 * pigment + 0.11 * patches + 0.09 * grain + 0.12 * wear - 0.042 * vein));
        canvas.orm[k + 3] = 255;
        canvas.height[pixel] = float(0.009 * grain + (is_broad ? 0.04 : 0.023) * vein + 0.11 * lift + 0.027 * patches +
                                     0.035 * pigment - 0.021 * wear);
      }
    }
  }
}

Mesh model(const Recipe& p) {
  Batch batch;
  Fern fern(batch, p);
  fern.draw();
  Mesh mesh = std::move(batch).geometry();
  const double width = p.spread / tables::cover(p.species).number("spread");
  for (size_t i = 0; i < mesh.corners(); i++) {
    const V3 at = mesh.position(i);
    mesh.setPosition(i, V3{at.x * width + at.y * p.lean, at.y, at.z * width} * p.height);
  }
  mesh.computeNormals();
  // The highlight runs on smoothly where a blade changes from one picture to the next.
  constexpr uint32_t row = Fern::blade_columns + 1;
  for (const uint32_t start : fern.seams)
    for (uint32_t k = start; k < start + row; k++) {
      const V3 normal = (mesh.normal(k) + mesh.normal(k - row)).normalized();
      mesh.setNormal(k, normal);
      mesh.setNormal(k - row, normal);
    }
  return mesh;
}

Canvas paint(const Recipe& p) {
  Canvas canvas(int(p.resolution));
  if (p.density == 0) return canvas;
  // From close by the surfaces stay in the picture, for the model. From afar they only lend their colours.
  const int n = canvas.n, size = p.isCloseup() ? n / 4 : min(64, n / 4), origin = p.isCloseup() ? n / 2 : 0;
  Canvas swatch(p.isCloseup() ? 0 : 2 * size);
  Canvas& surfaces = p.isCloseup() ? canvas : swatch;
  paintSurfaces(surfaces, p, origin, size);
  const Cloth cloth{surfaces.albedo, surfaces.orm, surfaces.n, double(origin), size * 4.0};
  ProjectedAtlas atlas(canvas, p, tables::cover(p.species).number("spread"), viewsOf(p), &cloth);
  Fern(atlas, p).draw();
  padCutouts(canvas, false);
  return canvas;
}

}  // namespace

Plant growFern(const Recipe& recipe) {
  Mesh mesh = recipe.isCloseup() ? model(recipe) : growCards(recipe);
  Plant plant;
  plant.push_back({std::move(mesh), finishMaps(paint(recipe), Surface::leaf, false), true});
  return plant;
}

}  // namespace treegen
