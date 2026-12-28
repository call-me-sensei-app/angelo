#include "flower_heads.hpp"

#include <algorithm>
#include <span>
#include <string>

namespace treegen {

namespace {

using std::abs, std::cos, std::max, std::min, std::sin, std::sqrt;

const double golden = PI * (3 - sqrt(5));
const V3 ahead{0, 0, 1};

// Half the width of a petal on its way to the tip, or the radius of a solid along its axis.
struct Station {
  double at, wide;
};
using Outline = std::span<const Station>;

// Each with few rows and with many.
Outline petalOutline(std::string_view style, bool is_fine) {
  static constexpr Station round[] = {{0.5, 0.94}, {0.87, 0.82}, {1, 0.36}};
  static constexpr Station round_fine[] = {{0.2, 0.44}, {0.45, 0.88}, {0.7, 1}, {0.9, 0.78}, {1, 0.36}};
  static constexpr Station notch[] = {{0.56, 0.92}, {0.92, 0.9}, {1, 0.62}};
  static constexpr Station notch_fine[] = {{0.2, 0.42}, {0.45, 0.84}, {0.72, 1}, {0.93, 0.86}, {1, 0.58}};
  static constexpr Station claw[] = {{0.3, 0.16}, {0.68, 1}, {1, 0.5}};
  static constexpr Station claw_fine[] = {{0.18, 0.13}, {0.36, 0.2}, {0.58, 0.88}, {0.8, 1}, {1, 0.46}};
  static constexpr Station strap[] = {{0.55, 1}, {1, 0.42}};
  static constexpr Station strap_fine[] = {{0.24, 0.72}, {0.6, 1}, {0.88, 0.8}, {1, 0.36}};
  static constexpr Station point[] = {{0.48, 1}, {1, 0.05}};
  static constexpr Station point_fine[] = {{0.22, 0.72}, {0.45, 1}, {0.76, 0.62}, {1, 0.05}};
  static constexpr Station lobe[] = {{0.12, 0.9}, {0.6, 1}, {1, 0.36}};
  static constexpr Station lobe_fine[] = {{0.06, 0.86}, {0.35, 1}, {0.7, 0.92}, {0.9, 0.66}, {1, 0.28}};
  static constexpr Station veil[] = {{0.3, 0.86}, {0.66, 0.9}, {1, 0.12}};
  static constexpr Station veil_fine[] = {{0.14, 0.6}, {0.34, 0.96}, {0.6, 1}, {0.82, 0.6}, {1, 0.06}};
  const auto pick = [&](Outline few, Outline many) { return is_fine ? many : few; };
  if (style == "notch") return pick(notch, notch_fine);
  if (style == "claw") return pick(claw, claw_fine);
  if (style == "strap") return pick(strap, strap_fine);
  if (style == "point") return pick(point, point_fine);
  if (style == "lobe") return pick(lobe, lobe_fine);
  if (style == "veil") return pick(veil, veil_fine);
  return pick(round, round_fine);
}

constexpr Station ball[] = {{-1, 0}, {-0.6, 0.8}, {0.35, 0.94}, {1, 0}};
constexpr Station sphere[] = {{-1, 0}, {-0.78, 0.62}, {-0.25, 0.97}, {0.35, 0.94}, {0.82, 0.57}, {1, 0}};
constexpr Station drop[] = {{-1, 0}, {-0.75, 0.3}, {0.1, 0.72}, {0.6, 1}, {1, 0}};
constexpr Station bead[] = {{-1, 0}, {0.05, 1}, {1, 0}};
constexpr Station star[] = {{-1, 0}, {-0.35, 0.94}, {0.45, 0.9}, {1, 0}};

Outline solidOutline(std::string_view name) {
  static constexpr Station cylinder[] = {{-1, 0}, {-0.93, 0.78}, {-0.2, 1}, {0.7, 0.93}, {1, 0}};
  static constexpr Station nut[] = {{-1, 0}, {-0.72, 0.72}, {0, 1}, {0.6, 0.72}, {1, 0}};
  static constexpr Station acorn[] = {{-1, 0}, {-0.86, 0.94}, {-0.35, 1}, {0.4, 0.74}, {1, 0}};
  if (name == "cylinder") return cylinder;
  if (name == "nut") return nut;
  if (name == "acorn") return acorn;
  if (name == "star") return star;
  return ball;
}

// Two directions across an axis.
class Across {
 public:
  explicit Across(const V3& axis)
      : a_(axis.cross(abs(axis.z) < 0.9 ? V3{0, 0, 1} : V3{1, 0, 0}).normalized()), b_(axis.cross(a_)) {}
  V3 operator()(double angle) const { return a_ * cos(angle) + b_ * sin(angle); }

 private:
  V3 a_, b_;
};

struct Petal {
  std::string_view style = "round";
  double glow = 1, wide = 0.42, cup = 0.3, curl = 0, fold = 0.18, claw_at = 0.35;
  std::optional<Colour> claw{}, colour{};
};

struct Lathe {
  double radius = 1, half = 1, ribs = 0, rib = 0;
  int panel = 3;  // of the picture: 1 has the veins of petals, 3 pollen and rind, 0 the ribs of leaves
  double spin = 0, blend = 1;
};

// Draws one head. Places are relative to its foot, with z along its stalk.
class Builder {
 public:
  Builder(Sink& sink, const FlowerDesign& design, const LeafCard& card, const Colour& petal, bool is_full)
      : sink_(sink), s_(design), card_(card), is_full_(is_full), is_fine_(is_full && design.many <= 36),
        n_(pick(design.n)), stalk_(design.stalk.value_or(card.green)), petal_(petal),
        filaments_(design.filament.value_or(petal)), anther_(design.anther.value_or(Colour("#ffc94a"))) {
    u_ = card.dir.cross(abs(card.dir.x) < 0.9 ? V3{1, 0, 0} : V3{0, 1, 0}).normalized();
    w_ = card.dir.cross(u_);
  }
  void build();

