// Single flowers, and the bracts of heliconia. Ported from `blossom` and `cluster` in plants/flowers.js.
#include "plants/flower_parts.hpp"

namespace treegen {

using std::cos, std::sin, std::sqrt;

namespace {

// Half the width of a petal, how high its tip and its middle are, and the width of the disc, all as shares of the
// radius.
struct Petals {
  std::string_view form;
  double width, rise, arch, disc;  // without a width they fill the circle
};
constexpr Petals petals[] = {
    {"whorl", 0.44, 0.26, -0.13, 0.13},
    {"bunchberry", 0.47, 0.184, -0.11, 0.245},
    {"felicia", 0.134, 0.089, 0.036, 0.298},
    {"rayBand", 0.173, -0.092, 0.122, 0.41},
    {"hat", 0.239, -0.91, 0.043, 0.18},
    {"flannel", 0.143, 0.01, 0.067, 0.379},
    {"goblet", 0.381, 1.19, -0.21, 0.16},
    {"chalice", 0.315, 0.88, -0.192, 0.12},
    {"tickseed", 0.29, 0.045, 0.1, 0.28},
    {"fiveSpot", 0.65, 0.89, -0.26, 0.245},
    {"cup", 0.69, 0.7, -0.14, 0.15},
    {"star", 0.38, 0.62, -0.22, 0.245},
    {"cone", 0, -0.43, 0.095, 0.37},
    {"daisy", 0, -0.04, 0.095, 0.31},
    {"eye", 0, -0.04, 0.095, 0.31},
};
constexpr Petals usual_petals{"", 0, -0.04, 0.095, 0.245};

const Petals& petalsOf(std::string_view form) {
  const auto found = std::ranges::find(petals, form, &Petals::form);
  return found == std::end(petals) ? usual_petals : *found;
}

// Draws one flower. Everything is measured in its radius `r_`.
class Blossom {
 public:
  Blossom(Flower& flower, const V3& base, const V3& axis, double radius, const Colour& colour)
      : f_(flower),
        draw_(flower.draw),
        random_(flower.random),
        form_(flower.form),
        base_(base),
        axis_(axis),
        r_(radius),
        colour_(colour),
        around_(axis) {}
  void petals();
  void centre();

 private:
  struct Petal {
    double length, width, rise, arch;
  };
  Petal petal(int i, double angle, double reach) const;
  void stamens(const V3& middle, double height);

