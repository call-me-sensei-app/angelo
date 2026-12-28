// Heads of many small flowers, flowers that nod, and the leaves that go with them. Ported from
// plants/field-flowers.js.
#include "plants/flower_parts.hpp"

namespace treegen {

using std::abs, std::cos, std::sin, std::sqrt;

bool hasBasalLeaves(std::string_view form) {
  return isOneOf(form, {"candelabra", "snowdrop", "corona", "goblet", "orchid", "lilyStar", "lilyGlobe", "chalice"});
}

namespace {

const BladeStyle petals{.panel = 1, .flare = 0.44, .ripple = 0.055, .rows = 7, .cols = 4};

// --- Leaves -----------------------------------------------------------------

// A runner hugs the ground before each pair of Twinflower bells rises from it.
void drawRunner(Flower& f, const Stem& stem, double bearing) {
  V3 root = stem(0), origin = root * 0.14;
  origin.y = root.y = 0.008;
  f.draw.tube(origin, root, 0.009, 0.006, f.leaf);
  const V3 across = V3{root.z, 0, -root.x}.normalized();
  for (int j = 0; j < 6; j++)
    for (const double side : {-1.0, 1.0})
      f.draw.blade(origin.lerp(root, j / 6.0), up, across * side, 0.086 + f.random() * 0.025, 0.046, 0.034, 0.019,
                   f.leaf, {.teeth = 4, .shape = 0.44});
  for (int j = 0; j < 3; j++)
    for (const double side : {-1.0, 1.0})
      f.draw.blade(stem(0.065 + 0.077 * j), up, ray(bearing + j * PI * 0.5) * side, 0.135 - j * 0.019, 0.056, 0.026,
                   0.029, f.leaf, {.teeth = 5, .shape = 0.49});
}

// Six nearly level leaves just below the bracts of the bunchberry.
void drawBunchberryLeaves(Flower& f, const Stem& stem, double bearing) {
  for (int j = 0; j < 6; j++) {
    const double reach = f.s.blade_length * (0.91 + 0.18 * f.random());
    const Colour colour = f.leaf * (0.78 + 0.3 * f.random());
    f.draw.blade(stem(0.83), up, ray(bearing + j * PI / 3), reach, f.s.blade_width, reach * 0.031, reach * 0.18, colour,
                 {.fold = 0.14, .flare = 0.44});
  }
}

// Only two broad leaves beside a much taller raceme.
void drawMayflowerLeaves(Flower& f, const Stem& stem, double bearing) {
  for (int j = 0; j < 2; j++) {
    const double reach = f.s.blade_length * (0.91 + 0.18 * f.random());
    const Colour colour = f.leaf * (0.78 + 0.3 * f.random());
    f.draw.blade(stem(0.37 + j * 0.37), up, ray(bearing + PI * j), reach, f.s.blade_width, reach * 0.35, reach * 0.18,
                 colour, {.fold = 0.14, .flare = -0.39});
  }
}

// Where the leaves of all other forms start.
enum class Arrangement { alternate, basal, pairs, whorl };

Arrangement arrangementOf(std::string_view form) {
  if (form == "whorl") return Arrangement::whorl;
  if (hasBasalLeaves(form)) return Arrangement::basal;
  return isOneOf(form, {"whorlTube", "lip", "felicia"}) ? Arrangement::pairs : Arrangement::alternate;
}

}  // namespace

void drawFieldLeaves(Flower& f, const Stem& stem, int index) {
  const std::string_view form = f.form;
  const double bearing = index * turn;
  if (form == "twin") return drawRunner(f, stem, bearing);
  if (form == "bunchberry") return drawBunchberryLeaves(f, stem, bearing);
  if (form == "mayflower") return drawMayflowerLeaves(f, stem, bearing);

  const Arrangement kind = arrangementOf(form);
  const bool is_basal = kind == Arrangement::basal, is_whorl = kind == Arrangement::whorl;
  const bool is_strap = is_basal && f.s.blade_width < 0.056;
  const bool is_divided = isOneOf(form, {"star", "meadowRue", "flannel", "hat"});
  const int count = is_whorl ? 3 : form == "snowdrop" ? 2 : is_basal ? 5 : kind == Arrangement::pairs ? 10 : 7;
  BladeStyle style;
  style.fold = is_strap ? 0.53 : 0.21;
  style.shape = is_strap ? 0.36 : 0.75;
  style.ripple = 0.048;
  for (int i = 0; i < count; i++) {
    double a = bearing + i * turn, at = 0.06 + i * 0.109;
    if (is_whorl) a = bearing + 2 * PI * i / 3, at = 0.69;
    else if (kind == Arrangement::pairs) a = bearing + (PI * i + PI / 2 * (i / 2)), at = 0.12 + 0.15 * (i / 2);
    else if (is_basal) at = 0.026;
    const V3 out = ray(a), point = stem(at);
    const double length = f.s.blade_length * (0.84 + 0.3 * f.random()) * (is_basal || is_whorl ? 1 : 1 - 0.045 * i);
    const Colour colour = f.leaf * (0.72 + 0.51 * f.random());
    if (is_divided) {
      for (int k = -2; k <= 2; k++)
        f.draw.blade(point, up, out.turned(up, k * 0.47), length * (1 - 0.134 * abs(k)), f.s.blade_width * 0.68,
                     length * 0.22, length * 0.16, colour, {.flare = 0.83, .rows = 5, .cols = 3});
      continue;
    }
    const double spread = is_strap ? 0.23 + 0.45 * f.random() : 1;
    style.phase = a;
    f.draw.blade(point, up, out, length * spread, f.s.blade_width,
                 length * (is_strap   ? 0.92 - 0.4 * spread
                           : is_whorl ? 0.09
                                      : 0.31),
                 length * (is_strap ? 0.19 : 0.23), colour, style);
  }
}

namespace {

// --- Heads ------------------------------------------------------------------

// African lilies have a loose umbel whose stalks can be seen, and bergamot has a whorl of long narrow tubes around its
// disc.
void drawGlobe(Flower& f, const V3& base, const V3&, double r, const Colour& colour) {
  const bool is_tuft = f.form == "whorlTube";
  const Colour& stalk = is_tuft ? f.core : f.leaf;
  const double radius = r * (is_tuft ? 0.62 : 1.04) * (is_tuft ? 0.69 : 0.83);
  const int lobes = is_tuft ? 2 : 6;
  f.draw.bead(base, up, r * 0.29, r * 0.25, stalk);
  for (int i = 0; i < f.s.count; i++) {
    const double t = (i + 0.5) / f.s.count, a = i * turn;
    const double y = 1 - (is_tuft ? 0.76 : 1.34) * t, level = sqrt(1 - y * y);
    const V3 direction{level * cos(a), y, level * sin(a)}, joint = base + direction * radius;
    f.draw.tube(base, joint, r * 0.026, r * 0.013, stalk, 4);
    const V3 axis = (direction + up * (is_tuft ? 0.62 : -0.24)).normalized();
    const V3 mouth = joint + axis * (r * (is_tuft ? 0.74 : 0.43));
    f.draw.tube(joint, mouth, 0.048 * r, r * (is_tuft ? 0.064 : 0.113), colour, 6);
    const Frame around(axis);
    for (int j = 0; j < lobes; j++)
      f.draw.blade(mouth, axis, around(j * 2 * PI / lobes + a),
                   r * (is_tuft ? 0.099 : 0.213), r * (is_tuft ? 0.047 : 0.071), r * (is_tuft ? 0.23 : 0.24),
                   -r * 0.049, colour, {.panel = 1, .rows = 4, .cols = 2});
    f.draw.bead(mouth, axis, r * 0.056, r * 0.066, f.core, 5, 3);
    f.draw.tube(mouth, mouth + axis * (0.36 * r), r * 0.013, r * 0.006, f.core, 3);
  }
}

// A single flower that hangs or looks to the side. Its neck is drawn on its own, so that the flower does not turn
// to the sky when the stem leans.
struct Pendant {
  V3 point, axis;
  Frame around;
};

Pendant drawNeck(Flower& f, const V3& base, const V3& out, double r, bool is_level) {
  const V3 point = base + out * (r * 0.59) + up * (is_level ? 0 : -0.45 * r);
  const V3 elbow = base + out * (0.28 * r) + up * (0.14 * r);
  f.draw.tube(base, elbow, 0.037 * r, 0.031 * r, f.leaf);
  f.draw.tube(elbow, point, 0.031 * r, 0.029 * r, f.leaf);
  const V3 axis = (out * (is_level ? 1 : 0.29) + up * (is_level ? -0.14 : -1)).normalized();
  f.draw.bead(point, axis, 0.14 * r, 0.19 * r, f.leaf);
  return {point, axis, Frame(axis)};
}

void drawStamens(Flower& f, const Pendant& h, double r, double length) {
  for (int i = 0; i < 11; i++) {
    const V3 end = h.point + h.axis * (r * length) + h.around(turn * i) * (0.139 * r);
    f.draw.tube(h.point, end, 0.016 * r, 0.009 * r, f.core, 4);
    f.draw.bead(end, h.axis, 0.025 * r, 0.057 * r, f.core, 5, 3);
  }
}

// A daffodil. Fluted lobes that overlap leave its trumpet hollow.
void drawCorona(Flower& f, const V3& base, const V3& out, double r, const Colour& colour) {
  const Pendant h = drawNeck(f, base, out, r, true);
  BladeStyle trumpet = petals;
  trumpet.shape = 0.12;
  trumpet.ripple = 0.115;
  trumpet.fold = 0.07;
  for (int i = 0; i < 6; i++) {
    f.draw.blade(h.point, h.axis, h.around(2 * PI * i / 6), r, 0.37 * r, 0.075 * r, -0.11 * r, colour, petals);
    for (int j = 0; j < 2; j++) {
      const V3 direction = h.around(PI * (i * 2 + j) / 6);
      f.draw.blade(h.point + direction * (r * 0.21), h.axis, direction, 0.23 * r, 0.179 * r, 0.91 * r, 0.18 * r, f.core,
                   trumpet);
    }
  }
  drawStamens(f, h, r, 0.69);
}

void drawSnowdrop(Flower& f, const V3& base, const V3& out, double r, const Colour& colour) {
  const Pendant h = drawNeck(f, base, out, r, false);
  for (int i = 0; i < 3; i++) {
    f.draw.blade(h.point, h.axis, h.around(2 * PI * i / 3), 0.43 * r, 0.246 * r, 1.11 * r, -0.31 * r, colour, petals);
    const V3 inner = h.around(PI * (i * 2 + 1) / 3);
    f.draw.blade(h.point, h.axis, inner, 0.21 * r, 0.133 * r, 0.73 * r, -0.11 * r, colour, petals);
    f.draw.bead(h.point + inner * (0.202 * r) + h.axis * (0.669 * r), h.axis, 0.062 * r, 0.081 * r, f.core, 6, 3);
  }
}

// Flowers one above the other, with the last still closed.
void drawRaceme(Flower& f, const V3& base, const V3& out, double r, const Colour& colour) {
  const bool is_orchid = f.form == "orchid", is_lip = f.form == "lip", is_mayflower = f.form == "mayflower";
  const int count = is_orchid ? 5 : is_lip || is_mayflower ? f.s.count : 7;
  V3 last = base;
  for (int i = 0; i < count; i++) {
    const double t = double(i + 1) / count;
    const V3 point = base + up * (0.324 * t) + out * (is_orchid ? 0.138 * t * t : 0.034 * t);
    f.draw.tube(last, point, 0.0036, 0.0017, f.leaf, 5);
    last = point;
    const V3 direction = out.turned(up, is_orchid ? (i % 2 ? 0.81 : -0.81) : i * turn);
    const V3 axis = (direction + up * (is_orchid ? -0.22 : 0.43)).normalized();
    const double l = r * (1.16 - 0.35 * t);
    const V3 root = point + axis * (l * (is_lip ? 0.84 : 1.14));
    f.draw.tube(point, root, l * 0.046, l * (is_lip ? 0.123 : 0.036), is_lip ? colour : f.leaf, 5);
    if (i == count - 1) {
      f.draw.bead(root, axis, l * 0.18, l * 0.31, colour);
      continue;
    }
    const V3 side = direction.cross(up), top = side.cross(axis);
    const int tepals = is_mayflower ? 4 : is_lip || is_orchid ? 5 : 6;
    for (int k = 0; k < tepals; k++) {
      constexpr double lips[] = {-0.94, 0, 0.94, 2.68, -2.68};
      const double a = is_lip ? lips[k] : k * PI * 2 / tepals + (is_orchid ? PI : 0);
      f.draw.blade(root, axis, top * -cos(a) + side * sin(a), l * (is_lip ? 0.69 : 0.87),
                   l * (is_orchid ? 0.267
                        : is_lip  ? 0.142
                        : k % 2   ? 0.19
                                  : 0.117),
                   l * (is_lip ? 0.36 : 0.19), -0.123 * l, colour, petals);
    }
    if (is_orchid) {
      BladeStyle lip = petals;
      lip.ripple = 0.19;
      lip.fold = 0.68;
      f.draw.blade(root, axis, -top, 0.55 * l, 0.248 * l, 0.66 * l, -0.19 * l, f.core, lip);
      continue;
    }
    for (int k = 0; k < 3; k++) {
      const V3 end = root + axis * (0.52 * l) + side * (0.09 * l * (k - 1)) + up * (is_lip ? 0.28 * l : 0);
      f.draw.tube(root, end, 0.023 * l, 0.014 * l, f.core, 4);
      f.draw.bead(end, axis, 0.049 * l, 0.13 * l, f.core, 5, 3);
    }
  }
}

// Twinflower: two stalks curve out of one node, each with a bell of five lobes that overlap.
void drawTwins(Flower& f, const V3& base, const V3& out, double r, const Colour& colour) {
  BladeStyle bell = petals;
  bell.shape = 0.34;
  bell.flare = 0.71;
  for (int i = 0; i < 2; i++) {
    const V3 direction = out.turned(up, i * 2 * PI / 2);
    const V3 arch = base + direction * (1.09 * r) + up * (1.04 * r),
             joint = base + direction * (1.52 * r) + up * (0.64 * r);
    f.draw.tube(base, arch, r * 0.057, r * 0.039, f.leaf, 5);
    f.draw.tube(arch, joint, r * 0.039, r * 0.031, f.leaf, 5);
    const V3 axis = (direction * 0.36 - up).normalized();
    const Frame around(axis);
    f.draw.bead(joint, axis, 0.233 * r, 0.28 * r, f.leaf);
    for (int j = 0; j < 5; j++) {
      const V3 side = around(2 * PI * j / 5);
      f.draw.blade(joint, axis, side, r * 0.67, r * 0.315, r * 1.28, -r * 0.095, colour, bell);
      f.draw.blade(joint, axis, side, r * 0.52, r * 0.102, r * 0.46, 0.071 * r, f.leaf, petals);
      const V3 start = joint + axis * (0.86 * r);
      f.draw.tube(start, start + side * (0.29 * r) + axis * (0.367 * r), 0.03 * r, 0.016 * r, f.core, 4);
    }
  }
}

// The branches of a Japanese primrose start together at each node. The last whorl has fewer flowers than the first,
// and they stand more upright.
void drawCandelabra(Flower& f, const V3& base, const V3& out, double r, const Colour& colour) {
  BladeStyle style = petals;
  style.notch = 0.12;
  V3 last = base;
  for (int tier = 0; tier < 3; tier++) {
    const V3 node = base + up * (tier * 0.156);
    if (tier) f.draw.tube(last, node, 0.0059, 0.0041, f.leaf);
    last = node;
    const int count = 8 - tier;
    for (int i = 0; i < count; i++) {
      const V3 axis = (out.turned(up, turn * tier + 2 * PI * i / count) + up * (0.32 + 0.48 * tier)).normalized();
      const V3 bud = node + axis * (0.097 - 0.017 * tier), middle = bud + axis * (r * 0.64);
      f.draw.tube(node, bud, 0.0029, 0.0022, f.leaf, 4);
      f.draw.tube(bud, middle, r * 0.081, r * 0.22, colour);
      const Frame around(axis);
      for (int k = 0; k < f.s.count; k++)
        f.draw.blade(middle, axis, around(2 * PI * k / f.s.count), r, r * 0.53, r * 0.19, -r * 0.064, colour, style);
      f.draw.bead(middle, axis, r * 0.21, r * 0.154, f.core, 6, 3);
    }
  }
}

// An airy panicle: every branch divides into short stalks.
void drawMeadowRue(Flower& f, const V3& base, const V3& out, double r, const Colour& colour) {
  BladeStyle style = petals;
  style.rows = 4;
  style.cols = 3;
  const V3 top = base + up * 0.328;
  f.draw.tube(base, top, 0.0038, 0.0016, f.leaf);
  for (int i = 0; i < 8; i++) {
    const V3 node = base.lerp(top, i / 8.0), direction = out.turned(up, i * turn);
    const V3 arm = node + direction * (0.135 - i * 0.013) + up * 0.079;
    f.draw.tube(node, arm, 0.0017, 0.0011, f.leaf, 4);
    for (int j = 0; j < 3; j++) {
      const V3 side = direction.turned(up, j * turn);
      const V3 middle = arm + side * 0.046 + up * (0.012 + 0.023 * j);
      const V3 axis = (side + up * (0.18 + 0.29 * j)).normalized();
      f.draw.tube(arm, middle, 0.0011, 0.00069, f.leaf, 4);
      const Frame around(axis);
      for (int k = 0; k < f.s.count; k++) {
        const V3 d = around(2 * PI * k / f.s.count);
        f.draw.blade(middle, axis, d, r, r * 0.45, r * 0.31, -r * 0.16, colour, style);
        const V3 end = middle + axis * (r * 0.63) + d * (r * 0.28);
        f.draw.tube(middle, end, r * 0.042, r * 0.032, f.core, 3);
        f.draw.bead(end, axis, r * 0.084, r * 0.113, f.core, 4, 2);
      }
    }
  }
}

// Five lobes that overlap on a flared tube. Those of the red petunia are pointed, and its anthers reach beyond the rim.
void drawPetunia(Flower& f, const V3& base, const V3& out, double r, const Colour& colour) {
  const bool is_red = f.p.species == "Red Petunia";
  const V3 axis = (out * 0.863 + up).normalized();
  const Frame around(axis);
  const V3 throat = base + axis * (r * (f.p.species == "White Petunia" ? 1.35 : 0.78));
  f.draw.tube(base, throat, r * 0.079, r * 0.233, colour, 10);
  f.draw.bead(throat, axis, r * 0.237, r * 0.059, f.core);
  BladeStyle style = petals;
  style.shape = is_red ? 0.91 : 0.55;
  style.flare = is_red ? -0.19 : 0.39;
  for (int i = 0; i < 5; i++) {
    const V3 direction = around(i * 2 * PI / 5);
    f.draw.blade(throat, axis, direction, r, r * (is_red ? 0.364 : 0.531), r * 0.386, -r * 0.122, colour, style);
    if (!is_red) continue;
    const V3 tip = throat + axis * (r * 0.611) + direction * (r * 0.108);
    f.draw.tube(throat, tip, 0.002, 0.001, f.core, 4);
    f.draw.bead(tip, axis, r * 0.039, r * 0.067, f.core);
  }
}

void drawVerbena(Flower& f, const V3& base, const V3&, double r, const Colour& colour) {
  const Frame around(up);
  const BladeStyle style{.panel = 1, .rows = 3, .cols = 2};
  for (int i = 0; i < 4; i++) {
    const V3 tip = base + around(i * turn) * (i ? 0.088 : 0) + up * (i ? 0.095 : 0.129);
    f.draw.tube(base, tip, 0.003, 0.002, f.leaf, 5);
    for (int j = 0; j < 12; j++) {
      const V3 end = tip + around(j * turn) * (r * 0.91 * sqrt(j / 12.0)) + up * (r * (1 - 0.031 * j));
      f.draw.tube(tip, end, r * 0.103, r * 0.147, colour, 4);
      f.draw.bead(end, up, r * 0.124, r * 0.074, f.core, 5, 3);
      for (int k = 0; k < 5; k++)
        f.draw.blade(end, up, around(k * 2 * PI / 5), r * 0.241, r * 0.103, r * 0.039, 0, colour, style);
    }
  }
}

}  // namespace

HeadDrawer fieldHead(std::string_view form) {
  static constexpr std::pair<std::string_view, HeadDrawer> heads[] = {
      {"petunia", drawPetunia},     {"verbena", drawVerbena},
      {"meadowRue", drawMeadowRue}, {"candelabra", drawCandelabra},
      {"mayflower", drawRaceme},    {"twin", drawTwins},
      {"lip", drawRaceme},          {"orchid", drawRaceme},
      {"lilyStar", drawRaceme},     {"lilyGlobe", drawGlobe},
      {"whorlTube", drawGlobe},     {"snowdrop", drawSnowdrop},
      {"corona", drawCorona},
  };
  for (const auto& [name, draw] : heads)
    if (name == form) return draw;
  return nullptr;
}

}  // namespace treegen
