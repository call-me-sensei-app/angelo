// The field of the bark with the scars of lost branches, and its pictures. Ported from bark.js.
#include "bark.hpp"

#include "../bands.hpp"
#include "bark_patterns.hpp"
#include "pictures.hpp"

namespace treegen {

using std::abs, std::floor, std::max, std::min, std::sin;

Recipe barkSettings(const Recipe& recipe) {
  Recipe p = recipe;
  if (!p.bark_source.empty() && p.bark_source != "native") {
    p.species = p.bark_source;
  } else if (p.species == "Ant Tree" && p.bark_type == "shaggy") {
    // The stem of the ant tree is smooth and sheds small thin plates.
    p.bark_type = "mottled";
    p.groove_depth = 0.6;
  } else if (p.species == "Dahurian Birch" && p.bark_type == "scroll") {
    // Plates like paper in no order, with dark gaps between them.
    p.bark_type = "mottled";
    p.groove_scale *= 0.4;
    p.groove_depth *= 3;
  } else if (p.bark_type == "ringed" && isOneOf(p.species, {"Licuri Palm", "Jelly Palm", "Caranday Palm"})) {
    p.species = "Date Palm";
  }
  return p;
}

// --- The field --------------------------------------------------------------

BarkField::BarkField(std::string_view type, const Noise& noise, double scars, const Recipe& settings)
    : noise_(&noise), lean_(settings.grain_lean) {
  const BarkKind kind{type, settings.species, settings.groove_scale, settings.groove_depth, settings.seed};
  if (const GumSkin* skin = gumSkin(type, kind.species)) {
    is_gum_ = true;
    pattern_ = gumBark(*skin, kind, noise);
  } else {
    for (const auto& patternOf : {evergreenBark, sheetBark, flakeBark, caneBark, woodyBark})
      if (!pattern_) pattern_ = patternOf(kind, noise);
  }
  const bool is_plate = type == "plate";
  face_columns_ = kind.period(is_plate ? 11 : 24);
  face_rows_ = kind.period(is_plate ? 12 : 5);
  is_aspen_ = type == "lenticel" && kind.species == "Quaking Aspen";
  if (scars != 0 && type != "ringed") addSockets(scars);
}

// A few healed sockets of branches. Each fits inside a cell of its own, so that both the bend of the fibres around
// it and its raised rim repeat without seams.
void BarkField::addSockets(double amount) {
  has_sockets_ = true;
  for (int j = 0; j < 3; j++)
    for (int i = 0; i < 4; i++) {
      const auto rand = [&](int k) { return noise_->noise((i + k * 5) / 89.0, (j + k * 7) / 67.0, 89, 67); };
      sockets_[size_t(j * 4 + i)] = {.x = 0.36 + rand(2) * 0.28,
                                     .y = 0.38 + rand(3) * 0.24,
                                     .size = (0.38 + 0.62 * rand(4)) * eased((amount - rand(1)) * 6),
                                     .slant = (rand(5) - 0.5) * 0.7,
                                     .stretch = 0.81 + rand(6) * 0.34};
    }
}

// Bends the grain around the socket near by, if there is one.
void BarkField::healSocket(double u, double v) {
  BarkSample& s = sample_;
  const double sx = (u - floor(u)) * (is_aspen_ ? 2 : 4), sy = (v - floor(v)) * 3;
  const Socket& socket = sockets_[min(size_t(sy) * 4 + size_t(sx), sockets_.size() - 1)];
  if (socket.size <= 0) return;
  const double dy = (sy - floor(sy) - socket.y) / socket.size;
  const double dx = (sx - floor(sx) - socket.x) / socket.size + dy * socket.slant;
  // Where an aspen lost a branch it keeps an eye that lies on its side, with pointed ends.
  const double d2 = is_aspen_ ? square(0.94 * abs(dx) + 1.24 * abs(dy + 0.57 * dx * dx))
                              : 1.44 * dx * dx + socket.stretch * dy * dy;
  if (d2 >= 0.105) return;
  const double bend = 1 - eased(d2 / 0.105);
  s.x -= dx * bend * socket.size * 0.188;
  s.y += dy * bend * socket.size * 0.054;
  const double d = max(0.0, std::sqrt(d2) * 7.6 + s.chip * (is_gum_ ? 0.76 : 0.29) + s.grit * 0.17);
  s.core = 1 - eased((d - 0.27) * 2.6);
  s.wound = 1 - eased(abs(d - 0.53) * 6);
  s.collar = (1 - eased(abs(d - 0.86) * 2.75)) * (0.91 + s.grain);
  s.rings = sin(d * 30 + 1.9 * s.grit) * (1 - eased(d * 0.74));
  if (is_gum_) {
    const double healed = bend * (0.32 + s.grain * 0.32 + s.chip * 0.25);
    s.core *= healed;
    s.wound *= healed;
    s.collar *= healed * 0.52;
    s.rings *= healed * 0.16;
  }
  s.scar = 0.41 * s.collar - 0.39 * s.wound - 0.32 * s.core;
}

constexpr Noise::Period drift_scale{5, 3}, grain_scale{15, 8}, chip_scale{47, 31}, grit_scale{133, 119};

const BarkSample& BarkField::operator()(double u, double v) {
  return sample(u, v, noise_->noise(u, v, drift_scale), noise_->noise(u, v, grain_scale),
                noise_->noise(u, v, chip_scale), noise_->noise(u, v, grit_scale));
}

const BarkSample& BarkField::sample(double u, double v, double drift, double grain, double chip, double grit) {
  BarkSample& s = sample_;
  s = {.drift = drift - 0.5, .grain = grain - 0.5, .chip = chip - 0.5, .grit = grit - 0.5};
  s.x = u + 0.061 * s.drift + 0.024 * s.grain + 0.009 * s.chip + 0.003 * s.grit;
  if (lean_ != 0) s.x += lean_ * sin(2 * PI * v) / 6.283185;
  s.y = v + 0.058 * s.grain + 0.016 * s.chip + 0.005 * s.grit;
  if (has_sockets_) healSocket(u, v);
  s.face = noise_->noise(s.x, s.y, face_columns_, face_rows_);
  s.relief = s.scar;
  if (pattern_) pattern_(s, u, v);
  return s;
}

// --- The pictures -----------------------------------------------------------

namespace {

// The colour of layers of bark, as shares of its tint: above, and how much they differ below.
struct LayerTint {
  std::string_view type, species;
  Tint above, below;
};
constexpr LayerTint layer_tints[] = {
    {"smooth", "Quiver Tree", {1.02, 0.88, 0.74}, {0, 0.21, 0.52}},
    {"fibrous", "English Yew", {1.08, 0.96, 0.91}, {-0.24, 0.14, 0.24}},
    {"fibrous", "Red Snakebark Maple", {1, 1, 1}, {0, 0, 0.55}},
    {"paper", "River Birch", {0.95, 1.18, 1.43}, {-0.09, -0.38, -0.61}},
    {"lace", "", {0.98, 1, 0.98}, {0.13, 0, -0.22}},
    {"spotted", "", {0.98, 1, 0.98}, {0.13, 0, -0.22}},
    {"satin", "Tibetan Cherry", {1, 0.92, 0.89}, {0, 0.75, 0.93}},
    {"satin", "Striped Maple", {1, 1, 1}, {0, -0.09, 0.65}},
};

class BarkPainter {
 public:
  BarkPainter(Canvas& canvas, const Recipe& recipe);
  void paint(int first_row, int last_row);

