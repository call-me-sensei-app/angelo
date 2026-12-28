#include "shrub_blooms.hpp"

#include <algorithm>

#include "../plants/surfaces.hpp"

namespace treegen {

namespace {

using exact::cos, exact::sin, std::max, std::sqrt;

constexpr double centimetre = 0.0122;
const double turn = PI * (3 - sqrt(5));

struct Cross {
  V3 u, v;
};
Cross across(const V3& axis) {
  V3 u = up.cross(axis);
  if (u.lengthSq() < 1e-4) u = {1, 0, 0};
  u = u.normalized();
  return {u, axis.cross(u)};
}
V3 around(const Cross& cross, double angle) { return cross.u * cos(angle) + cross.v * sin(angle); }

// One flower, head or raceme at a node. Each card keeps its attachment at its foot.
class Arrangement {
 public:
  Arrangement(Foliage& leaves, const Row& style, const V3& node, const V3& out, double unit, double clear, int tile,
              bool is_shared)
      : leaves_(leaves),
        s_(style),
        node_(node),
        out_(out),
        clear_(clear),
        tile_(tile),
        has_stalks_(tile != 3 && !is_shared && !style.has("second.form")),
        size_(style.number("cm") * centimetre * unit * (0.88 + 0.24 * leaves.random())),
        half_(bloomCardWidth(style)),
        tone_(style.number("tone", 1.5)),
        hang_(style.number("hang")),
        count_(int(style.number("n1", 1))) {
    const bool is_along = style.number("along") != 0;
    lift_ = style.number("lift") * size_ + (is_along || hang_ ? 0 : clear);
    // A raceme hangs in front of the leaves, not among them.
    if (hang_ && !is_along)
      node_ += out * (clear * style.number("stand", 1.3));
    else if (is_along && !style.number("hug"))
      node_ += out * (clear * 0.8);
  }

  void place() {
    const std::string_view form = s_.text("form"), place = s_.text("place");
    if (place == "column")
      column();
    else if (place == "whorls")
      whorls();
    else if (place == "goblet")
      goblet();
    else if (place == "head" || form == "patch")
      head();
    else if (form == "spike" || form == "tube" || form == "brush" || form == "panicle")
      axis();
    else if (form == "bead")
      beads();
    else if (form == "puff")
      ball();
    else if (form == "berry" || form == "capsule")
      fruit();
    else
      open();
  }

 private:
  double random() { return leaves_.random(); }

  void stalk(const V3& from, const V3& to, double width = 0.03) {
    const V3 step = to - from;
    const double length = step.length();
    if (length < 1e-5 || !has_stalks_) return;
    const V3 axis = step * (1 / length);
    leaves_.bloom(from, axis, across(axis).u, length * 1.04, width * size_ / length, 3, 0.95, out_, 0, 0.5);
  }
  // A card that is seen from the front when one looks along the axis.
  void facing(const V3& axis, const V3& centre, double width, double tint, int tile, double cup, double spin = 0) {
    const auto [u, v] = across(axis);
    const V3 dir = v * cos(spin) + u * sin(spin), side = axis.cross(dir), normal = (axis + up * 0.5).normalized();
    leaves_.bloom(centre + dir * (-width / 2), dir, side, width, 0.5, tile, tint, normal, cup, -cup * 1.5);
  }
  // Cards that share their middle line.
  void crossed(const V3& base, const V3& dir, double length, double half, int tile, double tint, int planes,
               double spin = 0) {
    const Cross cross = across(dir);
    const V3 normal = (out_ + up * 0.7).normalized();
    for (int k = 0; k < planes; k++)
      leaves_.bloom(base, dir, around(cross, spin + k * PI / planes), length, half, tile, tint, normal, 0,
                    s_.number("round", 0.45));
  }

  void open();
  void ball();
  void axis();
  void column();
  void beads();
  void whorls();
  void head();
  void goblet();
  void fruit();

