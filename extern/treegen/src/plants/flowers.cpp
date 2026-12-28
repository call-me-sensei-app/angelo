// Flowers with a stem each: the stems, the leaves of those that have no better ones, and which head belongs on top.
// Ported from plants/flowers.js.
#include "plants/flowers.hpp"

#include "plants/flower_parts.hpp"

namespace treegen {

using std::abs, std::max, std::pow, std::sin, std::sqrt;

FlowerRow::FlowerRow(const Row& cover)
    : form(cover.text("form")),
      count(int(cover.number("count"))),
      size(cover.number("size")),
      core(cover.text("core")),
      stems(cover.maybe("stems")),
      stature(cover.maybe("stature")),
      blade_length(cover.number("bladeLength")),
      blade_width(cover.number("bladeWidth")) {}

Stem::Stem(const Recipe& recipe, std::string_view form, bool is_wild, double angle, const V3& out, double spread,
           double height, double curve)
    : out_(out),
      bend_(ray(angle)),
      spread_(spread),
      height_(height),
      curve_(curve),
      lean_(recipe.lean * height),
      sweep_(recipe.variant == "windswept" ? 0.21 : 0) {
  // How far from the middle it starts, and how much further it leans out.
  if (form == "twin") foot_ = 0.84, reach_ = 0;
  else if (is_wild) foot_ = 0.23, reach_ = 0.42;
  else if (recipe.species == "Blue Flag Iris") foot_ = 0.37, reach_ = 0.065;
  else foot_ = 0.25, reach_ = 0.54;
}

V3 Stem::operator()(double t) const {
  V3 point = out_ * (spread_ * (foot_ + reach_ * t) + 0.026 * sin(t * PI)) + bend_ * (curve_ * sin(PI * t));
  point.y = height_ * t - 0.014;
  point.x += lean_ * t + sweep_ * t * t;
  return point;
}

namespace {

// Sheaths that overlap in one plane for every root, shorter towards both sides.
void drawIrisFan(Flower& f, const Stem& stem, int index) {
  const V3 root = stem(0.015);
  const double angle = index * 0.23 + 0.22 * f.random();
  for (int j = -4; j <= 4; j++) {
    const V3 side = ray(angle + (j < 0 ? PI : 0) + 0.06 * f.random());
    const double edge = abs(j) / 4.0;
    const double width = 0.014 + 0.003 * f.random(), rise = 0.94 - 0.29 * edge + 0.07 * f.random();
    const Colour shade = f.leaf * (0.78 + 0.39 * f.random());
    f.draw.blade(root + side * (0.029 * edge), up, side, 0.025 + 0.29 * pow(edge, 1.5), width, rise, 0.08 * edge, shade,
                 {.shape = 0.34, .fold = 0.19, .flare = -0.83, .rows = 14});
  }
}

// How the leaves of a form are placed and shaped.
struct Foliage {
  std::string_view form;
  bool is_iris = form == "iris", is_torch = form == "torch";
  bool is_fan = is_iris || is_torch || form == "bells";   // straps that stand up
  bool is_fine = form == "cup";                          // feathery
  bool is_basal = is_fan || form == "eye";               // all from the ground
  int count = is_torch ? 11 : is_basal ? 6 : form == "bract" ? 4 : 8;
};

class Leaf {
 public:
  Leaf(Flower& flower, const Foliage& kind, const V3& root, double angle, double length, const Colour& colour)
      : f_(flower),
        draw_(flower.draw),
        kind_(kind),
        root_(root),
        side_(ray(angle)),
        angle_(angle),
        length_(length),
        colour_(colour) {}
  void draw();

 private:
  void threefold();
  void strap();
  void round();
  void simple();