 private:
  double pick(const FlowerDesign::Pair& pair) const { return pair[is_full_]; }

  uint32_t put(const V3& at, int panel, double s, double t, const Colour& colour, double light = 1);
  void lathe(const V3& at, const V3& axis, Outline rows, int sides, const Colour& low, const Colour& high,
             const Lathe& o);
  void stem(const V3& from, const V3& to, double radius);
  void filament(const V3& from, const V3& to, double radius, const Colour& foot, const Colour& tip, int i);
  void pedicel(const V3& from, const V3& to, int i);
  void lamina(const V3& at, const V3& axis, const V3& ray, double reach, const Petal& o);
  void rosette(const V3& at, const V3& axis, double r, int petals, double spin, double cup);

  void flower(const V3& at, const V3& axis, double r, double spin, int i = 0);
  void open(V3 at, const V3& axis, double r, double spin);
  void bell(const V3& at, const V3& axis, double r, double spin);
  void sabre(const V3& at, const V3& axis, double r, double spin);
  void pea(const V3& at, const V3& axis, double r, double spin);
  void lipped(const V3& at, const V3& axis, double r, double spin);
  void floret(const V3& at, const V3& axis, double r, double spin);
  void puff(const V3& at, const V3& axis, double r, double spin);
  void fruit(const V3& at, const V3& axis, double r, double spin);
  void veil(const V3& at, const V3& axis, double r, double spin);

  void umbel();
  void mop();
  void spike();

  Petal petal() const {
    return {.style = s_.style.empty() ? "round" : s_.style, .wide = s_.wide.value_or(0.42), .cup = s_.cup,
            .curl = s_.curl, .fold = s_.fold, .claw_at = s_.claw_at, .claw = s_.eye};
  }