  Foliage& leaves_;
  const Row& s_;
  V3 node_;
  const V3 out_;
  const double clear_;
  const int tile_;
  const bool has_stalks_;  // unless something else is painted where the stalk would be
  const double size_, half_, tone_, hang_;
  const int count_;
  double lift_ = 0;
};

void Arrangement::open() {
  const double rise = s_.number("rise", 0.35), column = s_.number("column");
  for (int i = 0; i < count_; i++) {
    V3 axis = out_ + up * rise;
    if (count_ > 1) axis = axis + radial(i * turn + random()) * 0.75 + up * (i ? 0 : 0.4);
    axis = axis.normalized();
    const V3 centre = node_ + axis * (lift_ + size_ * (count_ > 1 ? s_.number("gather", 0.55) : 0.12));
    if (lift_ || count_ > 1) stalk(node_, centre);
    const double tint = tone_ * (0.95 + 0.1 * random()), spin = random() * 6;
    facing(axis, centre, size_, tint, tile_, s_.number("cup", 0.16) * 0.55, spin);
    if (column) crossed(centre + axis * (-size_ * 0.08), axis, size_ * column, 0.16, 3, tone_, 2);
  }
}

void Arrangement::ball() {
  for (int i = 0; i < count_; i++) {
    V3 axis = (out_ + up * s_.number("rise", 0.6)).normalized();
    if (count_ > 1) axis = (axis + radial(i * turn) * 0.8).normalized();
    const V3 centre = node_ + axis * (lift_ + size_ * (count_ > 1 ? 0.3 + 0.5 * i / count_ : 0.4));
    if (lift_) stalk(node_, centre);
    // Three upright discs about one line keep a full round outline from every side.
    crossed(centre + up * (-size_ / 2), up, size_, 0.5, tile_, tone_, 3, i);
  }
}

void Arrangement::axis() {
  const bool is_group = count_ > 1, has_mouth = s_.has("second.form");
  const double stand = hang_ ? 0 : s_.number("stand"), pedicel = s_.number("pedicel");
  for (int i = 0; i < count_; i++) {
    const V3 spread = is_group && !(s_.number("leader") && !i) ? radial(i * turn + random()) : V3{};
    const V3 dir = (up * (hang_ ? -hang_ : s_.number("rise", 1)) + out_ * s_.number("lean", 0.35) +
                    spread * (is_group ? s_.number("fan", 0.6) : 0))
                       .normalized();
    V3 base = node_;
    if (s_.is("form", "tube")) base += dir * lift_;
    if (stand) {
      // Lifts an upright cluster on its own stalk, clear of the leaves.
      base += dir * (clear_ * stand);
      stalk(node_, base);
    }
    const double length = size_ * (is_group ? 1 - s_.number("vary", 0.3) * (double(i) / count_) : 1);
    if (pedicel) {
      // Nodding bells hang side by side, each from its own arched pedicel.
      base = base + spread * (size_ * pedicel) + up * (size_ * (0.45 + 0.3 * random()));
      stalk(node_, base, 0.05);
    }
    const double tint = tone_ * (0.94 + 0.1 * random()), spin = random() * 3;
    crossed(base, dir, length, half_, tile_, tint, int(s_.number("planes", 2)), spin);
    // A tube that points at the viewer still shows its open mouth.
    if (has_mouth) facing(dir, base + dir * (length * 0.9), length * 2.3 * half_, tone_, 3, 0.05, i);
  }
}

// A round spike: curved panels close a cylinder under a domed tip.
void Arrangement::column() {
  constexpr int panels = 6;
  const V3 axis = (up + out_ * s_.number("lean", 0.12)).normalized();
  const Cross cross = across(axis);
  const double radius = size_ * half_ * 0.95, body = size_ - radius * 0.85, half = radius * sin(PI / panels) * 1.75;
  const double bulge = radius * (1 - cos(PI / panels)) * 2.8;
  for (int i = 0; i < panels; i++) {
    const V3 ring = around(cross, i * 2 * PI / panels), side = axis.cross(ring);
    leaves_.bloom(node_ + ring * radius, axis, side, body, half / body, tile_, tone_, (ring + up * 0.35).normalized(),
                  -bulge / body, 0.6);
    // Rounded scales lean together over the top and meet at the tip.
    const V3 arc = (axis * 0.5 - ring).normalized(), crown = (ring + axis * 1.2).normalized();
    const V3 middle = node_ + axis * (body + radius * 0.2) + ring * (radius * 0.46);
    leaves_.bloom(middle + arc * (-radius * 0.68), arc, side, radius * 1.36, 0.5, 3, tone_ * 0.95, crown, -0.07, 0.6);
  }
  // Cross sections of full length carry the loose outer styles.
  for (int k = 0; k < 4; k++) {
    const V3 side = around(cross, k * PI / 4);
    V3 front = side.cross(axis);
    if (front.dot(out_) < 0) front = -front;
    leaves_.bloom(node_, axis, side, body, size_ / body * half_ * 1.19, tile_, tone_,
                  (front + out_ * 0.5 + up * 0.4).normalized(), 0, 0.3);
  }
}

// Separate round berries about a stalk, each a front and a back shell.
void Arrangement::beads() {
  const int count = max(1, int(rounded(s_.number("n", 3) * (0.75 + 0.5 * random()))));
  const double spin = 6 * random();
  const V3 axis = (up * (hang_ ? -hang_ : s_.number("rise", 1)) + out_ * 0.7).normalized();
  const Cross cross = across(axis);
  const double radius = count < 2 ? 0 : size_ * s_.number("gather", 0.56) * sqrt(count);
  const V3 centre = node_ + axis * (lift_ + size_ * 0.45);
  if (lift_) stalk(node_, centre, 0.12);
  for (int i = 0; i < count; i++) {
    const double q = count < 2 ? 0 : sqrt((i + 0.3) / count);
    const V3 ring = around(cross, spin + i * turn);
    const V3 point = centre + ring * (radius * q) + axis * (radius * s_.number("depth", 0.7) * sqrt(1 - q * q));
    const V3 front = (ring * q + out_ * 0.8).normalized();
    const double width = size_ * (0.88 + 0.2 * random()), tint = tone_ * (0.92 + 0.14 * random());
    for (const V3& face : {front, -front}) {
      const V3 dir = across(face).v;
      leaves_.bloom(point + face * (0.44 * width) + dir * (-width / 2), dir, face.cross(dir), width, 0.5, tile_, tint,
                    face, -0.44, 1);
    }
  }
}

// Whorls like balls, threaded on an extension of the shoot.
void Arrangement::whorls() {
  const int count = int(s_.number("n1", 3));
  const V3 axis = (out_ * 0.18 + up).normalized();
  const double length = size_ * s_.number("pitch", 1.15) * count;
  crossed(node_, axis, length, 0.02, 3, 1, 2);
  for (int i = 0; i < count; i++) {
    const double share = 1 - 0.2 * i;
    const V3 centre = node_ + axis * (length * (i + 0.55) / count);
    facing(axis, centre, size_ * share, tone_, tile_, 0.2, i);
    crossed(centre + axis * (-size_ * share / 2), axis, size_ * share, 0.5, tile_, tone_, 2, i);
  }
}

// A dense head: many cards on a dome, a globe, a cone or a flat disc.
void Arrangement::head() {
  const std::string_view shape = s_.text("head");
  const bool is_globe = shape == "globe", is_cone = shape == "cone", is_flat = shape == "flat";
  const int count = int(s_.number("cards", 9)), rays = int(s_.number("rays"));
  const double depth = s_.number("depth", is_globe ? 1 : is_cone ? 1.7 : is_flat ? 0.3 : 0.62), radius = size_ / 2;
  const V3 axis = hang_ ? -up : (up * s_.number("rise", 1.1) + out_ * 0.55).normalized();
  const Cross cross = across(axis);
  const V3 centre = node_ + axis * (lift_ + (is_globe ? radius * 0.8 : radius * 0.25));
  stalk(node_, centre, 0.04);
  const double spin = random() * 6;
  for (int i = 0; i < count; i++) {
    const double t = (i + 0.5) / count, a = spin + i * turn;
    const V3 ring = around(cross, a);
    V3 point, normal;
    double patch;
    if (is_cone) {
      // Rows get shorter towards the tip, so the cards are shared out by area.
      const double y = 1 - std::pow(1 - t, 0.68), r = radius * (1 - 0.8 * y);
      point = centre + ring * (r * 0.6) + axis * (2 * radius * depth * y * 0.88);
      normal = ring + axis * (0.16 + 1.8 * std::pow(y, 6));
      patch = radius * (1.62 - 0.78 * y) * sqrt(10.0 / count);
    } else if (is_flat) {
      const double r = sqrt(t);
      point = centre + ring * (radius * 0.76 * r) + axis * (radius * depth * (1 - r * r));
      normal = ring * (0.8 * r * r) + axis;
      patch = radius * 1.05 * sqrt(9.0 / count);
    } else {
      const double y = 1 - t * (is_globe ? 1.72 : 1.02), r = sqrt(max(0.0, 1 - y * y));
      point = centre + ring * (radius * 0.78 * r) + axis * (radius * 0.78 * y * depth);
      normal = ring * r + axis * y;
      patch = radius * (is_globe ? 1.24 : 1.12) * sqrt(11.0 / count);
    }
    facing(normal.normalized(), point, patch, tone_ * (0.93 + 0.12 * random()), tile_, -0.2, a);
  }
  // Large sterile florets in one plane around the head.
  for (int i = 0; i < rays; i++) {
    const double a = spin + i * 2 * PI / rays;
    const V3 ring = around(cross, a);
    facing((axis + ring * 0.35).normalized(), centre + ring * (radius * 1.18) + axis * (radius * 0.16), radius * 0.66,
           tone_ * 1.04, 3, 0.05, a);
  }
}

// Rows of bracts around a bowl.
void Arrangement::goblet() {
  const V3 axis = (up * 1.1 + out_ * 0.5).normalized();
  const Cross cross = across(axis);
  const int rows = int(s_.number("rows", 2)), count = int(s_.number("cards", 7));
  const V3 base = node_ + axis * lift_;
  for (int row = 0; row < rows; row++)
    for (int i = 0; i < count; i++) {
      const V3 ring = around(cross, (i + row * 0.5) * 2 * PI / count);
      const double open = s_.number("open", 0.9) * (1 - 0.42 * row / rows);
      const V3 dir = (axis + ring * open).normalized(), side = axis.cross(ring).normalized();
      const V3 normal = (ring * 0.5 + up * 0.8).normalized();
      leaves_.bloom(base + ring * (size_ * 0.06), dir, side, size_ * (0.62 - 0.05 * row), half_, tile_,
                    tone_ * (1 - 0.08 * row), normal, 0.13, -0.2);
    }
  const double dome = size_ * s_.number("dome");
  if (dome) {
    // A raised cone of silky florets fills the bowl of a large protea.
    for (int i = 0; i < 6; i++) {
      const V3 ring = around(cross, i * PI / 3), normal = (ring + axis * 1.35).normalized();
      const V3 dir = (axis + normal * -axis.dot(normal)).normalized(), side = normal.cross(dir);
      leaves_.bloom(base + ring * (dome * 0.6) + axis * (dome * 0.52), dir, side, dome * 0.8, 0.52, 3, tone_,
                    (normal + up * 0.4).normalized(), -0.24, 0.5);
    }
  } else if (s_.has("second.form")) {
    const double width = size_ * s_.number("second.scale", 0.6);
    crossed(base, axis, width, 0.5 * s_.number("second.stretch", 1), 3, tone_, 2);
    facing(axis, base + axis * (width * 0.62), width * 0.92, tone_, 3, -0.3);
  }
}

void Arrangement::fruit() {
  for (int i = 0; i < count_; i++) {
    V3 dir = up * -s_.number("hang", 0.7) + out_ * 0.5;
    if (count_ > 1) dir += radial(i * turn + random()) * 0.75;
    const double tint = tone_ * (0.92 + 0.14 * random()), spin = random() * 3;
    crossed(node_, dir.normalized(), size_, half_, tile_, tint, int(s_.number("planes", 2)), spin);
  }
}

}  // namespace

ShrubOrgans shrubOrgans(const Recipe& p) {
  const Row& style = tables::shrub_styles(p.species);
  if (!style || p.shape != "bloom" || p.organ != "native") return {};
  ShrubOrgans organs;
  if (Row fruit = style.part("fruit"); fruit.number("show") || (fruit && tables::shrubs(p.species).number("berries")))
    organs.fruit = std::move(fruit);
  if (style.has("form") && (!organs.fruit || organs.fruit.number("both"))) organs.flower = style;
  return organs;
}

double bloomCardWidth(const Row& style) {
  const std::string_view form = style.text("form");
  return style.number("w", form == "spike"     ? 0.17
                           : form == "tube"    ? 0.24
                           : form == "bracts"  ? 0.4
                           : form == "brush"   ? 1
                           : form == "panicle" ? 0.36
                                               : 0.5);
}

ShrubBlooms::ShrubBlooms(Grower& grow) : grow_(grow), p_(grow.p), organs_(shrubOrgans(grow.p)) {
  const Row& usual = *grow.kind.bush;
  const double own = p_.species == "Bigleaf Hydrangea" ? 1.85 : p_.species == "King Protea" ? 1.42 : 1;
  unit_ = p_.height / usual.number("height") * (p_.leaf_size / usual.number("leafSize")) / own;
  clear_ = p_.height * p_.leaf_size * 0.156 * 0.42;
}

void ShrubBlooms::grow(const Limb& shoot, int number) {
  if (!p_.density) return;
  if (organs_.fruit) grow(organs_.fruit, 2, shoot, number);
  if (organs_.flower) grow(organs_.flower, organs_.areBoth() ? 3 : 2, shoot, number);
}

void ShrubBlooms::grow(const Row& s, int tile, const Limb& shoot, int number) {
  const Row& usual = *grow_.kind.bush;
  Random& random = grow_.leaves.random;
  const int along = int(s.number("along")), from = along ? 0 : 2;
  if (number < from) return;
  const V3 tip = shoot.points.back();
  const double h = p_.height, wide = p_.spread * 1.15;
  const double exposed = std::hypot(tip.x / wide, tip.y, tip.z / wide) / h;
  const double show = s.number("even") ? 1 : clamp((exposed - 0.4) * 3);
  const int sites = max(1, along);
  // Counts describe the whole plant of its usual size, before inner shoots are thinned out.
  const double shoots = usual.number("branches") * usual.number("forks", 6);
  const double chance = s.number("count", 60) / (shoots * (5 - from) * sites * 0.42) * show * (p_.density / 1.15) *
                        (p_.variant == "sparse" ? 0.46 : 1) * (organs_.areBoth() ? 0.6 : 1);
  for (int k = 0; k < sites; k++) {
    if (random() >= chance) continue;
    const V3 node = shoot.at(along ? 0.12 + 0.86 * (k + 0.7 * random()) / sites : s.number("seat", 1));
    // Fruit on a drooping shoot would otherwise lie on the ground.
    if (s.number("clear") && node.y < s.number("clear") * h) continue;
    if (const double apart = s.number("apart") * s.number("cm") * centimetre * unit_) {
      // Large heads on one cane keep their distance instead of stacking up.
      if (std::ranges::any_of(placed_, [&](const V3& other) { return other.distanceTo(node) < apart; })) continue;
      placed_.push_back(node);
    }
    V3 out{tip.x, 0.55 * max(0.0, tip.y - 0.35 * h), tip.z};
    if (out.lengthSq() < 1e-8) out = {0.3, 0, 1};
    out = out.normalized();
    if (s.number("around")) {
      // Flowers without a stalk face away from their own twig, on every side of it.
      const Cross cross = across((tip - shoot[0]).normalized());
      out = around(cross, k * turn + 6 * random());
    } else if (along) {
      out = (out + radial(k * turn + 6 * random()) * 0.6).normalized();
    }
    Arrangement(grow_.leaves, s, node, out, unit_, clear_, tile, organs_.areBoth()).place();
  }
}

}  // namespace treegen
