#include "leaf_organs.hpp"

#include "../table.hpp"

namespace treegen::leaf {

using std::abs, std::atan2, std::cos, std::exp, std::hypot, std::max, std::min, std::pow, std::sin;

namespace {

bool isOnCard(const Spot& p) { return p.strand.v > 0 && p.strand.v < 1; }
bool isOnBlade(const Spot& p) { return p.strand.f > 0 && p.strand.f < 1; }
// From the middle of an open flower.
double fromMiddle(const Spot& p) { return hypot(p.across, (p.strand.f - 0.5) * 1.74); }

}  // namespace

Organs::Organs(const Design& design) : shape_(design.shape) {
  static constexpr Word<Plant> plants[] = {
      {"American Elderberry", Plant::elderberry},
      {"Staghorn Sumac", Plant::sumac},
      {"Indian Gooseberry", Plant::gooseberry},
      {"Surinam Cherry", Plant::surinam_cherry},
      {"Brittlebush", Plant::brittlebush},
      {"Sickle Bush", Plant::sickle_bush},
      {"Flowering Dogwood", Plant::dogwood},
      {"Jungle Geranium", Plant::jungle_geranium},
      {"Kerda", Plant::kerda},
      {"Andean Fuchsia", Plant::andean_fuchsia},
      {"Red Angel’s Trumpet", Plant::red_trumpet},
      {"Blushing Bride", Plant::blushing_bride},
      {"King Protea", Plant::king_protea},
  };
  static constexpr Word<Bloom> blooms[] = {
      {"bells", Bloom::bells},           {"lacecap", Bloom::lacecap},     {"trumpets", Bloom::trumpets},
      {"pincushion", Bloom::pincushion}, {"forsythia", Bloom::forsythia}, {"pendant", Bloom::pendant},
  };
  const Recipe& p = design.recipe;
  const LeafProfile& profile = design.profile;
  const Row& shrub = tables::shrubs(p.species);
  const std::string_view organ = organShape(p);
  plant_ = read(plants, p.species, Plant::other);
  bloom_ = read(blooms, shrub.text("bloom"), Bloom::other);
  are_there_ = isFruitShape(organ) || isFloweringShape(organ) || organ == "cone";
  are_chosen_ = hasOwnOrgan(p);
  has_berries_ = !are_chosen_ && organ == "bloom" && shrub.number("berries") != 0;
  are_round_ = isFruitShape(organ) || has_berries_;
  has_funnel_ = shrub.number("funnel") != 0;
  is_silk_ = organ == "silk";
  is_apple_ = !are_chosen_ && shape_ == Shape::apple;
  has_bracts_ = profile.bracts.value_or(0) != 0;
  petals_ = profile.bracts.value_or(plant_ == Plant::brittlebush       ? 14
                                    : organ == "magnolia"              ? 8
                                    : plant_ == Plant::jungle_geranium ? 4
                                                                       : 5);
  if (!are_chosen_ && p.species == "Brazilian Pepper Tree") across_ = 7, down_ = 8;
  if (!are_chosen_ && (p.species == "Rio Grande Cherry" || p.species == "Sweet Cherry Tree")) across_ = down_ = 3;
  if (are_chosen_) own_colour_ = Colour(p.organ_colour).toSrgb();
  for (int variant = 0; variant < 4; variant++)
    kinds_[variant] = are_there_ && variant > 1 ? kindOf(variant, design) : Kind::none;
}

Organs::Kind Organs::kindOf(int variant, const Design& design) const {
  const Recipe& p = design.recipe;
  const std::string_view organ = organShape(p);
  const bool is_native = !are_chosen_, is_last = variant == 3;
  if (organ == "bloom" && is_native && (p.species == "Common Ninebark" || p.species == "American Elderberry" ||
                                        p.species == "Staghorn Sumac"))
    return Kind::panicle;
  if (organ == "cone") return Kind::cone;
  if (are_round_) return Kind::fruit;
  if (isGumBlossom(p)) return Kind::gum;
  if (organ == "wattle") return p.species == "Babul" ? Kind::mimosa : Kind::wattle;
  if (organ == "firebush") return Kind::firebush;
  if (is_native && (shape_ == Shape::brush || shape_ == Shape::silk)) return Kind::plume;
  if (organ != "bloom") return Kind::corolla;
  if (is_last && (bloom_ == Bloom::bells || bloom_ == Bloom::lacecap || plant_ == Plant::brittlebush))
    return Kind::calyx;
  if (bloom_ == Bloom::bells || bloom_ == Bloom::trumpets) return Kind::bell;
  if (bloom_ == Bloom::pincushion) return Kind::pincushion;
  if (bloom_ == Bloom::forsythia) return Kind::forsythia;
  if (plant_ == Plant::sickle_bush) return Kind::sickle;
  if (bloom_ == Bloom::pendant) return Kind::pendant;
  if (p.species == "Buttonbush") return Kind::buttonbush;
  if (plant_ == Plant::king_protea) return Kind::protea;
  if (is_native && design.profile.axillary == "ulmo") return Kind::ulmo;
  if (is_native && design.profile.axillary == "longstalk") return Kind::longstalk;
  return Kind::corolla;
}

// --- Outlines -------------------------------------------------------------------------

Mark Organs::draw(const Spot& p) const {
  const double v = p.strand.v, f = p.strand.f, arch = p.strand.arch, x = p.x;
  const bool is_last = p.strand.variant == 3;
  Mark mark;
  switch (kinds_[p.strand.variant]) {
    case Kind::none: break;
    case Kind::panicle: drawPanicle(p, mark); break;
    case Kind::cone: drawCone(p, mark); break;
    case Kind::fruit: drawFruit(p, mark); break;
    case Kind::gum: drawGum(p, mark); break;
    case Kind::mimosa: {
      const double radius = hypot(p.across, (f - 0.64) * 2.92);
      mark.is_leaf = p.is_stem || (isOnBlade(p) && (x < 0.041 || radius < 0.79 + 0.2 * p.speck));
      mark.vein = 0.76 * (1 - clamp(radius)) + 0.34 * p.grain;
      break;
    }
    case Kind::wattle: {
      const double row = std::floor(f * 5);
      const double radius = hypot((p.across - (std::fmod(row, 2) ? 0.27 : -0.27)) * 2.35, (f * 5 - row - 0.5) * 1.47);
      mark.is_leaf = p.is_stem || (isOnBlade(p) && (x < 0.033 || radius < 0.77 + 0.18 * p.speck));
      mark.vein = 0.6 * (1 - clamp(radius)) + 0.28 * p.grain;
      break;
    }
    case Kind::firebush: drawFirebush(p, mark); break;
    case Kind::plume: drawPlume(p, mark); break;
    case Kind::calyx:
      mark.is_leaf = isOnCard(p) && x < 0.47 - 0.21 * f;
      mark.vein = p.midrib();
      break;
    case Kind::bell: {
      const double neck = bloom_ == Bloom::bells ? 0.38 + 0.51 * pow(arch, 0.67) : 0.26 + 0.62 * square(f);
      const double lip = 0.048 * cos(p.across * PI * 2.6 + p.strand.variant);
      mark.is_leaf = v > 0 && v < 0.955 + lip && x < neck;
      mark.vein = 0.39 * p.midrib() + 0.17 * cos(p.across * 11);
      break;
    }
    case Kind::pincushion:
      mark.is_leaf = isOnCard(p) && x < (is_last ? pow(arch, 0.61) : 0.63 + 0.21 * arch);
      mark.vein = p.midrib() * 0.6;
      break;
    case Kind::forsythia:
      mark.is_leaf = isOnCard(p) && x < 0.82 * pow(arch, 0.69);
      mark.vein = p.midrib();
      break;
    case Kind::sickle:
      mark.is_leaf = isOnCard(p) && x < 0.68 * pow(arch, 0.54) + 0.12 * p.speck;
      mark.vein = 0.43 * p.midrib();
      break;
    case Kind::pendant:
      mark.is_leaf = isOnCard(p) && x < (has_funnel_ ? 0.179 + 0.274 * f + 0.512 * pow(f, 4)
                                         : is_last    ? 0.92 * pow(arch, 0.46)
                                                      : 0.9 * pow(arch, 0.78));
      mark.vein = 0.33 * p.midrib();
      break;
    case Kind::buttonbush:
      mark.is_leaf = isOnCard(p) && (x < 0.12 || hypot(p.across, (f - 0.93) * 7) < 0.33 || (f < 0.55 && x < 0.87));
      mark.vein = 0.6 * p.midrib();
      break;
    case Kind::protea:
      mark.is_leaf = isOnCard(p) && x < (is_last ? 0.91 - 0.16 * f : 0.94 * pow(arch, 0.7) * (1.3 - 0.72 * f));
      mark.vein = is_last ? 0.39 * pow(abs(cos(18 * x)), 4) : 0.35 * p.midrib() + 0.2 * (1 - x);
      break;
    case Kind::ulmo: drawUlmo(p, mark); break;
    case Kind::longstalk: {
      const double radius = hypot(p.across * 0.5, v - 0.86) / 0.097;
      mark.is_leaf = (v >= 0 && v < 0.86 && x < 0.027) || radius < 1;
      mark.vein = std::sqrt(clamp(1 - radius * radius));
      break;
    }
    case Kind::corolla: drawCorolla(p, mark); break;
  }
  return mark;
}

// Heads of many small flowers, as seen from afar.
void Organs::drawPanicle(const Spot& p, Mark& mark) const {
  const double f = p.strand.f, x = p.x;
  const double edge =
      plant_ == Plant::sumac ? 0.8 * (1 - f * f)
      : 0.94 * std::sqrt(max(0.0, 1 - square((f - 0.71) / (plant_ == Plant::elderberry ? 0.155 : 0.29))));
  mark.is_leaf = (x < 0.03 && f < 0.77) || (f > 0.13 && x < edge + 0.15 * (p.speck - 0.5) && edge > 0);
  mark.vein = 0.4 * p.speck;
}

void Organs::drawCone(const Spot& p, Mark& mark) const {
  const double f = p.strand.f, phase = PI * (f * 9 + 0.22 * cos(p.across * 14));
  const double width = 0.73 * pow(p.strand.arch, 0.53) * (1.26 - 0.74 * f) + 0.055 * cos(phase * 2);
  mark.is_leaf = p.is_stem || (isOnBlade(p) && p.x < width);
  mark.vein = 0.36 + 0.26 * cos(phase * 2) + 0.16 * cos(p.across * 23 + phase);
}

void Organs::drawFruit(const Spot& p, Mark& mark) const {
  const double f = p.strand.f, radius = hypot(p.across, (f - 0.54) * 2.19);
  const double rim = plant_ == Plant::gooseberry       ? 0.52 + 0.014 * cos(f * 22)
                     : plant_ == Plant::surinam_cherry ? 0.86 + 0.046 * cos(f * 36)
                     : is_apple_                       ? 0.955 - 0.16 * exp(-p.x * 8) + 0.075 * sin(f * 6)
                                                       : 0.932;
  mark.is_leaf = p.is_stem || (isOnCard(p) && radius < rim);
  if (across_) drawFruitGroup(p, mark);
  mark.vein = 1.32 * clamp(1 - radius * radius) + 0.22 * p.grain;
}

// Separate small fruit on stalks, like the solid groups that are seen from close by.
void Organs::drawFruitGroup(const Spot& p, Mark& mark) const {
  const double f = p.strand.f, row = std::floor(f * down_);
  const double place = (p.across * 0.5 + 0.5) * across_ + std::fmod(row, 2) * 0.5 +
                       (across_ > 3 ? 0.3 * sin(row * 5 + p.strand.variant) : 0);
  const double distance = hypot((std::fmod(place, 1) - 0.5) / across_, (std::fmod(f * down_, 1) - 0.5) / down_) *
                          max(across_, down_);
  const bool is_inside = p.x * 0.5 * across_ < across_ * (across_ > 3 ? 0.3 : 0.4) * clamp(1.3 - 0.8 * f);
  mark.is_leaf = p.is_stem || (isOnCard(p) && f > 0.2 && is_inside && distance < 0.47);
}

// A cup and stamens with pollen at their tips, as wide as the threads of the model that is seen from close by.
void Organs::drawGum(const Spot& p, Mark& mark) const {
  const double f = p.strand.f, up = (f - 0.27) * 1.92, angle = atan2(p.across, up), radius = hypot(p.across, up);
  const double ray = rounded(angle * 8), off = abs(angle * 8 - ray);
  const double length = 1.14 - 0.21 * abs(angle) + 0.107 * sin(13 * ray + 1.43 * p.strand.variant);
  const bool is_cup = f > 0.055 && f < 0.31 && p.x < f * 0.9;
  if (abs(length - radius) < 0.048 && off < 0.41) mark.pollen = 0.69;
  const bool is_stamen = abs(angle) < 1.49 && (mark.pollen || (radius < length && off < 0.5 - 0.29 * radius));
  mark.is_leaf = p.is_stem || is_cup || is_stamen;
  mark.vein = 0.39 + 0.32 * cos(50 * angle) + 0.18 * p.grain;
}

void Organs::drawFirebush(const Spot& p, Mark& mark) const {
  const double up = (p.strand.f - 0.07) * 1.7, a = atan2(p.across, up), radius = hypot(p.across, up);
  const double off = a - 0.37 * rounded(a / 0.37);
  const double length = 1.28 - 0.57 * abs(a) + 0.11 * sin(17 * a + p.strand.variant);
  mark.is_leaf =
      p.is_stem || (abs(a) < 1.23 && radius < length && abs(off * radius) < 0.074 + 0.055 * pow(radius / length, 4));
  mark.vein = 0.67 * exp(-abs(off) * 16);
}

// Brushes and silk trees: stamens that spread from one point.
void Organs::drawPlume(const Spot& p, Mark& mark) const {
  const double up = (p.strand.f - 0.1) * 1.23, radius = hypot(p.across, up), a = atan2(p.across, up);
  const double phase = a * (is_silk_ ? 33 : 25) + 0.18 * sin(15 * radius + p.strand.variant);
  const double rim = 0.86 + 0.093 * sin(rounded(phase) * 18.13 + p.strand.variant), off = abs(phase - rounded(phase));
  const double half = abs(radius - rim) < 0.022 ? 0.47 : 0.46 - 0.15 * radius;
  mark.is_leaf = p.is_stem || (abs(a) < 1.38 && radius < rim + 0.014 && off < half);
  mark.vein = 0.5 * (1 - off);
}

// Four petals that taper back to the same amber middle as the model has.
void Organs::drawUlmo(const Spot& p, Mark& mark) const {
  const double up = (p.strand.f - 0.5) * 1.86, r = hypot(p.across, up);
  const double angle = atan2(p.across, up) + p.strand.variant * 0.51;
  const double lobe = max(abs(cos(angle)), abs(sin(angle)));
  const double along = r * lobe / 0.91, off = r * std::sqrt(max(0.0, 1 - lobe * lobe));
  mark.is_leaf = p.is_stem || r < 0.21 || off < 0.348 * pow(sin(PI * clamp(along)), 0.54) * (0.55 + 0.93 * along);
  mark.vein = 0.23 * exp(-abs(sin(angle * 12)) * r * 8);
  mark.pollen = r < 0.29 + 0.026 * sin(angle * 31) ? 1 : 0;
}

// An open flower seen from the front.
void Organs::drawCorolla(const Spot& p, Mark& mark) const {
  const double up = (p.strand.f - 0.5) * 1.74, angle = atan2(p.across, up), radius = hypot(p.across, up);
  const double wave = angle * petals_ + 0.105 * sin(angle * 5 + p.strand.variant);
  const double rim = has_bracts_ ? 0.638 + 0.25 * cos(wave) - (plant_ == Plant::dogwood ? 0.091 * cos(2 * wave) : 0)
                                 : 0.693 + 0.132 * cos(wave) - 0.038 * cos(2 * wave);
  mark.is_leaf = p.is_stem || (isOnBlade(p) && radius < rim);
  mark.vein = 0.48 * exp(-abs(sin(wave * 0.5)) * radius * 39) + 0.23 * exp(-abs(sin(angle * petals_ * 4)) * radius * 8);
  mark.tone = 0.31 * clamp(radius * 1.45);
}

// --- Colours --------------------------------------------------------------------------

Colour Organs::colourOf(const Spot& p, const Mark& mark, Colour colour, const Colour& foliage,
                        const Colour& tip) const {
  if (are_chosen_) return mark.pollen ? own_colour_.lerp({1, 0.78, 0.35}, mark.pollen) : own_colour_;
  if (shape_ == Shape::bloom) colour = petalColour(p, mark, colour, foliage, tip);
  if (shape_ == Shape::brush || shape_ == Shape::silk)
    colour = colour.lerp({1, 1, 1}, (shape_ == Shape::silk ? 0.75 : 0.27) * clamp(1 - 1.53 * p.strand.f));
  return colour;
}

Colour Organs::petalColour(const Spot& p, const Mark& mark, Colour colour, const Colour& foliage,
                           const Colour& tip) const {
  const double f = p.strand.f;
  const bool is_last = p.strand.variant == 3;
  colour = colour.lerp({1, 1, 1}, 0.06 + 0.26 * clamp(0.5 + sin(p.strand.v * 8) * 0.5));
  // Leaves may be borrowed from another species, whose bracts then show as well. The last word is with the shrub.
  if (mark.pollen) colour = Colour(0.98, 0.59, 0.12) * (0.78 + 0.36 * p.speck);
  if (kinds_[2] == Kind::longstalk) colour = p.strand.v < 0.763 ? foliage : tip * (0.67 + 0.33 * mark.vein);
  if (kinds_[2] == Kind::panicle) colour = tip * (0.84 + 0.31 * p.speck);
  if (has_berries_) colour = tip * (is_last ? 1.12 : 0.85);
  if (has_bracts_ && fromMiddle(p) < 0.166) colour = {0.76, 0.72, 0.18};
  switch (bloom_) {
    case Bloom::trumpets: return tip * (0.75 + 0.39 * f);
    case Bloom::pincushion: return is_last ? Colour(1, 0.74, 0.14) : tip * (0.76 + 0.35 * f);
    case Bloom::bells: return is_last ? foliage : colour;
    case Bloom::pendant:
      if (plant_ == Plant::andean_fuchsia) return tip * (is_last ? 0.67 : 1.1);
      if (!has_berries_ && has_funnel_)
        return (plant_ == Plant::red_trumpet ? Colour(0.98, 0.745, 0.092) : tip * 0.65)
            .lerp(tip, smooth(clamp(f * 1.65)));
      return is_last ? colour.lerp({0.38, 0.045, 0.69}, 0.91) : colour;
    default: break;
  }
  switch (plant_) {
    case Plant::sickle_bush: return is_last ? Colour(1, 0.73, 0.096) : tip;
    case Plant::kerda: return tip * (0.88 + 0.42 * f);
    case Plant::blushing_bride: return is_last ? Colour(0.65, 0.24, 0.28) : tip;
    default: return colour;
  }
}

}  // namespace treegen::leaf
