// The heads that end a stem or a branch: `head` in plants/herb.js.
#include "plants/herb.hpp"

namespace treegen {

using std::cos, std::sin, std::sqrt;

namespace {

// Prairie Smoke: three flowers nod on curved stalks, and their cream petals can barely be seen.
void drawSmoke(Herb& h, const V3& at, double r, Colour colour) {
  Random& random = h.random;
  colour = colour.lerp(Colour("#a56b79"), 0.65);
  const double phase = random() * 6.28;
  for (int j = 0; j < 3; j++) {
    const V3 out = ray(phase + j * 2.0944);
    const double reach = 0.034 + random() * 0.021;
    V3 last = at;
    for (int k = 1; k <= 8; k++) {
      const double t = k / 8.0;
      const V3 next = at + out * (reach * sin(t * 1.57)) + up * (reach * t * (2 - 1.7 * t));
      h.twig(last, next, 0.00095, colour);
      last = next;
    }
    const V3 axis = (out * 0.34 - up).normalized();
    const Frame around(axis);
    h.draw.bead(last + axis * r, axis, 0.72 * r, r, colour, 8, 5);
    h.draw.bead(last + axis * (1.95 * r), axis, 0.37 * r, 0.24 * r, h.core);
    for (int k = 0; k < 5; k++)
      h.draw.blade(last, axis, around(k * 1.257), 0.56 * r, 0.22 * r, 2 * r, 0.21 * r, colour);
  }
}

// Rattlesnake Master: a ball covered with florets.
void drawGlobe(Herb& h, const V3& at, double r, const Colour& colour) {
  h.draw.bead(at, up, r * 0.72, r * 0.78, colour);
  for (int i = 0; i < 64; i++) {
    const double y = 1 - i / 32.0;
    const V3 axis = ray(i * turn) * sqrt(1 - y * y) + up * y;
    h.draw.bead(at + axis * (0.76 * r), axis, r * 0.15, r * 0.28, colour * (0.8 + h.random() * 0.45), 4, 2);
  }
}

void drawDaisy(Herb& h, const V3& at, double r, const Colour& colour) {
  Random& random = h.random;
  const HerbRow& s = h.s;
  const V3 side = ray(random() * 6.28);
  const V3 axis = (side + up * (s.drop ? 4 : 0.5 + random())).normalized();
  const Frame around(axis);
  // The petals of Gray-headed Coneflower hang from a tall cone. It is the only one for which `drop` is known.
  const bool is_cone = s.drop.has_value();
  h.draw.bead(is_cone ? at + axis * (0.39 * r) : at, axis, r * (is_cone ? 0.28 : 0.32), r * (is_cone ? 0.54 : 0.2),
              h.core, 12, 5);
  const BladeStyle style{.panel = 1, .notch = h.p.species == "Lanceleaf Coreopsis" ? 0.29 : 0.15, .flare = 0.75};
  for (int k = 0; k < s.rays; k++) {
    const V3 out = around(k * PI * 2 / s.rays);
    const double rise = r * (s.drop ? *s.drop : (random() - 0.7) * 0.32);
    h.draw.blade(at + out * (0.2 * r), axis, out, r * (is_cone ? 0.29 : 0.8), r * (s.rays > 15 ? 0.1 : 0.2), rise,
                 0.11 * r, colour, style);
  }
}

// Three broad petals.
void drawFlat(Herb& h, const V3& at, double r, const Colour& colour) {
  const V3 side = ray(h.random() * 6.28), axis = (side * (0.38 + h.random()) + up).normalized();
  const Frame around(axis);
  for (int k = 0; k < 3; k++)
    h.draw.blade(at, axis, around(k * 2.094), r, r * 0.62, r * 0.1, r * 0.04, colour,
                 {.panel = 1, .notch = 0.09, .flare = 1});
  h.draw.bead(at, axis, r * 0.17, r * 0.1, h.core);
}

// Asters.
void drawRays(Herb& h, const V3& at, double r, const Colour& colour) {
  Random& random = h.random;
  const bool is_smooth = h.p.species == "Smooth Aster";
  const V3 side = ray(random() * 6.28), axis = (side + up * (0.55 + random())).normalized();
  const Frame around(axis);
  // The disc of one of them is raised above the bases of the petals, which overlap.
  if (h.p.species == "New England Aster") h.draw.bead(at + axis * (r * 0.15), axis, r * 0.45, r * 0.22, h.core, 10, 4);
  else h.draw.bead(at, axis, r * (is_smooth ? 0.41 : 0.32), r * 0.17, h.core);
  const double width = h.s.ray_width ? h.s.ray_width : is_smooth ? 0.126 : 0.075;
  for (int i = 0; i < (is_smooth ? 27 : 54); i++) {
    const double reach = r * (0.83 + 0.21 * random()), rise = r * (random() - 0.5) * 0.45;
    h.draw.blade(at, axis, around(i * turn), reach, r * width, rise, r * 0.13, colour,
                 {.panel = 1, .flare = 0.8, .rows = 3, .cols = 1});
  }
}

// Many florets on thin stalks: flat or domed heads.
class Florets {
 public:
  Florets(Herb& herb, const V3& at, double r, const Colour& colour)
      : h_(herb),
        draw_(herb.draw),
        head_(herb.s.head),
        at_(at),
        r_(r),
        colour_(colour) {}
  void draw();