  Flower& f_;
  Surfaces& draw_;
  const Foliage& kind_;
  V3 root_, side_;
  double angle_, length_;
  Colour colour_;
};

void Leaf::draw() {
  const std::string_view form = f_.form;
  if (form == "tickseed") threefold();
  else if (kind_.is_fan || form == "bract") strap();
  else if (form == "fiveSpot") round();
  else simple();
}

void Leaf::threefold() {
  const V3 joint = root_ + side_ * (length_ * 0.53) + up * 0.058;
  draw_.tube(root_, joint, 0.003, 0.002, f_.leaf);
  for (const double angle : {-0.84, 0.0, 0.84})
    draw_.blade(joint, up, ray(angle_ + angle), length_ * 0.62, 0.014, 0.032, 0.012, colour_,
                {.ripple = 0.27, .rows = 7, .cols = 4});
}

void Leaf::strap() {
  Random& random = f_.random;
  const BladeStyle style{.fold = 0.24, .rows = 12};
  if (!kind_.is_fan) return draw_.blade(root_, up, side_, 0.23, 0.071, 0.31, 0.075, colour_, style);
  const double reach = kind_.is_torch ? 0.13 + 0.34 * random() : 0.054 + 0.21 * random();
  const double rise = (kind_.is_iris ? 0.44 : 0.19) + 0.43 * random();
  draw_.blade(root_, up, side_, reach, kind_.is_torch ? 0.019 : 0.012, rise, kind_.is_torch ? 0.17 : 0.075, colour_,
              style);
}

// One round leaf on a stalk.
void Leaf::round() {
  const V3 joint = root_ + side_ * length_ + up * 0.035;
  draw_.tube(root_, joint, 0.004, 0.002, f_.leaf);
  draw_.blade(joint, up, side_, 0.085, 0.05, 0.036, -0.018, colour_,
              {.shape = 0.38, .fold = 0.37, .flare = -0.56, .ripple = 0.07});
}

void Leaf::simple() {
  const double width = kind_.is_fine ? 0.009 : kind_.is_basal ? 0.03 : 0.023;
  const double rise = kind_.is_basal ? 0.2 * f_.random() + 0.068 : length_ * 0.43;
  draw_.blade(root_, up, side_, length_, width, rise, 0.032, colour_, {.ripple = 0.1});
  if (!kind_.is_fine) return;
  for (int j = 1; j <= 6; j++) {
    const double u = j / 8.0;
    const V3 point = root_ + side_ * (length_ * u) + up * (length_ * 0.43 * u + 0.128 * u * (1 - u));
    draw_.blade(point, up, ray(angle_ + (j % 2 ? 0.71 : -0.71)), length_ * 0.42, 0.005, 0.018, 0.013, colour_,
                {.rows = 4, .cols = 2});
  }
}

void drawFoliage(Flower& f, const Stem& stem, int index) {
  if (f.wild) return drawWildLeaves(f, stem, index);
  if (f.s.stems) return drawFieldLeaves(f, stem, index);
  if (f.p.species == "Blue Flag Iris") return drawIrisFan(f, stem, index);
  Random& random = f.random;
  if (f.form == "trout") {
    for (const double sign : {-1.0, 1.0})
      f.draw.blade(stem(0.03), up, ray(index * turn) * sign, 0.29, 0.093, 0.22, 0.08, f.leaf,
                   {.shape = 0.65, .fold = 0.32, .phase = double(index)});
    return;
  }
  const Foliage kind{f.form};
  for (int k = 0; k < kind.count; k++) {
    const double t = double(k) / kind.count;
    const double a = kind.is_fan ? index * turn + k * PI + 0.2 * random() : index * turn + k * turn;
    const V3 root = stem(kind.is_basal ? 0.035 : 0.08 + t * 0.73);
    const double length = (0.14 + 0.093 * random()) * (1 - 0.62 * t);
    const Colour colour = f.leaf * ((0.64 + 0.7 * random()) * (0.88 + 0.36 * t));
    Leaf(f, kind, root, a, length, colour).draw();
  }
}

// A second flower of a cornflower that is still closed, on a stalk of its own.
void drawBud(Flower& f, const Stem& stem, const V3& out, double height, double r) {
  const V3 origin = stem(0.59), bend = origin + out * 0.07 + up * (height * 0.27);
  const V3 hook = bend + out * 0.041 + up * 0.046;
  f.draw.tube(origin, bend, 0.0031, 0.0026, f.leaf, 4);
  f.draw.tube(bend, hook, 0.0026, 0.0021, f.leaf, 4);
  f.draw.bead(hook, up, r * 0.19, r * 0.29, f.leaf * 1.21, 7, 5, "ribbed");
}

// The height of the stems, as a share of the whole plant.
double statureOf(const Flower& f, bool is_clustered) {
  if (f.wild) return f.wild->stature;
  if (f.s.stature) return *f.s.stature;
  return is_clustered ? 0.6 : 0.86;
}

}  // namespace

void drawFlowers(const Recipe& p, Sink& sink, Random& random) {
  if (!p.density) return;
  const FlowerRow s(tables::cover(p.species));
  const WildHabit* wild = wildHabit(p.species);
  const std::string_view form = s.form;
  Surfaces draw(sink, p);
  const double fade = p.variant == "faded" ? 0.55 : 0;
  const Colour tips = Colour(p.tips).lerp(Colour("#dcb78a"), fade);
  Flower flower{p, s, wild, draw, random, form, Colour(p.leaf).lerp(Colour("#bc903f"), fade), s.core};

  HeadDrawer head = fieldHead(form);
  if (!head) head = spireHead(form);
  if (!head) head = clusteredHead(form);
  const double stems = wild ? wild->stems : s.stems.value_or(head ? 4 : 7);
  const int count = int(max(1.0, rounded(stems * p.density *
                                         (p.variant == "sparse" ? 0.5
                                          : p.variant == "peak" ? 1.55
                                                                : 1))));
  const double stature = statureOf(flower, head);
  const double girth = form == "bract" || form == "torch" ? 0.01 : 0.0043;
  // In the bed that was surveyed, a head of bergamot is 35 mm wide and not 14 cm.
  const double size = (p.prairie_mesh ? 0.017 : s.size) * (wild && form == "daisy" ? 1.14 : 1);
  const double phase = random() * PI * 2;
  for (int i = 0; i < count; i++) {
    const V3 out = ray(i * turn + phase + 0.23 * random());
    const double spread = sqrt((i + 0.2) / count) * p.spread;
    const double height = stature * (0.82 + 0.32 * random()) - 0.14 * spread;
    const double curve = (random() - 0.5) * (wild ? 0.183 : 0.093) * p.variation;
    const Stem stem(p, form, wild, i * turn + phase + PI / 2, out, spread, height, curve);
    for (int j = 0; j < 12; j++)
      draw.tube(stem(j / 12.0), stem((j + 1) / 12.0), girth * (1 - j / 36.0), girth * (1 - (j + 1) / 36.0),
                flower.leaf);
    drawFoliage(flower, stem, i);
    const V3 top = stem(1);
    const double r = size * (0.9 + random() * 0.34);
    const Colour colour = tips * (1 + (random() - 0.5) * p.variation * 0.68);
    if (form == "fringe" && i % 3 == 1) drawBud(flower, stem, out, height, r);
    if (p.variant == "buds" && i % 4 != 0) {
      draw.bead(top, up, r * 0.27, r * 0.52, colour);
      draw.bead(top + up * (-r * 0.27), up, r * 0.29, r * 0.32, flower.leaf);
    } else if (head) head(flower, top, out, r, colour);
    else {
      const V3 axis = out * (wild ? 0.27 + random() * 1.16 : 0.19 + random() * 0.77) + up;
      drawBlossom(flower, top, axis.normalized(), r, colour);
    }
  }
}

}  // namespace treegen
