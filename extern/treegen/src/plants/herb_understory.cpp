// Herbs of the forest with a leafy stem of their own kind: the part of plants/herb.js for rows with `understory`.
#include "plants/herb.hpp"

namespace treegen {

using std::min, std::pow, std::sqrt;

namespace {

enum class Kind { seal, bell, breeches, zigzag, blue, heart };

Kind kindOf(std::string_view name) {
  constexpr std::string_view names[] = {"seal", "bell", "breeches", "zig", "blue", "heart"};
  return Kind(std::ranges::find(names, name) - std::begin(names));
}

class Understory {
 public:
  explicit Understory(Herb& herb)
      : h_(herb),
        s_(herb.s),
        draw_(herb.draw),
        random_(herb.random),
        kind_(kindOf(herb.s.understory)) {}
  void draw();

 private:
  void lamina(const V3& at, double angle, double scale, double rise);
  void heartLeaf(const V3& at, double angle, double length, double width, double rise);
  void feathery(const V3& at, double angle);
  void bell(const V3& at, double angle, double length, double radius);
  void spray(const V3& at, int count, double reach, double rise, double size, int petals);
  void crown();
  void shoot(int index);
  void flowersAt(const V3& at, double angle, double side, double t, int j);

  Herb& h_;
  const HerbRow& s_;
  Surfaces& draw_;
  Random& random_;
  const Kind kind_;
  const bool is_basal_ = kind_ == Kind::breeches;  // its leaves are at the ground
  const bool is_arching_ = kind_ != Kind::zigzag && kind_ != Kind::heart;
};

void Understory::lamina(const V3& at, double angle, double scale, double rise) {
  const double length = s_.length * scale, width = s_.width / 2 * scale * (kind_ == Kind::seal ? 1.38 : 1);
  if (kind_ == Kind::heart) return heartLeaf(at, angle, length, width, rise);
  draw_.blade(at, up, ray(angle), length, width, rise, length * 0.17, h_.leaf * (0.84 + random_() * 0.32),
              {.shape = 0.65, .flare = -0.38, .rows = 12, .cols = 6});
}

void Understory::heartLeaf(const V3& at, double angle, double length, double width, double rise) {
  const V3 joint = beside(at, angle, length * 0.73, rise + 0.033);
  h_.twig(at, joint, 0.0014);
  for (const double side : {-1.0, 1.0})
    draw_.blade(joint, up, ray(angle + side * 1.66), width, width * 0.76, -0.006, 0.006, h_.leaf,
                {.serration = 0.1, .shape = 0.42});
  draw_.blade(joint, up, ray(angle), length, width * 1.28, -rise, 0.016, h_.leaf,
              {.serration = 0.12, .shape = 0.58, .flare = -1.25, .rows = 22, .cols = 4});
}

// Leaflets in pairs, each of which is divided once more.
void Understory::feathery(const V3& at, double angle) {
  const V3 end = beside(at, angle, s_.length, 0.07 * (random_() - 0.5));
  h_.twig(at, end, 0.001);
  for (int j = 1; j <= 6; j++) {
    const V3 joint = at.lerp(end, j / 7.0);
    for (const double side : {-1.0, 1.0}) {
      const double b = angle + side * (1 + 0.41 * random_()), length = s_.width / 2 * (1.25 - 0.09 * j);
      const V3 tip = beside(joint, b, length, 0.01);
      h_.twig(joint, tip, 0.0006);
      for (int k = 1; k <= 6; k++)
        draw_.blade(joint.lerp(tip, k / 6.0), up, ray(b + (k % 2 ? 0.86 : -0.86)), 0.015, 0.004, 0.006, 0.003, h_.leaf,
                    {.rows = 4, .cols = 2});
    }
  }
}

// A flower that hangs down.
void Understory::bell(const V3& at, double angle, double length, double radius) {
  draw_.tube(at, beside(at, angle, length * 0.28, -length), radius * 0.42, radius, h_.tips, 7);
  for (int j = 0; j < 6; j++)
    draw_.blade(at, -up, ray(angle + j * 1.047), radius * 1.28, radius * 0.55, length * 1.1, -0.003, h_.tips,
                {.panel = 1, .rows = 7, .cols = 3, .torsion = 1.45});
}

// Flowers on thin stalks that start at one point.
void Understory::spray(const V3& at, int count, double reach, double rise, double size, int petals) {
  for (int k = 0; k < count; k++) {
    const double a = h_.phase + k * turn, t = (k + random_()) / count;
    const V3 tip = beside(at, a, reach * sqrt(t), rise * (1 - t * 0.34 + 0.25 * random_()));
    h_.twig(at, tip, 0.00065);
    h_.flower(tip, beside(up, a, 0.65, 0).normalized(), size, petals);
  }
}

// What grows at the ground.
void Understory::crown() {
  const double phase = h_.phase;
  if (kind_ == Kind::heart)
    for (int i = 0; i < 8; i++) lamina({}, phase + i * turn, 1.16, 0.04 + 0.1 * random_());
  if (!is_basal_) return;
  for (int i = 0; i < 6; i++) {
    const double a = phase + i * turn, scale = 0.72 + 0.36 * random_();
    const V3 at = beside({}, a, s_.spread * 0.19 * scale, min(0.07, s_.height * 0.39) * (0.5 + random_()));
    h_.twig({}, at, 0.0014);
    feathery(at, a);
  }
}

void Understory::shoot(int i) {
  const double height = s_.height * (!i ? 1 : 0.64 + 0.34 * random_());
  const double a = h_.phase + i * turn;
  const double reach = s_.spread * (is_arching_ ? 0.81 : 0.13 + 0.19 * random_());
  const Colour stalk = kind_ == Kind::blue ? Colour("#604a6c") : h_.leaf;
  V3 last;
  for (int j = 1; j <= s_.nodes; j++) {
    const double t = double(j) / s_.nodes, side = j % 2 ? 1 : -1, b = a + side * 1.29;
    V3 at =
        beside({}, a, reach * pow(t, is_arching_ ? 1.34 : 1.72), height * (is_arching_ ? 2.18 * t - 1.31 * t * t : t));
    if (kind_ == Kind::zigzag) at += ray(b) * 0.024;
    h_.twig(last, at, s_.height > 0.4 ? 0.0022 : 0.0011, stalk);
    last = at;
    if (t > (kind_ == Kind::heart ? 0.08 : 0.22) && !is_basal_ && (kind_ != Kind::heart || t < 0.68)) {
      const bool is_bell = kind_ == Kind::bell;
      lamina(is_bell ? at + ray(b) * -0.014 : at, b, 1.34 - 0.47 * t, is_bell ? -0.055 : 0.014);
    }
    flowersAt(at, a, side, t, j);
  }
  if (kind_ == Kind::bell) bell(last, a, 0.062, 0.009);
}

void Understory::flowersAt(const V3& at, double a, double side, double t, int j) {
  const double b = a + side * 1.29;
  if (kind_ == Kind::seal && t > 0.32 && t < 0.89) {
    for (const double sign : {-1.0, 1.0}) {
      const V3 bud = beside(at, b, 0.008 * sign, -0.016);
      h_.twig(at, bud, 0.0008);
      bell(bud, b, 0.019, 0.004);
    }
  } else if (kind_ == Kind::breeches && t > 0.37) {
    const V3 lip = beside(at, b, 0.008, -0.018);
    h_.twig(at, lip, 0.0011);
    for (const double sign : {-1.0, 1.0})
      draw_.tube(lip, beside(lip, a, 0.008 * sign, 0.016), 0.005, 0.002, h_.tips, 7);
    draw_.bead(lip, up, 0.005, 0.005, h_.core);
  } else if ((kind_ == Kind::blue || kind_ == Kind::zigzag) && t > 0.26) {
    spray(at, 10, 0.022, 0.019, 0.005, 6);
  } else if (kind_ == Kind::heart && t > 0.54) {
    const V3 branch = beside(at, j * turn + a, 0.27 * (1.27 - t), 0.105);
    h_.twig(at, branch, 0.0026);
    for (int k = 1; k <= 4; k++) {
      const V3 base = at.lerp(branch, k / 4.0), tip = beside(base, b + k * turn, 0.048, 0.052);
      h_.twig(base, tip, 0.0013);
      lamina(base, b, 0.29, 0.006);
      // Discs turn red with age. The last colour stays for what follows.
      h_.core = Colour(random_() < 0.38 ? "#b34737" : "#ffc12e");
      spray(tip, 5, 0.043, 0.026, 0.012, 13);
    }
  }
}

void Understory::draw() {
  crown();
  for (int i = 0; i < h_.count; i++) shoot(i);
}

}  // namespace

void drawUnderstory(Herb& herb) { Understory(herb).draw(); }

}  // namespace treegen
