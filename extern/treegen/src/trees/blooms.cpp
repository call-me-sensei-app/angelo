#include "blooms.hpp"

#include <algorithm>

#include "flower_heads.hpp"
#include "leaves.hpp"

namespace treegen {

namespace {

const double golden = PI * (3 - std::sqrt(5));

bool isOne(std::string_view word, std::initializer_list<std::string_view> list) {
  return std::ranges::find(list, word) != list.end();
}

constexpr struct {
  std::string_view species, profile;
  double radius, half;
} fruits[] = {{"Indian Gooseberry", "gooseberry", 0.19, 0.178}, {"Surinam Cherry", "ribbed", 0.425, 0.343},
              {"American Persimmon", "persimmon", 0.389, 0.371}, {"Pear Tree", "pear", 0.303, 0.423},
              {"Avocado Tree", "avocado", 0.318, 0.448},         {"Lemon Tree", "lemon", 0.326, 0.446},
              {"Peach Tree", "peach", 0.37, 0.38},               {"Almond Tree", "almond", 0.218, 0.303},
              {"Apricot Tree", "apricot", 0.29, 0.302},          {"Sweet Cherry Tree", "cherry", 0.218, 0.229},
              {"Annona crassiflora", "scaled", 0.43, 0.42}};

// Small fruit in groups on slender stalks.
constexpr struct FruitGroup {
  std::string_view species;
  int full, few;  // seen from close by and from afar
  double radius, half, spread, drop;
  std::string_view unripe;
} groups[] = {{"Brazilian Pepper Tree", 30, 13, 0.07, 0.07, 0.33, 1.05, "#dd4a38"},
              {"Rio Grande Cherry", 4, 2, 0.12, 0.148, 0.24, 0.9, "#e5471f"},
              {"Sweet Cherry Tree", 5, 3, 0.155, 0.15, 0.36, 0.95, "#e0321f"}};

// Draws one flower. `at(along, out, angle)` says where things are: along the stalk from its start and away from it,
// as shares of the length of the card.
class Bloom {
 public:
  Bloom(Surfaces& brush, const Recipe& p, const LeafCard& card, bool is_compact)
      : brush_(brush), p_(p), around_(card.dir), base_(card.base), dir_(card.dir), length_(card.length), phase_(card.phase),
        green_(card.green), tint_(card.tint), colour_(Colour(p.tips) * card.tint), is_compact_(is_compact) {
    start_ = base_ + dir_ * (length_ * 0.2);
  }
  void grow();

 private:
  void tube(const V3& a, const V3& b, double from, double to, const Colour& colour, int sides = 6) {
    brush_.tube(a, b, length_ * from, length_ * to, colour, sides);
  }
  void bead(const V3& at, const V3& axis, double width, double height, const Colour& colour, int sides = 7, int rows = 4,
            std::string_view fruit = {}) {
    brush_.bead(at, axis, length_ * width, length_ * height, colour, sides, rows, fruit);
  }
  void blade(const V3& base, const V3& axis, const V3& direction, double length, double width, double rise, double arch,
             const Colour& colour, const BladeStyle& style = {}) {
    brush_.blade(base, axis, direction, length_ * length, length_ * width, length_ * rise, length_ * arch, colour, style);
  }
  V3 along(const V3& from, double by) const { return from + dir_ * (length_ * by); }
  V3 out(const V3& from, const V3& ray, double by) const { return from + ray * (length_ * by); }

  void ulmo();
  void sumac();
  void umbel(bool is_elder, bool is_choke);
  void gum();
  void flame();
  void cone();
  void fruit();
  void fruitGroup(const FruitGroup& group);
  void wingnut();
  void stamens();
  void wattle();
  void dogwood();
  void corolla();