 private:
  // One texel: its place, what the field says, and the fine noise that only pictures show.
  struct Spot {
    double u, v;
    const BarkSample& bark;
    double dust, fibre, thread, flake, pore, streak, mottling, island;
  };
  // What it looks like before weather and lichen come over it. Ash is bark that faded to grey.
  struct Look {
    double height, value, exposed = 0, cavity = 0, ash = 0;
    Tint tint = {1, 1, 1};
  };
  using Painter = Look (BarkPainter::*)(const Spot&) const;

  Painter painterOf(std::string_view type) const;
  Look gum(const Spot&) const;
  Look carved(const Spot&) const;
  Look paper(const Spot&) const;
  Look rainbow(const Spot&) const;
  Look ringed(const Spot&) const;
  Look plain(const Spot&) const;
  void breakPlates(const Spot& spot, Look& look) const;
  void finish(const Spot& spot, Look look, size_t i);

  Canvas& canvas_;
  const Recipe p_;
  const Noise noise_;
  BarkField field_;
  const GumSkin* skin_;
  const LayerTint* layer_tint_ = nullptr;
  Painter painter_;
  Colour tint_;
  bool is_snake_, is_cherry_, is_aleppo_, is_ninebark_, is_powder_, is_dogwood_, is_willow_;
  double fibre_strength_, thread_strength_;  // how rough the fibres are
  double ash_strength_, damage_;             // damage is how much wears and breaks off
};

BarkPainter::BarkPainter(Canvas& canvas, const Recipe& recipe)
    : canvas_(canvas), p_(barkSettings(recipe)), noise_(p_.seed + 13), field_(p_.bark_type, noise_, p_.scars, p_),
      skin_(gumSkin(p_.bark_type, p_.species)), painter_(painterOf(p_.bark_type)), tint_(Colour(p_.bark).toSrgb()) {
  const std::string &type = p_.bark_type, &species = p_.species;
  is_snake_ = type == "fibrous" && species == "Red Snakebark Maple";
  is_cherry_ = type == "plate" && species == "Black Cherry";
  is_aleppo_ = type == "plate" && species == "Aleppo Pine";
  is_dogwood_ = (type == "satin" && species == "Red Osier Dogwood") ||
                (type == "smooth" && species == "Common Dogwood");
  is_willow_ = (type == "smooth" && (species == "Purple Willow" || species == "Creeping Willow")) ||
               (type == "fine" && species == "Pussy Willow");
  is_ninebark_ = type == "paper" && species == "Common Ninebark";
  is_powder_ = skin_ && skin_->style == "powder";
  const bool is_birch =
      type == "paper" ? isOneOf(species, {"Silver Birch", "Paper Birch", "Mountain Birch", "River Birch"})
                      : type == "scroll" && species == "Himalayan Birch";
  const bool is_sheet = isSheet(type, species);
  const bool is_fine = is_snake_ || is_birch || is_sheet ||
                       isOneOf(type, {"smooth", "satin", "lenticel", "lace", "spotted", "scribbly", "mottled"});
  fibre_strength_ = is_fine ? 0.24 : 1;
  thread_strength_ = type == "stringybark" ? 0.21 : 0.16;
  ash_strength_ = type == "ironbark" ? 0.2 : is_fine ? 0.45 : 0.74;
  damage_ = is_sheet || isOneOf(type, {"smooth", "lenticel", "satin", "spotted", "scribbly", "mottled"}) ? 0.25
            : type == "paper"                                                                            ? 0.45
            : type == "fine"                                                                             ? 0.6
                                                                                                         : 1;
  const auto found = std::ranges::find_if(layer_tints, [&](const LayerTint& layer) {
    return layer.type == type && (layer.species.empty() || layer.species == species);
  });
  if (found != std::end(layer_tints)) layer_tint_ = found;
}

BarkPainter::Painter BarkPainter::painterOf(std::string_view type) const {
  if (skin_) return &BarkPainter::gum;
  if (field_.isCut()) return &BarkPainter::carved;
  if (type == "paper") return &BarkPainter::paper;
  if (type == "rainbow") return &BarkPainter::rainbow;
  if (type == "ringed") return &BarkPainter::ringed;
  return &BarkPainter::plain;
}

void BarkPainter::paint(int first_row, int last_row) {
  const int n = canvas_.n;
  Random random(p_.seed);
  size_t i = size_t(first_row) * size_t(n);
  random.skip(i);
  // Only noise at (u, v) follows the grid. Fibres and pores follow the bent grain instead.
  Noise::Rows drift(noise_, n, drift_scale), grain(noise_, n, grain_scale);
  Noise::Rows chip(noise_, n, chip_scale), grit(noise_, n, grit_scale), mottling(noise_, n, {7, 10});
  Noise::Rows broad(noise_, n, {11, 13}), medium(noise_, n, {34, 39}), fine(noise_, n, {71, 85});
  for (int j = first_row; j < last_row; j++) {
    const double v = (j + 0.5) / n;
    for (auto* layer : {&drift, &grain, &chip, &grit, &mottling, &broad, &medium, &fine}) layer->setRow(j);
    for (int k = 0; k < n; k++, i++) {
      const double u = (k + 0.5) / n;
      const BarkSample& bark = field_.sample(u, v, drift[k], grain[k], chip[k], grit[k]);
      const double x = bark.x, y = bark.y;
      const Spot spot{.u = u,
                      .v = v,
                      .bark = bark,
                      .dust = random() - 0.5,
                      .fibre = noise_.noise(x, y, 98, 18) - 0.5,
                      .thread = noise_.noise(x + 0.002 * bark.grit, y, 237, 48) - 0.5,
                      .flake = noise_.noise(x, y, 86, 93) - 0.5,
                      .pore = noise_.noise(x, y, 213, 237) - 0.5,
                      .streak = noise_.noise(x, y, 42, 7) - 0.5,
                      .mottling = mottling[k] - 0.5,
                      .island = 0.61 * broad[k] + 0.24 * medium[k] + 0.15 * fine[k]};
      finish(spot, (this->*painter_)(spot), i);
    }
  }
}

// Pale new skin, grey older sheets and warm streaks between them.
BarkPainter::Look BarkPainter::gum(const Spot& t) const {
  const BarkSample& s = t.bark;
  const double warm = skin_->warm * (1 - s.fleck), cool = skin_->cool * eased(s.fleck);
  return {.height = 0.48 + s.relief - s.scar + 0.016 * t.fibre + 0.019 * t.streak + 0.017 * t.pore,
          .value = (is_powder_ ? 0.952 : 0.987) + s.stain + 0.11 * s.drift + 0.061 * s.grain + 0.052 * t.streak +
                   0.033 * s.chip,
          .exposed = 0.09 + 0.24 * s.groove,
          .cavity = s.groove * 0.57,
          .tint = {(1 + warm - cool * 0.54) * (1 - 0.1 * s.ink), (1 - 0.4 * warm) * (1 - 0.38 * s.ink),
                   (1 - warm + cool) * (1 - 0.56 * s.ink)}};
}

// Every bark that a pattern cuts into.
BarkPainter::Look BarkPainter::carved(const Spot& t) const {
  const BarkSample& s = t.bark;
  const double fissure = eased((s.groove - 0.36) * 2.4);
  const double fibres = (0.21 * t.fibre + thread_strength_ * t.thread + 0.1 * t.streak) * fibre_strength_;
  Look look{.height = 0.46 + s.relief - s.scar + fibres + 0.07 * t.pore - 0.12 * fissure,
            .value = 0.94 + s.stain + 0.16 * s.grain + 0.11 * s.drift + fibres + 0.11 * t.flake + 0.12 * s.chip +
                     0.32 * s.relief,
            .exposed = clamp(0.48 * s.groove + 0.72 * s.fleck + 0.11 * s.grain),
            .cavity = clamp(0.51 * s.groove + 0.39 * fissure + 0.1 * fibre_strength_ * t.flake)};
  look.ash = clamp(0.21 + 0.29 * s.grain + 0.27 * s.drift - 0.51 * look.cavity) * (s.tint ? 0.22 : ash_strength_);
  if (s.tint) look.tint = *s.tint;
  else if (layer_tint_)
    for (size_t c = 0; c < 3; c++) look.tint[c] = layer_tint_->above[c] + layer_tint_->below[c] * s.fleck;
  if (is_snake_) {
    const double rust = eased((s.chip + 0.32 * s.grit - 0.36) * 8);
    look.tint[0] += 0.09 * rust;
    look.tint[2] -= 0.07 * rust;
  }
  return look;
}

// Dark pores that lie on their side, and torn edges where pale sheets overlap.
BarkPainter::Look BarkPainter::paper(const Spot& t) const {
  const BarkSample& s = t.bark;
  const double yy = t.v + 0.022 * s.drift + 0.008 * s.grain + 0.002 * s.grit;
  const double pores = noise_.noise(t.u + 0.01 * s.chip, yy, 22, 173);
  const double slit = eased((pores + 0.1 * t.dust + 0.16 * t.flake - 0.735) * 7);
  const double peel = noise_.noise(s.x, yy, 9, 18) + 0.31 * s.chip + 0.21 * s.grit + 0.14 * t.pore;
  const double scar = eased((peel - 0.71) * 11), lip = 1 - eased(abs(peel - 0.69) * 22);
  const double crease = noise_.noise(t.u, yy + 0.002 * t.pore, 7, 89);
  const double strip = eased((crease + s.chip * 0.24 - 0.72) * 12);
  const double curl = (1 - eased(abs(crease - 0.77) * 19)) * eased(0.47 + s.grain + s.chip);
  return {.height = 0.48 + 0.14 * s.grain - 0.31 * slit - 0.4 * scar + 0.19 * lip + 0.055 * t.fibre + 0.17 * curl -
                    0.11 * strip,
          .value = 1.01 + 0.26 * s.drift + 0.13 * s.chip + 0.17 * lip - 0.19 * scar + 0.19 * curl,
          .exposed = 0.52 * scar + 0.24 * slit + 0.18 * strip,
          .cavity = clamp(0.88 * scar + 0.63 * slit + 0.24 * strip)};
}

// Fresh green skin turns blue, purple, orange and maroon as it ages. Strips peel one after another, each from its own
// part of the stem. Every strip is long, tapers at both ends and covers the ones before.
BarkPainter::Look BarkPainter::rainbow(const Spot& t) const {
  // Shares of each channel keep the chosen tint of the bark at every stage of peeling.
  static constexpr Tint layers[] = {{0.79, 1.03, 0.66}, {0.55, 0.82, 0.6},  {0.55, 0.74, 1.13},
                                    {0.78, 0.63, 0.98}, {1.36, 0.77, 0.47}, {0.82, 0.48, 0.56}};
  const BarkSample& s = t.bark;
  int top = 0;
  double near = 1;
  for (int i = 1; i < 6; i++) {
    const double strip = 0.46 * noise_.noise(s.x + 0.171 * i, s.y + 0.37 * i, 9, 2) +
                         0.54 * noise_.noise(s.x + 0.31 * i, s.y + 0.23 * i, 27, 2) + 0.13 * t.streak +
                         0.09 * t.fibre + 0.02 * t.flake;
    const double past = strip - 0.585 - 0.012 * i;
    if (past > 0) top = i;
    near = past > 0 ? past : min(near, -past);
  }
  const double edge = 1 - eased(near * 34);
  return {.height = 0.57 - 0.021 * top + 0.08 * edge + 0.05 * t.fibre + 0.03 * t.thread,
          .value = 0.99 + 0.2 * s.drift + 0.16 * s.grain + 0.42 * t.streak + 0.2 * t.fibre,
          .cavity = 0.13 * edge,
          .tint = layers[top]};
}

BarkPainter::Look BarkPainter::ringed(const Spot& t) const {
  const BarkSample& s = t.bark;
  const double ring = t.v * 13 + 0.23 * sin(t.v * 12 * PI) + 0.11 * sin(t.v * 4 * PI) + 0.26 * s.drift +
                      0.13 * s.grain + 0.075 * s.chip + 0.035 * s.grit;
  const double seam = ring - floor(ring), scar = 1 - eased(seam * 4.7);
  const double tear = eased((t.fibre + t.thread * 0.35 + 0.24 * s.chip - 0.27) * 8);
  return {.height = 0.32 + 0.29 * seam - 0.37 * scar + 0.18 * t.fibre - 0.14 * tear,
          .value = 0.79 + 0.36 * seam + 0.31 * s.grain + 0.18 * t.thread + 0.26 * t.fibre + 0.24 * t.flake,
          .exposed = 0.39 * tear + 0.28 * scar,
          .cavity = 0.68 * scar + 0.24 * tear};
}

BarkPainter::Look BarkPainter::plain(const Spot& t) const {
  const BarkSample& s = t.bark;
  const double line = (1 - eased(abs(t.fibre + 0.05 * t.thread) * 14)) * eased(2 * s.chip + 0.57);
  const double scar = eased((noise_.noise(s.x, s.y, 14, 92) + 0.12 * s.grit - 0.77) * 7);
  return {.height = 0.44 + 0.16 * s.grain + 0.19 * t.streak + 0.09 * t.fibre + 0.09 * t.thread - 0.17 * line -
                    0.14 * scar,
          .value = 0.97 + 0.36 * s.drift + 0.2 * s.chip + 0.19 * s.grain + 0.18 * t.streak + 0.12 * t.flake,
          .cavity = 0.34 * line + 0.23 * scar,
          .ash = 0.31 + 0.43 * s.drift};
}

// The bleached outer plates of an Aleppo Pine split and show the rusty bark within.
void BarkPainter::breakPlates(const Spot& t, Look& look) const {
  const BarkSample& s = t.bark;
  const double fissure = noise_.cells(s.x + 0.014 * t.streak, s.y + 0.012 * s.grain, 11, 5);
  const double broken = eased((0.104 + 0.071 * s.chip + 0.087 * s.grit - fissure) * 15);
  const double skin = eased(0.68 + 1.9 * t.mottling + 1.2 * t.fibre + 0.73 * t.flake - 1.27 * broken);
  look.height += (0.12 * skin - 0.22 * broken) * p_.groove_depth;
  look.cavity = max(look.cavity, 0.69 * broken);
  look.ash += 0.42 * skin;
  look.exposed += 0.89 * (1 - skin);
}

void BarkPainter::finish(const Spot& t, Look look, size_t i) {
  const BarkSample& s = t.bark;
  look.height += s.scar;
  // Short chips follow the grain. Pores break through the dry outer scales.
  const double fleck = noise_.noise(s.x * 2, s.y * 2, 223, 177) - 0.5;
  const double hair = noise_.noise((s.x + 0.0016 * t.pore) * 3, s.y, 227, 109) - 0.5;
  const double fine = 0.41 * fleck + 0.29 * hair + 0.3 * t.dust;
  const double pit = eased((t.pore + 0.63 * fine + 0.22 * s.grit - 0.33) * 10);
  const double crack =
      (1 - eased(abs(t.thread + 0.46 * hair + 0.14 * t.dust) * 10)) * eased((s.grain + t.fibre + 0.32) * 2);
  const double worn = eased(0.48 + 0.74 * t.mottling + 1.1 * s.chip + 0.97 * t.streak + 0.61 * fine);
  const double scuff = eased((t.flake + 0.6 * t.pore + 0.62 * s.grit + fine * 0.62 - 0.31) * 10) * worn;
  const double splinters = 0.36 * hair + 0.28 * fleck + 0.18 * t.dust - 0.27 * crack - 0.39 * pit + 0.28 * scuff;
  const double damage = damage_ * (0.48 + 0.54 * worn) * (1 - 0.55 * look.cavity);
  look.height += (0.26 * splinters + 0.11 * scuff) * damage + 0.09 * s.rings;
  look.value += (splinters + 0.13 * scuff) * damage + 0.13 * s.rings + 0.17 * s.collar - 0.21 * s.core;
  look.cavity = clamp(look.cavity + 0.42 * s.wound + 0.34 * s.core + 0.18 * pit * damage_);
  look.exposed = clamp(look.exposed + 0.24 * scuff + 0.46 * s.core + 0.19 * s.collar);
  if (is_aleppo_) breakPlates(t, look);
  const double cavity = look.cavity;

  // Pale crusts around smaller islands of green. Their broken margins are raised, and the pores and cracks of the
  // bark survive in between.
  const double border = t.island + 0.14 * s.grit + 0.11 * fine + 0.05 * t.pore - (0.83 - p_.lichen * 0.39);
  const double spread = min(1.0, p_.lichen * 4) * (1 - 0.78 * cavity);
  const double colony = eased(border * 28) * spread, margin = (1 - eased(abs(border - 0.022) * 29)) * spread;
  const double chalk = clamp(0.41 + 0.9 * t.flake + 0.42 * t.pore + 0.6 * t.mottling + 0.43 * margin + 0.7 * fine);
  const double texture = 0.115 * s.grit + 0.16 * t.pore + 0.09 * t.dust + 0.09 * t.flake;
  const double faded =
      p_.weathering * eased(0.56 + 1.4 * s.drift + 0.85 * t.mottling + 0.66 * t.thread - 0.61 * cavity);
  const double tone = (look.value + texture + 0.21 * look.ash + 0.17 * faded) * (1 - cavity * 0.58);
  const double warmth = 0.19 * look.exposed - 0.115 * look.ash - 0.21 * faded;
  double contrast = 1;
  if (is_cherry_) contrast = 0.44 + 0.83 * eased(s.edge * 5);
  if (is_ninebark_) {
    const double peel = noise_.cells(s.x + 0.008 * t.thread, s.y, 13, 1);
    contrast = 0.57 + 0.45 * eased(peel * 9) + 0.49 * std::exp(-abs(peel - 0.105) * 52);
  }
  // Small, pale pores interrupt the coloured skin of young stems.
  double pores = 0;
  if (is_dogwood_ || is_willow_) {
    const double pore = noise_.noise(t.u + 0.008 * s.chip, t.v, is_dogwood_ ? 26 : 39, is_dogwood_ ? 48 : 64);
    pores = eased((pore + 0.047 * s.grit - 0.824) * 13) * (is_dogwood_ ? 0.84 : 0.48);
    look.height += 0.14 * pores;
    if (is_willow_) look.exposed += 0.43 * eased(0.51 + 1.6 * s.grain + s.drift);
  }
  static constexpr double lichens[] = {0.28, 0.34, 0.18}, crusts[] = {0.71, 0.71, 0.625};
  uint8_t *albedo = &canvas_.albedo[i * 4], *orm = &canvas_.orm[i * 4];
  for (int c = 0; c < 3; c++) {
    const double base = tint_[c] * (1 + (1 - c) * warmth) * look.tint[size_t(c)];
    const double lichen = lichens[c] + 0.43 * chalk, crust = crusts[c] + 0.13 * fine;
    const double colour = tone * base * (1 - 0.89 * colony) + 0.89 * colony * (lichen + texture);
    const double surface = (colour + (crust - colour) * margin * 0.76) * contrast;
    albedo[c] = toByte(255 * (surface + pores * (0.89 - 0.074 * c - surface)));
  }
  albedo[3] = 255;
  const double elevation = look.height + 0.14 * texture + 0.084 * margin + 0.138 * colony;
  canvas_.height[i] = float(elevation * p_.ridges);
  orm[0] = toByte(255 * clamp(0.99 - 0.39 * cavity + 0.05 * s.grit));
  orm[1] = toByte(255 * clamp(p_.roughness + s.peel_roughness + 0.16 * cavity - 0.19 * look.exposed + 0.13 * look.ash +
                              texture + 0.12 * fine - 0.12 * colony));
  // Shaders that shift the picture by its height read it from here.
  orm[3] = toByte(255 * clamp(0.23 + 0.61 * elevation));
}

}  // namespace

void paintBark(Canvas& canvas, const Recipe& recipe) {
  inBands(0, canvas.n, [&](int from, int to) { BarkPainter(canvas, recipe).paint(from, to); });
}

}  // namespace treegen