  Sink& sink_;
  const FlowerDesign& s_;
  const LeafCard& card_;
  const bool is_full_, is_fine_;  // heads of many small flowers keep simple petals even from close by
  const double n_;
  V3 u_, w_;
  const Colour stalk_;
  Colour petal_;
  const Colour filaments_, anther_;
};

// --- Parts ------------------------------------------------------------------------

uint32_t Builder::put(const V3& at, int panel, double s, double t, const Colour& colour, double light) {
  const double length = card_.length;
  sink_.vertex(card_.base + u_ * (at.x * length) + w_ * (at.y * length) + card_.dir * (at.z * length), card_.dir,
               0.5 + 0.25 * (panel % 2 + 0.055 + 0.89 * s), 0.5 + 0.25 * ((panel >> 1) + 0.055 + 0.89 * t),
               colour * card_.tint * light);
  return sink_.count - 1;
}

void Builder::lathe(const V3& at, const V3& axis, Outline rows, int sides, const Colour& low, const Colour& high,
                    const Lathe& o) {
  const Across ray(axis);
  uint32_t last = 0;
  bool was_point = false;
  for (size_t j = 0; j < rows.size(); j++) {
    const auto [z, r] = rows[j];
    const double t = double(j) / double(rows.size() - 1);
    const uint32_t first = sink_.count;
    const bool is_point = r == 0;
    const Colour colour = low.lerp(high, min(1.0, t / o.blend));
    for (int i = 0; i <= (is_point ? 0 : sides); i++) {
      const double a = o.spin + 2 * PI * i / sides;
      const double reach = r * o.radius * (1 + o.rib * cos(o.ribs * (a - o.spin)) * (o.ribs != 0 && r > 0.3));
      put(at + axis * (z * o.half) + ray(a) * reach, o.panel, double(i) / sides, t, colour, 0.9 + 0.12 * t);
    }
    for (uint32_t i = 0; j && i < uint32_t(sides); i++) {
      if (was_point) sink_.tri(last, first + i, first + i + 1);
      else if (is_point) sink_.tri(last + i, last + i + 1, first);
      else sink_.quad(last + i, last + i + 1, first + i + 1, first + i);
    }
    last = first;
    was_point = is_point;
  }
}

void Builder::stem(const V3& from, const V3& to, double radius) {
  static constexpr Station rows[] = {{0, 1}, {1, 0.72}};
  const V3 axis = to - from;
  lathe(from, axis.normalized(), rows, is_full_ ? 4 : 3, stalk_, stalk_,
        {.radius = radius, .half = axis.length(), .panel = 0});
}

// A single sliver, broad where the pollen or the base is.
void Builder::filament(const V3& from, const V3& to, double radius, const Colour& foot, const Colour& tip, int i) {
  const V3 side = Across((to - from).normalized())(i * 1.7);
  const uint32_t k = put(from, 3, 0.5, 0, foot, 0.92);
  put(to + side * radius, 3, 0.2, 1, tip);
  put(to + side * -radius, 3, 0.8, 1, tip);
  sink_.tri(k, k + 1, k + 2);
}

void Builder::pedicel(const V3& from, const V3& to, int i) {
  if (is_full_) stem(from, to, 0.007);
  else filament(from, to, 0.008, stalk_, stalk_, i);
}

// A petal. Its midrib rises above the open face by an angle. From close by, folded edges and a pale or dark claw keep
// it apart from its neighbours.
void Builder::lamina(const V3& at, const V3& axis, const V3& ray, double reach, const Petal& o) {
  const Outline rows = petalOutline(o.style, is_fine_);
  const V3 side = axis.cross(ray);
  const uint32_t cols = is_fine_ ? 2 : 1;
  const auto paint = [&](double t) {
    const Colour colour = o.colour.value_or(petal_);
    return o.claw ? colour.lerp(*o.claw, std::pow(max(0.0, 1 - t / o.claw_at), 0.7)) : colour;
  };
  V3 middle = at;
  uint32_t last = put(middle, 1, 0.5, 0, paint(0), 0.86);
  double from = 0;
  for (size_t j = 0; j < rows.size(); j++) {
    const auto [t, width] = rows[j];
    const double angle = o.cup + o.curl * (t + from) * 0.5, half = width * o.wide * reach;
    middle += ray * (cos(angle) * (t - from) * reach);
    middle += axis * (sin(angle) * (t - from) * reach);
    const uint32_t first = sink_.count;
    for (uint32_t i = 0; i <= cols; i++) {
      const double x = 2.0 * i / cols - 1, lift = abs(x) * o.fold * half;
      V3 edge = middle + side * (x * half) + axis * (lift * cos(angle)) + ray * (-lift * sin(angle));
      if (o.style == "notch" && j == rows.size() - 1 && !x) edge += ray * (-0.13 * reach);
      put(edge, 1, double(i) / cols, t, paint(t), o.glow * (0.92 + 0.1 * t - (x ? 0 : 0.05)));
    }
    for (uint32_t i = 0; i < cols; i++) {
      if (j) sink_.quad(last + i, first + i, first + i + 1, last + i + 1);
      else sink_.tri(last, first + i + 1, first + i);
    }
    last = first;
    from = t;
  }
}

// All petals of a small distant flower, with two triangles each. Two shoulders make them round. In crowded heads they
// have only one point.
void Builder::rosette(const V3& at, const V3& axis, double r, int petals, double spin, double cup) {
  static constexpr double shoulders[] = {0, 0.24, 0.76};
  const Across ray(axis);
  const uint32_t hub = put(at, 1, 0.5, 0, s_.eye.value_or(petal_), 0.88);
  const int step = n_ > 9 ? 2 : 3, total = step * petals;
  const double notch = s_.notch.value_or(s_.style == "claw" ? 0.34 : s_.style == "strap" ? 0.5 : 0.68);
  for (int i = 0; i < total; i++) {
    const int k = i % step;
    const double reach = r * (k ? 1 : notch);
    const double a = spin + 2 * PI * (i / step + (step == 2 ? k / 2.0 : shoulders[k])) / petals;
    put(at + ray(a) * (reach * cos(cup)) + axis * (reach * sin(cup) * (k ? 1 : 0.8)), 1, 0.5, k ? 1 : 0,
        s_.marked && k && i < step ? *s_.marked : petal_, k ? 1 : 0.92);
  }
  for (int i = 0; i < total; i++) sink_.tri(hub, hub + 1 + uint32_t((i + 1) % total), hub + 1 + uint32_t(i));
}

// --- Flowers ----------------------------------------------------------------------

void Builder::flower(const V3& at, const V3& axis, double r, double spin, int i) {
  if (!s_.shades.empty()) petal_ = s_.shades[size_t(i) % s_.shades.size()];
  if (s_.kind == "open") open(at, axis, r, spin);
  else if (s_.kind == "bell") bell(at, axis, r, spin);
  else if (s_.kind == "sabre") sabre(at, axis, r, spin);
  else if (s_.kind == "pea") pea(at, axis, r, spin);
  else if (s_.kind == "lipped") lipped(at, axis, r, spin);
  else if (s_.kind == "floret") floret(at, axis, r, spin);
  else if (s_.kind == "puff") puff(at, axis, r, spin);
  else if (s_.kind == "fruit") fruit(at, axis, r, spin);
  else veil(at, axis, r, spin);
}

// Separate petals around a boss of stamens, some at the end of a long tube.
void Builder::open(V3 at, const V3& axis, double r, double spin) {
  static constexpr Station funnel[] = {{0, 0.4}, {1, 1}};
  const bool is_reduced = !is_full_ && s_.head != "one", is_crowded = is_reduced && n_ > 9;
  if (s_.tube) {
    if (!is_crowded)
      lathe(at, axis, funnel, is_full_ ? 7 : 3, s_.tube_colour.value_or(petal_), petal_,
            {.radius = r * s_.bore, .half = r * s_.tube, .panel = 1});
    at += axis * (r * s_.tube);
  }
  const Across ray(axis);
  const int n = int(s_.petals);
  const bool is_simple = is_reduced && (is_crowded || s_.style == "round" || s_.style == "notch" || s_.style == "claw");
  for (int k = 0; k < int(s_.whorls); k++) {
    if (is_simple) {
      rosette(at, axis, r * (1 - 0.35 * k), min(n, 6), spin + k, s_.cup + 0.5 * k);
      continue;
    }
    for (int i = 0; i < n; i++) {
      Petal o = petal();
      if (i == 0) o.colour = s_.marked;
      o.cup = s_.cup + 0.42 * k + 0.07 * sin(i * 5 + spin);
      lamina(at, axis, ray(spin + (i + 0.5 * k) * 2 * PI / n), r * (1 - 0.17 * k) * (1 + 0.05 * sin(i * 7 + spin)), o);
    }
  }
  const double size = s_.boss_size.value_or(0.16);
  if (s_.boss)
    lathe(at + axis * (r * s_.boss_at), axis, ball, is_full_ ? 7 : 4, *s_.boss, *s_.boss,
          {.radius = r * size, .half = r * s_.boss_height.value_or(size)});
  const int stamens = int(pick(s_.stamens));
  for (int i = 0; i < stamens; i++) {
    const double t = sqrt((i + 0.5) / stamens);
    const V3 to = at + axis * (r * s_.stamen * (1 - 0.32 * t * t)) + ray(i * golden) * (r * s_.stamen_spread * t);
    filament(at, to, r * s_.stamen_width * (is_full_ ? 0.6 : 1), filaments_, anther_, i);
  }
}

// Petals that have grown together, with a ruffled or lobed lip.
void Builder::bell(const V3& at, const V3& axis, double r, double spin) {
  // From afar, a wide frilled mouth hides its tube.
  if (!is_full_ && s_.frill) return rosette(at, axis, r * s_.frill, 5, spin, 0.35);
  const double throat = s_.throat, lip = s_.lip;
  const Station fine[] = {{0, 0.24}, {0.3, s_.waist}, {0.72, throat}, {0.93, mix(throat, lip, 0.8)}, {1, lip}};
  const Station coarse[] = {{0, 0.3}, {0.62, throat}, {1, lip}}, plain[] = {{0, 0.3}, {1, lip}};
  const Outline rows = is_full_ ? Outline(fine) : s_.sides ? Outline(plain) : Outline(coarse);
  const int sides = is_full_ ? 15 : int(s_.sides ? pick(*s_.sides) : s_.around);
  lathe(at, axis, rows, sides, s_.eye.value_or(petal_), petal_,
        {.radius = r,
         .half = r * s_.length,
         .ribs = 5,
         .rib = is_full_ ? 0.12 : 0,
         .panel = 1,
         .spin = spin,
         .blend = s_.eye_reach});
  if (is_full_ && s_.has_lobes) {
    const Across ray(axis);
    for (int i = 0; i < 5; i++) {
      const V3 out = ray(spin + i * 2 * PI / 5);
      lamina(at + axis * (r * s_.length * 0.96) + out * (r * lip * 0.84), axis, out, r * s_.lobe,
             {.style = "lobe", .glow = 1.2, .wide = 0.72, .cup = s_.lobe_cup, .curl = -0.5, .fold = 0.3});
    }
  }
  if (s_.boss)
    lathe(at + axis * (r * s_.length * 0.86), axis, ball, 4, *s_.boss, *s_.boss, {.radius = r * 0.24, .half = r * 0.5});
}

// Coral trees: one long petal folded around the stamens.
void Builder::sabre(const V3& at, const V3& axis, double r, double spin) {
  static constexpr Station cup[] = {{0, 0.5}, {1, 1}};
  const Colour calyx = Colour("#6d4a30").lerp(petal_, s_.calyx);
  lathe(at, axis, cup, is_full_ ? 6 : 3, calyx, calyx, {.radius = r * 0.085, .half = r * 0.24, .panel = 0});
  lamina(at + axis * (r * 0.18), Across(axis)(spin), axis, r * 0.86,
         {.style = "strap", .wide = s_.wide.value_or(0.17), .cup = 0.12, .curl = -s_.arch, .fold = 0.95});
}

// An upright banner above a folded keel and two wings.
void Builder::pea(const V3& at, const V3& axis, double r, double spin) {
  const Across ray(axis);
  const V3 upward = ray(spin);
  if (is_full_) lathe(at, axis, drop, 5, stalk_, stalk_, {.radius = r * 0.17, .half = r * 0.22, .panel = 0});
  lamina(at, axis, upward, r * 0.86,
         {.style = "notch",
          .wide = s_.wide.value_or(0.52),
          .cup = 0.75,
          .curl = -0.35,
          .fold = 0.24,
          .claw_at = 0.45,
          .claw = s_.eye});
  lamina(at, upward, axis, r * 0.74, {.style = "point", .wide = 0.3, .cup = -0.2, .curl = 0.45, .fold = 1.05});
  if (!is_full_) return;
  for (const int side : {-1, 1})
    lamina(at, axis, ray(spin + side * 1.9), r * 0.66, {.wide = 0.34, .cup = 0.95, .fold = 0.3});
}

// Two lips on a short tube: a narrow hood over a broad, marked apron.
void Builder::lipped(const V3& at, const V3& axis, double r, double spin) {
  static constexpr Station tube[] = {{0, 0.5}, {1, 1}};
  const Across ray(axis);
  const V3 mouth = at + axis * (r * 0.42);
  lathe(at, axis, tube, is_full_ ? 7 : 3, stalk_, petal_, {.radius = r * 0.13, .half = r * 0.42, .panel = 1});
  lamina(mouth, ray(spin), axis, r * 0.62, {.style = "strap", .wide = 0.24, .cup = 0.35, .curl = -1.1, .fold = 0.6});
  for (const double side : {-0.62, 0.0, 0.62})
    if (is_full_ || !side)
      lamina(mouth, axis, ray(spin + PI + side), r * (side ? 0.55 : 0.68),
             {.style = "lobe",
              .wide = is_full_ ? 0.26 : 0.46,
              .cup = 0.35,
              .curl = -0.9,
              .fold = -0.2,
              .claw_at = 0.6,
              .claw = s_.eye});
}

// A flat flower with five corners, for dense heads of minute ones.
void Builder::floret(const V3& at, const V3& axis, double r, double spin) {
  const int n = int(s_.petals);
  const Across ray(axis);
  if (is_full_) {
    for (int i = 0; i < n; i++) lamina(at, axis, ray(spin + 2 * PI * i / n), r, petal());
    if (s_.boss) lathe(at, axis, ball, 4, *s_.boss, *s_.boss, {.radius = r * 0.24, .half = r * 0.24});
    return;
  }
  const uint32_t hub = put(at, 1, 0.5, 0, s_.eye.value_or(petal_), 0.9);
  if (s_.rays) {
    // Separate petals of one triangle each around a raised disc.
    for (int i = 0; i < n; i++) {
      const double a = spin + 2 * PI * i / n;
      for (const int side : {-1, 1})
        put(at + ray(a + side * s_.rays) * r + axis * (r * (0.2 + 0.1 * sin(i * 4))), 1, 0.5 + 0.4 * side, 0.9, petal_);
      sink_.tri(hub, hub + 1 + 2 * uint32_t(i), hub + 2 + 2 * uint32_t(i));
    }
    if (!s_.boss) return;
    const uint32_t q = sink_.count;
    for (int i = 0; i < 4; i++)
      put(at + ray(spin + PI * i / 2) * (r * s_.boss_size.value_or(0.3)) + axis * (r * 0.17), 3, i / 4.0, 0.5,
          *s_.boss);
    sink_.quad(q, q + 1, q + 2, q + 3);
    return;
  }
  const int m = min(n, 5);
  for (int i = 0; i < m; i++)
    put(at + ray(spin + 2 * PI * i / m) * (r * (1 + 0.12 * cos(i * 9))) + axis * (r * 0.24 * (1 + sin(i * 4))), 1,
        double(i) / m, 0.8, petal_);
  for (int i = 0; i < m; i++) sink_.tri(hub, hub + 1 + uint32_t(i), hub + 1 + uint32_t((i + 1) % m));
}

// Hairs all around a ball.
void Builder::puff(const V3& at, const V3& axis, double r, double spin) {
  const Across ray(axis);
  const int count = int(pick(s_.hairs));
  const double core = s_.core.value_or(0.1);
  for (int i = 0; i < count; i++) {
    const double z = 1 - (2.0 * i + 1) / count * s_.hair_cover;
    const V3 way = ray(spin + i * golden) * sqrt(max(0.0, 1 - z * z)) + axis * z;
    filament(at + way * (r * core * 0.8), at + way * (r * (0.93 + 0.09 * sin(i * 13))),
             r * s_.hair * (is_full_ ? 0.62 : 1), filaments_, s_.anther ? anther_ : petal_, i);
  }
  if (s_.core && (is_full_ || !s_.is_airy)) {
    const Colour colour = s_.boss.value_or(petal_);
    lathe(at, axis, is_full_ ? Outline(sphere) : Outline(ball), is_full_ ? 10 : 5, colour, colour,
          {.radius = r * core, .half = r * core});
  }
}

void Builder::fruit(const V3& at, const V3& axis, double r, double spin) {
  const bool is_bead = !is_full_ && s_.profile == "ball" && n_ > 9;
  lathe(at, axis, is_bead ? Outline(bead) : solidOutline(s_.profile),
        s_.sides   ? int(pick(*s_.sides))
        : is_full_ ? 12
                   : 5,
        petal_ * s_.shade, petal_,
        {.radius = r * s_.girth, .half = r, .ribs = s_.ribs, .rib = s_.ribs ? s_.rib : 0, .spin = spin});
  const double size = s_.boss_size.value_or(0.2);
  if (s_.boss)
    lathe(at + axis * r, axis, ball, is_full_ ? 6 : 3, *s_.boss, *s_.boss, {.radius = r * size, .half = r * size});
}

// Two papery bracts of different size hang at both sides of a dark ball of stamens.
void Builder::veil(const V3& at, const V3& axis, double r, double spin) {
  const Across ray(axis);
  for (const int i : {0, 1})
    lamina(at, axis, ray(spin + i * PI), r * (i ? 0.72 : 1),
           {.style = "veil", .wide = 0.44, .cup = 0.45, .curl = 1.25, .fold = -0.3});
  lathe(at + axis * (r * 0.16), axis, ball, is_full_ ? 9 : 5, *s_.boss, *s_.boss,
        {.radius = r * 0.13, .half = r * 0.14});
}

// --- Heads ------------------------------------------------------------------------

void Builder::build() {
  if (s_.head == "ball" || s_.head == "flat") return umbel();
  if (s_.head == "mop") return mop();
  if (s_.head != "one") return spike();
  const V3 at{0, 0, s_.stem.value_or(0.2)};
  if (at.z) stem({}, at, s_.stem_width.value_or(0.016));
  flower(at, ahead, s_.f, card_.phase);
}

// Stalks from one point carry a globe, an umbel or a level cyme.
void Builder::umbel() {
  const V3 hub{0, 0, s_.stem.value_or(0.3)};
  stem({}, hub, s_.stem_width.value_or(0.014));
  if (s_.sepals) {
    const Across ray(ahead);
    for (int i = 0; i < 5; i++)
      lamina(hub + ahead * -0.02, ahead, ray(i * 1.2566), s_.r * 1.7, {.cup = 0.25, .colour = s_.sepals});
  }
  const int n = int(n_);
  for (int i = 0; i < n; i++) {
    const double t = (i + 0.5) / n, a = i * golden + card_.phase;
    V3 at, axis;
    if (s_.head == "flat") {
      const double q = sqrt(t);
      at = {s_.r * q * cos(a), s_.r * q * sin(a), hub.z + s_.rise * (1 - 0.42 * q * q) + 0.02 * sin(i * 11)};
      axis = V3{0.5 * q * cos(a), 0.5 * q * sin(a), 1}.normalized();
    } else {
      const double z = 1 - 2 * t * s_.cover, q = sqrt(max(0.0, 1 - z * z));
      axis = {q * cos(a), q * sin(a), z};
      at = hub + axis * (s_.r * (1 + 0.1 * sin(i * 17)));
    }
    if (is_full_ || n < 8) pedicel(hub, at, i);
    flower(at, axis, s_.f * (0.94 + 0.1 * cos(i * 5)), i * 1.9, i);
  }
}

// Beaded fingers spread from one stout stalk and bend by their weight.
void Builder::mop() {
  const V3 hub{0, 0, s_.stem.value_or(0.2)}, fall{-u_.y, -w_.y, -card_.dir.y};
  stem({}, hub, s_.stem_width.value_or(0.03));
  const int steps = int(is_full_ ? s_.steps : s_.coarse);
  const uint32_t sides = s_.berries ? 3 : is_full_ ? 6 : 4;
  const auto shade = [&](int i) { return s_.shades.empty() ? petal_ : s_.shades[size_t(i) % s_.shades.size()]; };
  for (int i = 0; i < int(n_); i++) {
    const double a = i * golden + card_.phase, q = sqrt((i + 0.5) / n_),
                 length = s_.r * (0.78 + 0.22 * sin(i * 5 + card_.phase));
    V3 way = V3{q * cos(a), q * sin(a), 1.15 - q}.normalized(), at = hub;
    uint32_t last = 0;
    for (int j = 0; j <= steps; j++) {
      const double t = double(j) / steps;
      if (j) {
        way = (way + fall * (s_.sag / steps)).normalized();
        at += way * (length / steps);
      }
      const Across ray(way);
      // Rows of buds take turns with the gaps between them.
      const double bud = j % 2 || s_.berries ? 1 : is_full_ ? 0.6 : 0.9;
      const double r = s_.f * (j == steps ? 0.2 : (j ? 1 : 0.55) * bud * (1 - 0.3 * t));
      if (s_.berries && j) {
        // Round berries on short stalks around a thin arm.
        const double size = s_.berries * (0.8 + 0.4 * abs(sin(i * 7 + j * 3)));
        const Colour colour = shade(i * 3 + j * j);
        lathe(at + ray(j * 2.4 + i) * (s_.f + size * 0.8), way, is_full_ ? Outline(star) : Outline(bead),
              is_full_ ? 6 : 3, colour, colour, {.radius = size, .half = size});
      }
      const Colour colour = shade(i).lerp(stalk_, s_.berries ? 1 : j ? 0 : 0.8);
      const uint32_t first = sink_.count;
      for (uint32_t k = 0; k <= sides; k++)
        put(at + ray(2 * PI * k / sides + j) * r, 3, double(k) / sides, t, colour, (uint32_t(j) + k) % 2 ? 1.08 : 0.82);
      for (uint32_t k = 0; j && k < sides; k++) sink_.quad(last + k, last + k + 1, first + k + 1, first + k);
      last = first;
    }
  }
}

// Flowers along an axis. Spikes and chains keep their width, cones get thinner.
void Builder::spike() {
  const bool is_cone = s_.head == "cone";
  const double from = s_.from, lean_tip = s_.lean_tip.value_or(s_.lean);
  const int n = int(n_);
  stem({}, {0, 0, 0.96}, s_.stem_width.value_or(0.014));
  if (!s_.solid.empty())
    lathe({0, 0, (from + 1) / 2}, ahead, solidOutline(s_.solid), is_full_ ? 14 : 7, *s_.core0, *s_.core1,
          {.radius = s_.r, .half = (1 - from) / 2});
  for (int i = 0; i < n; i++) {
    const double t = (i + 0.5) / n, a = i * golden + card_.phase,
                 z = mix(from, 1, is_cone ? 1 - sqrt(1 - t) * 0.98 : t);
    const double q = s_.r * (is_cone ? (1 - (z - from) / (1 - from)) * (0.45 + 0.55 * sqrt(std::fmod(i * 0.618, 1)))
                                     : 1 - s_.taper * t);
    const double lean = mix(s_.lean, lean_tip, t);
    const V3 at{q * cos(a), q * sin(a), z}, axis{cos(lean) * cos(a), cos(lean) * sin(a), sin(lean)};
    if ((is_full_ || n < 8) && q > 0.03 && s_.solid.empty()) pedicel({0, 0, max(0.0, z - q * 0.5)}, at, i);
    flower(at, axis, s_.f * (is_cone ? 1 : 1 - s_.shrink * t), s_.spin.value_or(i * 1.9), i);
  }
}

// --- Designs ----------------------------------------------------------------------

// Takes over what the table says. Names in the table begin with `prefix`.
void readDesign(FlowerDesign& s, const Row& row, const std::string& prefix) {
  const auto word = [&](const char* name, std::string_view& into) {
    if (const std::string_view text = row.text(prefix + name); !text.empty()) into = text;
  };
  const auto number = [&](const char* name, auto& into) {
    if (const auto value = row.maybe(prefix + name)) into = *value;
  };
  const auto pair = [&](const char* name, auto& into) {
    if (const auto value = row.maybe(prefix + name)) into = FlowerDesign::Pair{*value, *value};
    if (const auto list = row.numbers(prefix + name); !list.empty()) into = FlowerDesign::Pair{list[0], list[1]};
  };
  // An empty word takes the colour away.
  const auto colour = [&](const char* name, std::optional<Colour>& into) {
    if (!row.has(prefix + name)) return;
    const std::string_view text = row.text(prefix + name);
    into = text.empty() ? std::nullopt : std::optional(Colour(text));
  };
  word("head", s.head);
  word("kind", s.kind);
  word("style", s.style);
  word("profile", s.profile);
  word("solid", s.solid);
  word("colour", s.colour);
  word("tips", s.tips);
  pair("n", s.n);
  if (row.has(prefix + "n.1")) s.many = s.n[1];
  pair("stamens", s.stamens);
  pair("hairs", s.hairs);
  pair("sides", s.sides);
  number("f", s.f);
  number("r", s.r);
  number("stem", s.stem);
  number("stemWidth", s.stem_width);
  number("wide", s.wide);
  number("bossSize", s.boss_size);
  number("bossHeight", s.boss_height);
  number("notch", s.notch);
  number("core", s.core);
  number("leanTip", s.lean_tip);
  number("spin", s.spin);
  number("tilt", s.tilt);
  number("pale", s.pale);
  number("face", s.face);
  number("petals", s.petals);
  number("whorls", s.whorls);
  number("cup", s.cup);
  number("curl", s.curl);
  number("fold", s.fold);
  number("clawAt", s.claw_at);
  number("tube", s.tube);
  number("bore", s.bore);
  number("bossAt", s.boss_at);
  number("stamen", s.stamen);
  number("stamenSpread", s.stamen_spread);
  number("stamenWidth", s.stamen_width);
  number("frill", s.frill);
  number("around", s.around);
  number("long", s.length);
  number("lip", s.lip);
  number("waist", s.waist);
  number("throat", s.throat);
  number("lobe", s.lobe);
  number("lobeCup", s.lobe_cup);
  number("eyeReach", s.eye_reach);
  number("calyx", s.calyx);
  number("arch", s.arch);
  number("rays", s.rays);
  number("hairCover", s.hair_cover);
  number("hair", s.hair);
  number("shade", s.shade);
  number("ribs", s.ribs);
  number("rib", s.rib);
  number("girth", s.girth);
  number("cover", s.cover);
  number("rise", s.rise);
  number("steps", s.steps);
  number("coarse", s.coarse);
  number("berries", s.berries);
  number("sag", s.sag);
  number("from", s.from);
  number("lean", s.lean);
  number("taper", s.taper);
  number("shrink", s.shrink);
  if (const auto value = row.maybe(prefix + "lobes")) s.has_lobes = *value != 0;
  if (const auto value = row.maybe(prefix + "airy")) s.is_airy = *value != 0;
  colour("stalk", s.stalk);
  colour("eye", s.eye);
  colour("boss", s.boss);
  colour("anther", s.anther);
  colour("filament", s.filament);
  colour("marked", s.marked);
  colour("tubeColour", s.tube_colour);
  colour("sepals", s.sepals);
  colour("core0", s.core0);
  colour("core1", s.core1);
  for (int i = 0; row.has(prefix + "shades." + std::to_string(i)); i++)
    s.shades.emplace_back(row.text(prefix + "shades." + std::to_string(i)));
}

// Keeps what is drawn, for measuring and painting.
class Sketch : public Sink {
 public:
  void vertex(const V3& p, const V3&, double, double, const Colour& c) override {
    count++;
    points.push_back(p);
    tints.push_back(c);
  }
  void tri(uint32_t a, uint32_t b, uint32_t c) override { triangles.push_back({a, b, c}); }
  void quad(uint32_t a, uint32_t b, uint32_t c, uint32_t d) override {
    tri(a, b, c);
    tri(a, c, d);
  }
  std::vector<V3> points;
  std::vector<Colour> tints;
  std::vector<std::array<uint32_t, 3>> triangles;
};

}  // namespace

FlowerHead::FlowerHead(const Row& design, const Recipe& p) : leaf_(p.leaf), seed_(p.seed) {
  readDesign(near_, design, "");
  far_ = near_;
  readDesign(far_, design, "far.");
  // Somebody's own colour replaces all shades that the species has.
  std::string_view own;
  if (design.has("own.length")) own = p.organ_colour == design.text("own.2") ? near_.colour : p.organ_colour;
  else if (!near_.tips.empty()) own = p.tips == near_.tips ? near_.colour : p.tips;
  else own = near_.colour.empty() ? p.tips : near_.colour;
  if (own != near_.colour) near_.shades.clear(), far_.shades.clear();
  petal_ = Colour(own);
  if (near_.pale) petal_ = petal_.lerp({1, 1, 1}, near_.pale);

  // The longest side of every head has length one, so that the table can tell its size in lengths of a leaf.
  Sketch sketch;
  build(sketch, upright(1, 0), true);
  double high = 0.01, wide = 0.01;
  for (const V3& point : sketch.points) {
    high = max(high, point.z);
    wide = max(wide, std::hypot(point.x, point.y));
  }
  unit_ = 1 / max(high, 2 * wide);
  height_ = high * unit_;
  half_width_ = min(0.5, max(0.09, wide * unit_));
}

LeafCard FlowerHead::upright(double length, double phase) const {
  return {.dir = ahead, .length = length, .tint = {1, 1, 1}, .green = leaf_, .phase = phase};
}

void FlowerHead::build(Sink& sink, const LeafCard& card, bool is_full) const {
  Builder(sink, is_full ? near_ : far_, card, petal_, is_full).build();
}

void FlowerHead::grow(Sink& sink, const LeafCard& card, bool is_full) const {
  LeafCard scaled = card;
  scaled.length *= unit_;
  build(sink, scaled, is_full);
}

void FlowerHead::paint(Canvas& canvas) const {
  const int n = canvas.n, side = n / 2;
  std::vector<float> depth(size_t(side) * size_t(side));
  for (int tile = 0; tile < 2; tile++) {
    Sketch sketch;
    build(sketch, upright(unit_, near_.face + tile * 1.3), true);
    // Looks into an open flower, but along the side of a spike or chain.
    const double tilt = near_.tilt.value_or(near_.head == "one" ? 0.95 : 0.35), s = sin(tilt), c = cos(tilt);
    const size_t count = sketch.count;
    std::vector<float> xs(count), ys(count), zs(count);
    double low = 0, high = 0.01, wide = 0.01, front = -1e9;
    Colour mean(0, 0, 0);
    for (size_t i = 0; i < count; i++) {
      const V3& at = sketch.points[i];
      xs[i] = float(at.x);
      ys[i] = float(at.z * c - at.y * s);
      zs[i] = float(at.z * s + at.y * c);
      low = min(low, double(ys[i]));
      high = max(high, double(ys[i]));
      wide = max(wide, abs(at.x));
      front = max(front, double(zs[i]));
      for (int k = 0; k < 3; k++) mean[k] += sketch.tints[i][k] / double(count);
    }
    wide = max(wide, half_width_ * 0.98);
    double back = front - 1e-3;
    for (const float z : zs) back = min(back, double(z));
    const double px = (side - 6) / (2 * wide), py = (side - 6) / (high - low);
    for (size_t i = 0; i < count; i++) {
      xs[i] = float(side / 2.0 + xs[i] * px);
      ys[i] = float(3 + (ys[i] - low) * py);
    }
    Random random(seed_ + 311 * tile);
    std::ranges::fill(depth, -1e9f);
    const Colour fill = mean.toSrgb();
    const auto texel = [&](int x, int y) { return size_t(y + side) * size_t(n) + size_t(x + tile * side); };
    for (int y = 0; y < side; y++)
      for (int x = 0; x < side; x++) {
        const size_t k = texel(x, y);
        for (int i = 0; i < 3; i++) canvas.albedo[4 * k + size_t(i)] = toByte(255 * fill[i]);
        canvas.albedo[4 * k + 3] = 0;
        std::copy_n(std::array<uint8_t, 4>{235, 175, 0, 255}.begin(), 4, &canvas.orm[4 * k]);
        canvas.height[k] = 0;
      }
    for (const auto& [a, b, d] : sketch.triangles) {
      const double ax = xs[a], ay = ys[a], az = zs[a], bx = xs[b], by = ys[b], bz = zs[b], dx = xs[d], dy = ys[d],
                   dz = zs[d];
      const double area = (bx - ax) * (dy - ay) - (dx - ax) * (by - ay);
      if (abs(area) < 1e-6) continue;
      const double steep = std::hypot(bz - az, dz - az) * px;
      const double light = 0.6 + 0.36 / (1 + 1.4 * steep / (sqrt(abs(area)) + 1)) + 0.08 * random();
      const int x0 = max(2, int(std::floor(min({ax, bx, dx})))), x1 = min(side - 3, int(std::ceil(max({ax, bx, dx}))));
      const int y0 = max(2, int(std::floor(min({ay, by, dy})))), y1 = min(side - 3, int(std::ceil(max({ay, by, dy}))));
      for (int y = y0; y <= y1; y++)
        for (int x = x0; x <= x1; x++) {
          const double e = ((bx - x) * (dy - y) - (dx - x) * (by - y)) / area;
          const double f = ((dx - x) * (ay - y) - (ax - x) * (dy - y)) / area, g = 1 - e - f;
          if (e < -0.02 || f < -0.02 || g < -0.02) continue;
          const double z = e * az + f * bz + g * dz;
          float& nearest = depth[size_t(y) * size_t(side) + size_t(x)];
          if (z <= nearest) continue;
          nearest = float(z);
          // The hollows between the flowers are darker, since a flat card casts no shadow into them.
          const double open = light * (0.62 + 0.42 * (z - back) / (front - back));
          Colour tone;
          for (int i = 0; i < 3; i++)
            tone[i] = min(1.0, open * (e * sketch.tints[a][i] + f * sketch.tints[b][i] + g * sketch.tints[d][i]));
          tone = tone.toSrgb();
          const size_t k = texel(x, y);
          for (int i = 0; i < 3; i++) canvas.albedo[4 * k + size_t(i)] = toByte(255 * tone[i]);
          canvas.albedo[4 * k + 3] = 255;
          canvas.height[k] = float(0.16 * z);
        }
    }
  }
}

}  // namespace treegen