 private:
  // How high a floret stands in the head, as a share of its radius.
  double level(double t) const;
  void corymb(const V3& end, double w, const Colour& colour);
  void umbellet(const V3& end, const Colour& colour);
  void hood(const V3& end, double w, const Colour& colour);
  void fuzz(const V3& end, double w, int j, const Colour& colour);

  Herb& h_;
  Surfaces& draw_;
  const std::string_view head_;
  const V3 at_;
  const double r_;
  const Colour colour_;
  const bool is_frost_ = head_ == "frost", is_fuzz_ = head_ == "fuzz", is_cyme_ = head_ == "cyme";
  const bool is_corymb_ = head_ == "corymb", is_compound_ = head_ == "compound";
};

double Florets::level(double t) const {
  if (is_frost_) return 0.55 - 0.3 * t;
  const double top = h_.s.is_spotted                        ? 0.44
                     : h_.p.species == "Butterfly Milkweed" ? 0.14
                     : is_cyme_                             ? 0.51
                     : h_.s.has_habit                       ? 0.39
                                                            : 0.16;
  return top * (1 - t);
}

void Florets::draw() {
  Random& random = h_.random;
  const Frame around(up);
  if (is_frost_) draw_.bead(at_, up, r_ * 0.95, r_ * 0.57, Colour("#abbba1"), 9, 4);
  const int count = h_.s.satellite && r_ == h_.s.satellite ? 48 : h_.s.florets;
  const double w = r_ * (is_frost_ ? 0.84 : 0.87) / sqrt(count);
  for (int j = 0; j < count; j++) {
    const double t = (j + 0.5) / count, z = level(t);
    const V3 out = around(j * turn + 0.18 * random());
    const V3 end = at_ + out * (r_ * sqrt(t)) + up * (r_ * (z + 0.1 * random()));
    const Colour colour = colour_ * (0.75 + 0.52 * random());
    const V3 joint = at_.lerp(end, 0.55) + up * (is_corymb_ || is_fuzz_ ? -0.25 * r_ : 0);
    h_.twig(at_, joint, w * 0.11);
    h_.twig(joint, end, w * 0.09);
    if (is_compound_) umbellet(end, colour);
    else draw_.bead(end, up, w, w * 0.77, colour, 5, 2);
    if (is_corymb_) corymb(end, w, colour);
    if (is_cyme_ && j % 6) draw_.bead(end + up * (w * 0.7), up, w * 0.53, w * 0.53, h_.core, 5, 2);
    if (is_cyme_) hood(end, w, colour);
    if (is_fuzz_ || is_frost_) fuzz(end, w, j, colour);
  }
}

void Florets::corymb(const V3& end, double w, const Colour& colour) {
  for (int k = 0; k < 7; k++)
    draw_.blade(end, up, ray(k * turn), w * 1.18, w * 0.32, w * 0.88, w * 0.22, colour,
                {.panel = 1, .rows = 2, .cols = 1});
}

void Florets::umbellet(const V3& end, const Colour& colour) {
  for (int k = 0; k < 15; k++) {
    const V3 bud = end + ray(k * turn) * (0.008 * sqrt(k / 15.0)) + up * (0.007 - 0.00033 * k + 0.002 * h_.random());
    h_.twig(end, bud, 0.00045);
    draw_.bead(bud, up, 0.0038, 0.0036, colour, 5, 2);
  }
}

// Petals that are turned back below the five hoods of a milkweed.
void Florets::hood(const V3& end, double w, const Colour& colour) {
  const Frame around(up);
  for (int k = 0; k < 5; k++) {
    const V3 side = around(k * 1.257);
    draw_.blade(end, up, side, w * 1.21, w * 0.42, -w * 0.85, w * 0.46, colour, {.panel = 1, .rows = 3, .cols = 1});
    draw_.bead(end + up * (w * 0.74) + side * (w * 0.42), up, w * 0.25, w * 0.4, h_.core, 4, 2);
  }
}

void Florets::fuzz(const V3& end, double w, int j, const Colour& colour) {
  for (int k = 0; k < 5; k++) {
    const V3 out = ray(k * turn + j);
    draw_.blade(end + out * (w * 0.4), up, out, w * 0.7, w * (is_fuzz_ ? 0.063 : 0.19), w * (0.52 + h_.random()), 0,
                k == 0 && is_frost_ ? h_.core : colour, {.panel = 1, .rows = 2, .cols = 1});
  }
}

}  // namespace

void drawHead(Herb& h, const V3& at, double r) {
  const std::string_view head = h.s.head;
  const Colour colour = h.tips * (0.82 + 0.36 * h.random());
  if (h.has_buds) return h.draw.bead(at, up, r * 0.25, r * 0.36, h.leaf);
  if (head == "smoke") return drawSmoke(h, at, r, colour);
  if (head == "globe") return drawGlobe(h, at, r, colour);
  if (head == "daisy") return drawDaisy(h, at, r, colour);
  if (head == "flat") return drawFlat(h, at, r, colour);
  if (head == "ray") return drawRays(h, at, r, colour);
  Florets(h, at, r, colour).draw();
}

}  // namespace treegen