  Surfaces& brush_;
  const Recipe& p_;
  Frame around_;
  V3 base_, dir_, start_;
  double length_, phase_;
  Colour green_, tint_, colour_;
  Colour pollen_{"#ffbf4d"};
  bool is_compact_;
};

void Bloom::grow() {
  const std::string_view form = p_.shape, name = p_.species;
  const bool is_bloom = form == "bloom", is_elder = name == "American Elderberry", is_choke = name == "Black Chokeberry";
  if (form == "longstalk") {
    const V3 centre = along(base_, 0.86);
    tube(base_, centre, 0.012, 0.009, green_, is_compact_ ? 3 : 6);
    return bead(centre, dir_, 0.093, 0.097, colour_, is_compact_ ? 6 : 14, is_compact_ ? 4 : 9);
  }
  tube(base_, start_, 0.018, 0.012, green_);
  if (form == "ulmo") return ulmo();
  if (is_bloom && name == "Staghorn Sumac") return sumac();
  if (is_bloom && (is_elder || is_choke || name == "Common Ninebark")) return umbel(is_elder, is_choke);
  if (isGumBlossom(p_)) return gum();
  if (is_bloom && name == "Flame of the Forest") return flame();
  if (form == "cone") return cone();
  if (isFruitShape(form)) return fruit();
  if (form == "raceme" && name == "Chinese Wingnut") return wingnut();
  if (form == "brush" || form == "silk") return stamens();
  if (form == "wattle") return wattle();
  if (is_bloom && isOne(name, {"Flowering Dogwood", "Kousa Dogwood"})) return dogwood();
  corolla();
}

// Four broad white petals around a brush of stamens.
void Bloom::ulmo() {
  for (int i = 0; i < 4; i++)
    blade(start_, dir_, around_(phase_ + i * PI / 2), 0.49, 0.192, 0.143 + 0.034 * std::sin(phase_ + i * 7), -0.037, colour_,
          {.panel = 1, .shape = 0.453, .fold = 0.19, .flare = 0.74, .ripple = 0.043, .rows = is_compact_ ? 3 : 10, .cols = is_compact_ ? 2 : 6, .phase = phase_ + i});
  bead(start_, dir_, is_compact_ ? 0.149 : 0.073, 0.117, pollen_, is_compact_ ? 5 : 10, is_compact_ ? 2 : 4);
  if (is_compact_) return;
  const Colour anther("#b2612d");
  for (int i = 0; i < 64; i++) {
    const double r = std::sqrt((i + 0.5) / 64);
    const V3 tip = out(along(start_, 0.203 - 0.073 * r + 0.024 * std::sin(i * 17)), around_(phase_ + i * golden), 0.041 + 0.171 * r);
    tube(start_, tip, 0.005, 0.003, colour_, 3);
    bead(tip, dir_, 0.009, 0.017, r > 0.6 ? anther : pollen_, 4, 3);
  }
}

// A spike that gets thinner, with tufts of berries all over.
void Bloom::sumac() {
  tube(start_, along(base_, 0.96), 0.18, 0.036, colour_, 8);
  const int count = is_compact_ ? 22 : 42;
  for (int i = 0; i < count; i++) {
    const double t = (i + 0.5) / count, size = 0.087 - 0.045 * t;
    const V3 at = out(along(start_, 0.74 * t), around_(golden * i), 0.155 - 0.12 * t);
    bead(at, dir_, size, size * 1.55, colour_ * (1.2 + 0.35 * std::sin(i)), 5, 3);
  }
}

// Many small flowers or berries on stalks from one point: elderberry, chokeberry and ninebark.
void Bloom::umbel(bool is_elder, bool is_choke) {
  const int count = is_choke ? 12 : is_elder ? 43 : 24;
  const double radius = is_elder ? 0.42 : is_choke ? 0.21 : 0.164, size = is_elder ? 0.066 : is_choke ? 0.062 : 0.045;
  const V3 fork = along(start_, is_elder ? 0.36 : is_choke ? 0.65 : 0.49);
  if (!is_elder) colour_ *= is_choke ? 0.3 : 1.65;
  tube(start_, fork, 0.012, 0.009, green_, 4);
  for (int i = 0; i < count; i++) {
    const double t = (i + 0.5) / count;
    const double rise = is_elder ? 0.24 - 0.05 * t : is_choke ? 0.33 - 0.19 * t : 0.22 - 0.13 * t;
    const V3 at = out(along(fork, rise), around_(i * golden), radius * std::sqrt(t));
    tube(fork, at, 0.005, 0.003, green_, 3);
    bead(at, dir_, size, size * (is_choke ? 1 : is_elder ? 0.62 : 0.85), colour_, is_compact_ ? (is_choke ? 6 : 4) : 7, is_compact_ ? (is_choke ? 3 : 2) : 4);
  }
}

void Bloom::gum() {
  const V3 cup = along(start_, 0.064);
  bead(cup, dir_, 0.136, 0.14, colour_, is_compact_ ? 5 : 9, 4);
  const int count = is_compact_ ? 12 : 52;
  for (int i = 0; i < count; i++) {
    const double t = std::sqrt((i + 0.5) / count);
    const V3 ray = around_(phase_ + i * golden);
    const V3 tip = along(out(cup, ray, 0.47 * t), 0.63 - 0.42 * t * t + 0.052 * std::sin(5 * i));
    tube(out(cup, ray, 0.096 * t), tip, is_compact_ ? 0.023 : 0.011, 0.008, colour_, 3);
    bead(tip, dir_, 0.019, 0.026, pollen_, is_compact_ ? 3 : 5, 3);
  }
}

// The strongly curved keel stands above two shorter wings.
void Bloom::flame() {
  const V3 calyx = along(start_, 0.098);
  bead(calyx, dir_, 0.132, 0.16, Colour("#532c24"), 6, 3);
  for (const double sign : {-1, 1})
    blade(calyx, dir_, around_(phase_ + sign * 1.26), 0.273, 0.183, 0.449, 0.143, colour_, {.fold = 0.62, .rows = is_compact_ ? 3 : 7, .cols = is_compact_ ? 2 : 4});
  blade(calyx, dir_, around_(phase_), 0.443, 0.156, 0.692, 0.243, colour_, {.fold = 0.94, .flare = -0.45, .rows = is_compact_ ? 5 : 11, .cols = is_compact_ ? 3 : 6});
}

void Bloom::cone() {
  bead(along(base_, 0.54), dir_, 0.177, 0.398, colour_, is_compact_ ? 8 : 16, is_compact_ ? 5 : 10, "cone");
  const int n = is_compact_ ? 13 : 39;
  for (int i = 0; i < n; i++) {
    const double u = (i + 0.5) / n;
    const V3 ray = around_(i * golden), root = out(along(start_, 0.65 * u), ray, 0.116 * std::sin(PI * u));
    blade(root, ray.cross(dir_).normalized(), (ray * (0.84 - 0.52 * u) + dir_ * 0.71).normalized(), 0.22 - 0.09 * u, 0.085, 0.035, 0.026,
          colour_ * (0.75 + 0.45 * u), {.shape = 0.42, .fold = 0.67, .rows = is_compact_ ? 2 : 4, .cols = 2});
  }
}

void Bloom::fruitGroup(const FruitGroup& group) {
  const bool is_pepper = group.full > 9, is_far_pepper = is_compact_ && is_pepper;
  // Dense heads need fewer berries from afar, which are a little fatter.
  const int count = is_compact_ ? group.few : group.full;
  const double size = is_far_pepper ? 1.24 : 1;
  const Colour unripe = Colour(group.unripe) * tint_;
  if (is_pepper) tube(start_, along(base_, group.drop), 0.012, 0.006, green_, 3);
  for (int i = 0; i < count; i++) {
    const double t = (i + 0.5) / count;
    const double reach = group.spread * (is_pepper ? 1.12 - 0.8 * t : 0.62 + 0.38 * std::sin(i * 5 + phase_));
    const double fall = is_pepper ? 0.24 + (group.drop - 0.24) * t
                                  : group.drop * (0.72 + 0.28 * std::cos(i * 3 + phase_));
    const V3 at = out(along(base_, fall), around_(phase_ + i * golden), reach);
    if (!is_far_pepper) tube(along(base_, is_pepper ? fall * 0.82 : 0.06), at, 0.011, 0.008, green_, 3);
    const Colour ripe = colour_.lerp(unripe, std::fmod(i * 0.618 + phase_, 1) > 0.72 ? 0.8 : 0.1);
    bead(at, dir_, size * group.radius, size * group.half, ripe, is_compact_ ? (is_pepper ? 4 : 8) : 12,
         is_compact_ ? (is_pepper ? 3 : 5) : 8);
    if (group.species != "Rio Grande Cherry") continue;
    for (int k = 0; k < 3; k++)
      blade(along(at, size * group.half * 0.9), dir_, around_(k * 2.1), 0.07, 0.025, 0.03, 0, green_, {.rows = 2, .cols = 2});
  }
}

void Bloom::fruit() {
  const auto* group = std::ranges::find(groups, std::string_view(p_.species), &FruitGroup::species);
  if (group != std::end(groups)) return fruitGroup(*group);
  const bool is_apple = p_.shape == "apple";
  std::string_view profile = p_.shape;
  double radius = is_apple ? 0.41 : 0.39, half = 0.39;
  const auto* own = std::ranges::find(fruits, std::string_view(p_.species), [](const auto& entry) { return entry.species; });
  if (own != std::end(fruits)) {
    profile = own->profile;
    radius = own->radius;
    half = own->half;
  }
  const V3 core = along(base_, 0.56);
  if (profile != p_.shape) tube(start_, core, 0.012, 0.008, green_);
  bead(core, dir_, radius, half, colour_, is_compact_ ? 14 : 28, is_compact_ ? 9 : 18, profile);
  bead(along(core, profile == "apple" ? 0.311 : half * 0.99), dir_, 0.061, 0.021, Colour("#74462e"), is_compact_ ? 4 : 7, is_compact_ ? 2 : 4);
  if (is_apple) tube(start_, core, 0.016, 0.01, green_);
  BladeStyle sepal;
  if (is_compact_) sepal.rows = sepal.cols = 2;
  for (int i = 0; i < 5; i++) blade(is_apple ? along(start_, 0.063) : start_, dir_, around_(i * 2 * PI / 5), 0.16, 0.029, 0.018, -0.017, green_, sepal);
}

void Bloom::wingnut() {
  const V3 seed = along(start_, 0.24);
  tube(start_, seed, 0.021, 0.017, green_, 4);
  bead(seed, dir_, 0.167, 0.171, colour_, 6, 3);
  for (int k = 0; k < 2; k++) blade(seed, dir_, around_(phase_ + k * PI), 0.491, 0.199, 0.183, -0.095, colour_, {.rows = 4, .cols = 3});
}

// Long threads, as silk trees and pōhutukawas have.
void Bloom::stamens() {
  const bool is_silk = p_.shape == "silk";
  const Colour pale("#ffede5");
  for (int i = 0; i < 52; i++) {
    const double t = (i + 0.5) / 52;
    const V3 ray = around_(i * golden + phase_), foot = out(start_, ray, 0.095 * t), middle = out(along(foot, 0.31), ray, t * 0.16);
    const V3 tip = out(along(foot, 0.77 - 0.37 * t * t + 0.044 * std::cos(i * 47)), ray, t * 0.51);
    tube(foot, middle, 0.009, 0.0075, is_silk ? pale : colour_, 4);
    tube(middle, tip, 0.0075, 0.005, colour_, 4);
    bead(tip, dir_, 0.012, 0.019, is_silk ? colour_ : pollen_, 4, 3);
  }
  bead(start_, dir_, 0.108, 0.093, green_);
}

// Fluffy balls, one on its own or ten along a stalk.
void Bloom::wattle() {
  const auto hairs = [&](const V3& ball, int count, double from, double to, double wave, double turn, double foot, double tip) {
    for (int j = 0; j < count; j++) {
      const double z = (j + 0.5) / (count / 2) - 1;
      const V3 ray = around_(j * golden) * std::sqrt(1 - z * z) + dir_ * z;
      tube(out(ball, ray, from), out(ball, ray, to + wave * std::cos(turn * j)), foot, tip, colour_, 3);
    }
  };
  if (p_.species == "Babul") {
    const V3 ball = along(base_, 0.64);
    tube(start_, ball, 0.022, 0.014, green_);
    bead(ball, dir_, 0.25, 0.25, colour_, 12, 8);
    hairs(ball, 78, 0.24, 0.31, 0.023, 1, 0.017, 0.009);
    return;
  }
  tube(start_, along(base_, 0.87), 0.014, 0.007, green_);
  for (int i = 0; i < 10; i++) {
    const V3 joint = along(start_, i * 0.067), ball = out(joint, around_(phase_ + i * golden), 0.22);
    tube(joint, ball, 0.007, 0.004, green_, 4);
    bead(ball, dir_, 0.14, 0.14, colour_, 10, 7);
    hairs(ball, 54, 0.115, 0.174, 0.014, 13, 0.012, 0.006);
  }
}

void Bloom::dogwood() {
  const bool is_pointed = p_.species == "Kousa Dogwood";
  for (int i = 0; i < 4; i++)
    blade(start_, dir_, around_(phase_ + i * PI / 2), is_pointed ? 0.55 : 0.48, is_pointed ? 0.14 : 0.183, i % 2 ? 0.098 : 0.041, -0.062, colour_,
          {.panel = 1, .notch = is_pointed ? 0 : 0.102, .shape = is_pointed ? 1.07 : 0.51, .fold = 0.24, .flare = is_pointed ? -0.37 : 0.63});
  for (int i = 0; i < 15; i++)
    bead(along(out(start_, around_(i * golden), 0.096 * std::sqrt(i / 15.0)), 0.083 - i * 0.002), dir_, 0.025, 0.067, Colour(is_pointed ? "#adbf56" : "#dfc353"), 5, 3);
}

// All other flowers: petals around a throat, with stamens.
void Bloom::corolla() {
  const std::string_view form = p_.shape, name = p_.species;
  const bool is_magnolia = form == "magnolia", is_fire = form == "firebush", is_cherry = name == "Cherry Bloom";
  const bool is_pea = form == "raceme" || form == "redbud" || name == "Desert Ironwood";
  const bool is_trumpet = form == "rhododendron" || isOne(name, {"Golden Trumpet Tree", "Handroanthus chrysanthus", "Pink Trumpet Tree", "Jacaranda", "Illawarra Flame Tree"});
  const double throat = is_fire ? 0.5 : is_trumpet ? 0.36 : 0;
  const V3 hub = along(start_, throat);
  if (throat) tube(start_, hub, 0.044, is_fire ? 0.075 : 0.172, colour_, 14);
  const int count = is_magnolia ? 9 : is_cherry ? 15 : is_fire ? 4 : 5;
  for (int i = 0; i < count; i++) {
    const V3 ray = around_(phase_ + i * (is_magnolia || is_cherry ? golden : 2 * PI / count));
    const int whorl = is_magnolia ? i / 3 : is_cherry ? i / 5 : 0;
    const bool is_wide = is_pea && i == 0;
    const double spread = is_fire ? 0.19 : is_trumpet ? 0.36 : is_pea && !is_wide ? 0.26 : 0.49 - 0.089 * whorl;
    const double width = is_fire ? 0.05 : is_wide ? 0.34 : is_pea ? 0.138 : form == "floss" ? 0.172 : 0.224;
    const double rise = is_fire ? 0.125 : is_trumpet ? 0.242 : is_magnolia ? 0.41 + 0.16 * whorl : is_pea ? 0.46 : 0.215;
    Colour colour = colour_;
    if (i == 0 && isOne(name, {"Royal Poinciana", "Blue Palo Verde"})) colour = colour.lerp(Colour(name == "Blue Palo Verde" ? "#ee530e" : "#fff1cb"), 0.72);
    if (is_cherry) colour = colour.lerp({1, 1, 1}, 0.12 * whorl);
    blade(out(hub, ray, is_fire ? 0.06 : throat * 0.26), dir_, ray, spread, width * (is_cherry ? 1 - 0.13 * whorl : 1),
          rise + (is_cherry ? 0.084 * whorl : 0) + 0.055 * std::sin(phase_ + i * 23), is_fire ? 0.081 : is_trumpet ? 0.02 : -0.089, colour,
          {.panel = 1, .notch = name == "Fuji Cherry" ? 0.073 : 0, .shape = is_magnolia ? 0.59 : 0.77,
           .fold = 0.28, .flare = 1.15, .ripple = is_magnolia ? 0.039 : 0.103, .rows = 10, .cols = 6, .phase = phase_ + i});
  }
  bead(hub, dir_, is_trumpet ? 0.165 : 0.088, is_magnolia ? 0.28 : 0.121, is_magnolia ? Colour("#d8bf92") : colour_);
  if (form == "floss") {
    const V3 end = along(hub, 0.42);
    tube(hub, end, 0.061, 0.037, Colour("#ffedc4"), 10);
    bead(end, dir_, 0.04, 0.047, pollen_);
    return;
  }
  const int stamens = is_fire ? 1 : is_pea ? 4 : is_magnolia ? 30 : 13;
  for (int i = 0; i < stamens; i++) {
    const V3 tip = out(along(hub, is_fire ? 0.4 : 0.24 + 0.085 * std::cos(i * 33)), around_(phase_ + i * golden), is_fire ? 0.035 : 0.115 + 0.048 * std::sin(i * 17));
    tube(hub, tip, 0.007, 0.005, pollen_, 4);
    bead(tip, dir_, 0.014, 0.026, pollen_, 5, 3);
  }
}

// --- Many simple flowers ------------------------------------------------------

// One flower of length one along z, with its foot at zero.
void drawSimple(Batch& batch, const Recipe& p) {
  Recipe unit;
  unit.height = 1;
  unit.species = p.species;
  Surfaces brush(batch, unit);
  const V3 base, dir{0, 0, 1};
  const Colour green(p.leaf), colour(p.tips);
  const std::string_view form = p.shape, name = p.species;
  const bool is_bloom = form == "bloom";
  const bool is_woody = isOne(name, {"Common Ninebark", "American Elderberry", "Winterberry", "Black Chokeberry", "Staghorn Sumac", "Black Cherry"});
  if (isFruitShape(form) || form == "cone" || form == "ulmo" || form == "longstalk" || (is_bloom && is_woody) ||
      isGumBlossom(p) || (is_bloom && name == "Flame of the Forest")) {
    const LeafCard card{.base = base, .dir = dir, .length = 1, .green = green};
    return growBloom(brush, p, card, true);
  }
  const auto point = [](double r, double a, double z) { return V3{r * std::cos(a), r * std::sin(a), z}; };
  if (form == "wattle") {
    brush.tube(base, point(0, 0, 0.87), 0.018, 0.008, green, 3);
    for (int i = 0; i < 7; i++) brush.bead(point(0.128, i * golden, 0.22 + i * 0.1), dir, 0.178, 0.16, colour, 4, 3);
    return;
  }
  if (form == "brush" || form == "silk") {
    const Colour pale = form == "silk" ? Colour("#ffe2dd") : colour * 0.56;
    for (int i = 0; i < 20; i++) {
      const double t = std::sqrt((i + 0.5) / 20), a = i * golden;
      const V3 tip = point(0.57 * t, a, 0.99 - 0.44 * t * t), side = point(0.016, a + PI / 2, 0);
      const uint32_t k = batch.count;
      for (const int end : {0, 1})
        for (const int sign : {-1, 1}) batch.vertex((end ? tip : base) + side * sign, dir, 0.86 + sign * 0.08, 0.53 + 0.19 * end, end ? colour : pale);
      batch.quad(k, k + 1, k + 3, k + 2);
    }
    return;
  }
  if (is_bloom && isOne(name, {"Flowering Dogwood", "Kousa Dogwood"})) {
    // The American species keeps the notches in its four petals even from afar.
    const bool is_pointed = name == "Kousa Dogwood";
    const V3 centre = point(0, 0, 0.2);
    brush.tube(base, centre, 0.019, 0.021, green, 3);
    brush.tube(centre, point(0, 0, 0.307), 0.104, 0.078, Colour(is_pointed ? "#adbf56" : "#dfc353"), 5);
    for (int i = 0; i < 4; i++) {
      const double a = i * PI / 2, z = i % 2 ? 0.3 : 0.246, edge = is_pointed ? 0.41 : 0.48;
      const uint32_t k = batch.count;
      batch.vertex(centre, dir, 0.875, 0.52, colour);
      batch.vertex(point(0.313, a - edge, z), dir, 0.77, 0.646, colour);
      if (is_pointed) {
        batch.vertex(point(0.538, a, z + 0.068), dir, 0.875, 0.73, colour);
      } else {
        batch.vertex(point(0.48, a - 0.218, z + 0.059), dir, 0.815, 0.72, colour);
        batch.vertex(point(0.434, a, z + 0.035), dir, 0.875, 0.706, colour * 0.67);
        batch.vertex(point(0.48, a + 0.218, z + 0.058), dir, 0.934, 0.72, colour);
      }
      batch.vertex(point(0.313, a + edge, z + 0.032), dir, 0.98, 0.646, colour);
      batch.quad(k, k + 1, k + 2, k + 3);
      if (!is_pointed) batch.quad(k, k + 3, k + 4, k + 5);
    }
    return;
  }
  const bool is_pea = form == "raceme" || form == "redbud" || name == "Desert Ironwood", is_fire = form == "firebush", is_magnolia = form == "magnolia";
  const bool is_trumpet = form == "rhododendron" || isOne(name, {"Illawarra Flame Tree", "Jacaranda", "Golden Trumpet Tree", "Handroanthus chrysanthus", "Pink Trumpet Tree"});
  const int petals = is_pea ? 3 : is_fire ? 4 : is_magnolia ? 7 : 5;
  const double throat = is_fire ? 0.65 : is_trumpet ? 0.56 : 0.22, size = is_fire ? 0.25 : is_pea ? 0.4 : 0.49;
  const double top = is_fire ? 0.78 : is_trumpet ? 0.8 : is_pea ? 0.73 : is_magnolia ? 0.88 : 0.51;
  const V3 centre = point(0, 0, throat);
  brush.tube(base, centre, 0.018, is_fire ? 0.058 : 0.043, is_fire || is_trumpet ? colour : green, 3);
  const Colour middle = colour.lerp(Colour("#ffca56"), 0.25);
  for (int i = 0; i < petals; i++) {
    // A twisted kite with a raised edge looks like a petal from the side too.
    const double a = i * 2 * PI / petals, edge = PI / petals * 1.06, z = top - 0.07;
    const double reach = size * (is_pea && i ? 0.68 : 1) * (0.962 + 0.038 * std::cos(i * 26));
    Colour c = colour * (0.92 + 0.1 * std::sin(31 * i));
    if (i == 0 && name == "Royal Poinciana") c = c.lerp(Colour("#fff2c4"), 0.72);
    const uint32_t k = batch.count;
    batch.vertex(centre, dir, 0.875, 0.52, middle);
    batch.vertex(point(reach * 0.69, a - edge, z), dir, 0.77, 0.65, c);
    batch.vertex(point(reach, a, top + 0.06 * std::sin(a * 3)), dir, 0.875, 0.73, c);
    batch.vertex(point(reach * 0.69, a + edge, z + 0.046), dir, 0.98, 0.65, c);
    batch.quad(k, k + 1, k + 2, k + 3);
  }
  if (!is_pea) brush.tube(centre, point(0, 0, is_fire ? 1 : throat + 0.19), 0.052, 0.024, Colour("#ffbb42"), 3);
}

}  // namespace

void growBloom(Surfaces& brush, const Recipe& recipe, const LeafCard& card, bool is_compact) { Bloom(brush, recipe, card, is_compact).grow(); }

void appendBlossoms(Batch& crown, const Recipe& recipe, const FlowerHead* head, std::span<const LeafCard> cards) {
  Batch flower;
  if (head) head->grow(flower, {.dir = {0, 0, 1}, .length = 1, .tint = {1, 1, 1}, .green = Colour(recipe.leaf)}, false);
  else drawSimple(flower, recipe);
  flower.mesh.computeNormals();
  const Mesh& mesh = flower.mesh;
  for (const LeafCard& card : cards) {
    const uint32_t start = crown.count;
    const V3 x = card.side.turned(card.dir, card.phase), y = card.dir.cross(x);
    const auto turned = [&](const V3& v) { return x * v.x + y * v.y + card.dir * v.z; };
    for (size_t j = 0; j < mesh.corners(); j++) {
      const V3 c = mesh.colour(j);
      crown.vertex(turned(mesh.position(j)) * card.length + card.base, turned(mesh.normal(j)), mesh.uvs[2 * j], mesh.uvs[2 * j + 1],
                   Colour(c.x, c.y, c.z) * card.tint);
    }
    for (size_t j = 0; j < mesh.index.size(); j += 3) crown.tri(start + mesh.index[j], start + mesh.index[j + 1], start + mesh.index[j + 2]);
  }
}

}  // namespace treegen