  Flower& f_;
  Surfaces& draw_;
  Random& random_;
  const std::string_view form_;
  const V3 base_, axis_;
  const double r_;
  const Colour colour_;
  const Frame around_;
  const Petals& shape_ = petalsOf(form_);
  const bool is_cup_ = form_ == "cup", is_cone_ = form_ == "cone", is_iris_ = form_ == "iris",
             is_star_ = form_ == "star";
  const bool is_susan_ = f_.p.species == "Black-eyed Susan";
  const int count_ = f_.s.count;
};

// The falls and the standards of an iris differ within a single whorl.
Blossom::Petal Blossom::petal(int i, double angle, double reach) const {
  const bool is_inner = i % 2 == 1;
  Petal petal{reach, r_ * (shape_.width ? shape_.width : 2.3 / count_), r_ * shape_.rise, r_ * shape_.arch};
  if (f_.wild) {
    if (form_ == "daisy" || is_cone_) {
      petal.width *= is_susan_ ? 1.21 : is_cone_ ? 0.91 : 1.12;
      petal.rise = r_ * (is_cone_ ? -0.39 : is_susan_ ? -0.12 : 0.018) + r_ * 0.18 * sin(angle * 2);
      petal.arch = r_ * (is_susan_ ? 0.18 : 0.093);
    } else if (is_star_) {
      petal.length *= 0.92;
      petal.width *= 1.18;
      petal.rise = r_ * 0.46;
    } else if (form_ == "fringe") {
      petal.rise = r_ * (is_inner ? 0.59 : 0.31);
      petal.width *= 0.84;
      petal.arch = -0.08 * r_;
    }
  }
  if (is_iris_) {
    if (is_inner) return {reach * 0.37, r_ * 0.135, r_ * 0.86, r_ * -0.1};
    return {reach, r_ * 0.385, r_ * -0.54, r_ * 0.44};
  }
  return petal;
}

void Blossom::petals() {
  const bool is_wild_star = f_.wild && is_star_, is_fringe = form_ == "fringe";
  const bool is_marked = form_ == "fiveSpot" || form_ == "eye";
  BladeStyle style;
  style.shape = is_wild_star ? 1.15 : form_ == "eye" ? 0.86 : is_cup_ ? 0.5 : 0.62;
  style.flare = is_wild_star ? 0.29 : is_cup_ ? 0.58 : 0.82;
  style.fold = is_cup_ ? 0.51 : 0.21;
  style.ripple = is_cup_ ? 0.21 : 0.095;
  style.notch = f_.wild && (form_ == "daisy" || is_cone_) ? 0.081 : 0;
  style.rows = 12;
  style.cols = 8;
  const double phase = random_() * PI;
  draw_.bead(base_ + axis_ * (-0.08 * r_), axis_, 0.21 * r_, 0.16 * r_, f_.leaf, 6, 3);
  for (int i = 0; i < count_; i++) {
    const double a = phase + 2 * PI * (i + 0.09 * sin(13 * i + phase)) / count_;
    const bool is_inner = i % 2 == 1;
    const V3 direction = around_(a);
    const double reach = r_ * (0.88 + 0.21 * random_());
    const Petal p = petal(i, a, reach);
    const Colour shade = colour_ * (0.9 + random_() * 0.25);
    style.panel = is_marked || (is_iris_ && !is_inner) ? 2 : 1;
    style.phase = a;
    const double rise = p.rise + (0.13 * random_() - 0.06) * r_;
    draw_.blade(base_, axis_, direction, p.length, p.width, rise, p.arch, shade, style);
    if (!is_fringe) continue;
    BladeStyle thin = style;
    thin.rows = 5;
    thin.cols = 2;
    for (const double tilt : {-0.12, 0.12})
      draw_.blade(base_, axis_, around_(a + tilt), reach * 1.14, p.width * 0.41, 0.18 * r_, 0, shade, thin);
  }
}

void Blossom::centre() {
  if (is_iris_) return;
  if (is_star_) {
    const V3 tip = base_ + axis_ * (0.59 * r_);
    draw_.tube(base_, tip, 0.052 * r_, 0.034 * r_, f_.core);
    draw_.bead(tip, axis_, 0.07 * r_, 0.13 * r_, colour_ * 0.71);
    return;
  }
  const bool is_hat = form_ == "hat";
  const double height = r_ * (is_hat ? 0.67 : is_cone_ ? 0.37 : is_susan_ ? 0.24 : 0.14);
  const double disc = is_susan_ ? 0.335 : shape_.disc;
  const V3 middle = base_ + axis_ * (r_ * (is_hat ? 0.59 : 0.074));
  draw_.bead(middle, axis_, r_ * disc, height, f_.core, 16, 7);
  if (form_ == "whorl" || form_ == "goblet" || form_ == "chalice") {
    for (int i = 0; i < 6; i++) {
      const V3 tip = base_ + axis_ * (r_ * (form_ == "whorl" ? 0.24 : 0.64)) + around_(i * PI / 3) * (0.11 * r_);
      draw_.tube(base_, tip, 0.015 * r_, 0.012 * r_, f_.core, 5);
      draw_.bead(tip, axis_, 0.033 * r_, 0.11 * r_, f_.core);
    }
    return;
  }
  stamens(middle, height);
}

// What stands on the disc: stamens on threads, the spines of a coneflower, or simply pollen.
void Blossom::stamens(const V3& middle, double height) {
  const double disc = is_susan_ ? 0.335 : shape_.disc;
  const bool is_spiny = is_cone_ || form_ == "fringe";
  const bool has_threads = is_cup_ || form_ == "fiveSpot";
  const int count = has_threads ? 27 : is_cone_ || is_susan_ ? 117 : 94;
  for (int k = 0; k < count; k++) {
    const V3 direction = around_(k * turn + 0.075 * sin(k * 7.3));
    const double t = sqrt((k + 0.5 + 0.23 * sin(k * 2.88)) / count);
    V3 at = middle + direction * (r_ * disc * t) + axis_ * (height * sqrt(1 - t * t));
    if (is_spiny) {
      const V3 out = (axis_ + direction * t).normalized();
      const V3 end = at + out * (r_ * (is_cone_ ? 0.115 : 0.29) * (0.63 + 0.57 * random_()));
      draw_.tube(at, end, 0.034 * r_, 0.008 * r_, f_.core, 4);
      draw_.bead(end, out, 0.015 * r_, 0.034 * r_, Colour(is_cone_ ? "#f08b19" : "#dcd3fc"), 4, 2);
      continue;
    }
    if (has_threads) {
      const V3 end = at + axis_ * (r_ * 0.14 * (0.72 + random_() * 0.42)) + direction * (r_ * 0.092);
      draw_.tube(at, end, 0.009 * r_, 0.007 * r_, f_.core, 4);
      at = end;
    }
    draw_.bead(at, axis_, r_ * (0.023 + 0.009 * sin(k * 1.81)), r_ * 0.041, f_.core * (0.88 + random_() * 0.5), 5, 3);
  }
}

// The axis of a head that leans a little to some side.
V3 leaningAxis(Random& random) {
  const V3 side = ray(random() * PI * 2);
  return (side * (0.08 + 0.2 * random()) + up).normalized();
}

// Heliconia: bracts in two rows, with a flower in each.
void drawBracts(Flower& f, const V3& base, const V3&, double, const Colour& colour) {
  constexpr double height = 0.22;
  const V3 axis = leaningAxis(f.random);
  const Frame around(axis);
  f.draw.tube(base, base + axis * height, 0.004, 0.0015, colour);
  for (int k = 0; k < 5; k++) {
    const double t = (k + 0.5) / 5;
    const V3 side = around(k * PI), origin = base + axis * (t * height);
    f.draw.blade(origin, axis, side, 0.098 * (1 - 0.31 * t), 0.021, 0.165, 0.005, colour,
                 {.panel = 1, .shape = 1.24, .fold = 0.78, .flare = -0.53, .rows = 11});
    f.draw.blade(origin, axis, side, 0.094 * (1 - 0.31 * t), 0.012, 0.157, 0.005, colour * 0.82,
                 {.panel = 1, .shape = 1.2, .fold = -0.25, .flare = -0.53});
    const V3 tip = origin + axis * 0.15 + side * 0.024;
    f.draw.tube(origin, tip, 0.009, 0.005, f.core);
    f.draw.bead(tip, axis, 0.005, 0.009, Colour("#49283a"));
    f.draw.bead(tip + axis * 0.009, axis, 0.004, 0.003, Colour("#ffe394"));
  }
}

}  // namespace

void drawBlossom(Flower& flower, const V3& base, const V3& axis, double radius, const Colour& colour) {
  Blossom blossom(flower, base, axis, radius, colour);
  blossom.petals();
  blossom.centre();
}

HeadDrawer clusteredHead(std::string_view form) {
  return form == "bract" ? drawBracts : nullptr;
}

}  // namespace treegen
