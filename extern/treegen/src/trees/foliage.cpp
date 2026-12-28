#include "foliage.hpp"

#include <algorithm>

#include "../plants/surfaces.hpp"
#include "native_leaf.hpp"

namespace treegen {

namespace {

// Half the width of a leaf for its length, unless its species says otherwise.
double usualWidth(std::string_view shape) {
  constexpr struct {
    std::string_view shape;
    double width;
  } widths[] = {{"lance", 0.153},   {"maple", 0.54},     {"frond", 0.045},       {"compound", 0.41},  {"bloom", 0.51},
                {"oak", 0.345},     {"needle", 0.42},    {"pine", 0.4},          {"oval", 0.33},      {"fan", 0.59},
                {"palmate", 0.59},  {"sword", 0.078},    {"scale", 0.35},        {"flame", 0.49},     {"round", 0.42},
                {"redbud", 0.48},   {"raceme", 0.52},    {"pleated", 0.76},      {"star", 0.55},      {"magnolia", 0.36},
                {"floss", 0.6},     {"tulip", 0.51},     {"fern", 0.14},         {"wattle", 0.16},    {"firebush", 0.29},
                {"succulent", 0.129}, {"citrus", 0.28},  {"apple", 0.36},        {"paddle", 0.179},   {"seagrape", 0.51},
                {"rhododendron", 0.19}, {"brush", 0.24}, {"silk", 0.41}};
  const auto* found = std::ranges::find(widths, shape, [](const auto& entry) { return entry.shape; });
  return found == std::end(widths) ? NAN : found->width;
}

bool isOne(std::string_view word, std::initializer_list<std::string_view> list) {
  return std::ranges::find(list, word) != list.end();
}

}  // namespace

// --- Autumn -------------------------------------------------------------------

AutumnColours::AutumnColours(const Recipe& p, const Noise& noise, double mix, bool is_mixed)
    : p_(p),
      noise_(noise),
      mix_(mix),
      mean_(Colour(p.leaf).lerp(Colour(p.tips), is_mixed ? 0.015 : 0.3)),
      atlas_(atlasColour(mean_, mix)),
      gold_("#e8b82e"),
      late_(p.autumn_colour) {}

// Looks once, at the stalk, and uses the random number that the leaf has drawn anyway. So a change of colour moves
// no twig.
void AutumnColours::apply(const V3& base, double roll, double shade, Colour& tint) const {
  const Recipe& p = p_;
  const double x = base.x / p.height, y = base.y / p.height, z = base.z / p.height;
  const double outer = std::min(1.0, std::hypot(x - p.lean * y, z) / p.spread), high = clamp((y - p.start) / (1 - p.start));
  const double patch = noise_.noise(x + z * 0.41, y + z * 0.57, 5, 5), cluster = noise_.noise(z - x * 0.55, y + x * 0.3, 17, 15);
  const double exposure = 0.32 * high + 0.16 * outer + 0.38 * patch + 0.2 * cluster;
  const double onset = clamp(0.99 - exposure - (roll - 0.5) * 0.13, 0.105, 0.77);
  const double t = p.autumn - onset;
  Colour colour = gold_.lerp(late_, smoothstep(t + (cluster - 0.5) * 0.18, 0.04, 0.37));
  const double dry = smoothstep(t, 0.35, 0.76);
  colour = colour.lerp(gold_, 0.16 * (1 - dry) * (1 - roll * 0.7)) * (shade * (0.85 + 0.21 * roll) * (1 - dry * 0.41));
  tint = (tint * mean_).lerp(colour, smoothstep(t, -0.09, 0.12));
  // Eases out the highlights above one instead of cutting them all at once.
  for (int c = 0; c < 3; c++) {
    const double value = tint[c] / std::max(0.001, atlas_[c]);
    tint[c] = value - mix_ * std::max(0.0, value - 1);
  }
}

// --- One leaf -----------------------------------------------------------------

Foliage::Foliage(const Recipe& p, const Kind& kind, const Noise& noise, const HeightResponse& response, double leaf_size)
    : random(p.seed + 893),
      profile(leafProfile(p)),
      scale(p.height / 10),
      width(profile.width.value_or(usualWidth(p.shape))),
      rows(p.isCloseup() ? 3 : 2),
      conifer(profile.conifer()),
      has_native_boughs(conifer && isOne(p.leaf_source, {"native", p.species})),
      blossoms(treeFlower(p)),
      organ(blossoms ? "" : organShape(p)),
      fan_ribs(p.isCloseup() ? 96 : 48),
      fan_rows(p.isCloseup() ? 9 : 6),
      is_paddle(kind.traveller && p.shape == "paddle" && !hasOwnOrgan(p)),
      blade_rows(is_paddle ? (rows == 3 ? 33 : 17) : kind.crown && kind.crown->blade_rows[0] ? kind.crown->blade_rows[size_t(rows - 2)] : rows),
      blade_columns(is_paddle ? (rows == 3 ? 12 : 8) : 2),
      gum_scale(gumSprayScale(p, profile)),
      p_(p),
      kind_(kind),
      response_(response),
      leaf_size_(leaf_size),
      is_detailed_(isTreeMesh(p)),
      has_own_organ_(!blossoms && hasOwnOrgan(p)),
      is_gum_blossom_(isGumBlossom(p)),
      spray_share_(profile.brush ? 1 : profile.spray ? 0.86 : profile.twigs ? 0.62 : std::min(0.65, p.height / 45)),
      bare_(blossoms ? blossoms->number("bare") : 0),
      leaf_colour_(p.leaf),
      tip_colour_(p.tips),
      organ_random_(p.seed + 4127),
      spray_random_(p.seed + 93133),
      bare_random_(p.seed + 9973) {
  const bool is_native = p.organ == "native" && !blossoms;
  if (blossoms) flowering_.emplace(*blossoms, p);
  const std::string_view host = p.leaf_source == "native" ? p.species : p.leaf_source;
  is_fruit = !has_own_organ_ && isFruitShape(organ);
  has_plumes = is_native && isOne(p.shape, {"rhododendron", "wattle", "firebush", "silk", "brush"});
  is_mixed = has_own_organ_ || (is_native && ((kind.bush && p.shape == "bloom") || is_fruit || isOne(p.shape, {"redbud", "raceme"})));
  has_curved_fans = kind.fan_palm && p.shape == "pleated" && !has_own_organ_;
  is_bloom_ = is_native && p.shape == "bloom";
  is_axillary_ = is_bloom_ && !profile.axillary.empty();
  has_flower_shape_ = !blossoms && isOne(p.shape, {"flame", "magnolia", "floss"});
  has_organ_atlas_ = is_mixed || has_plumes || is_bloom_ || has_flower_shape_ || !profile.axillary.empty() || (blossoms && isFloweringShape(p.shape));
  if (const double mix = autumnMix(p)) autumn_.emplace(p, noise, mix, has_organ_atlas_ && !has_own_organ_);
  is_gum_ = tables::scaffolds(host).has("adultLength") && profile.gumWax && p.leaf_form == "native";
  is_opposite_gum_ = is_gum_ && (host == "Sydney Red Gum" || profile.gumJuvenile.value_or(0) > 0.45);
  has_bank_ = conifer && p.arrangement == "native";
  if (profile.adultLength) adult_gum_length = *profile.adultLength * leaf_size / recipeOf(p.species).leaf_size;
}

void Foliage::blade(const V3& base, V3 dir, V3 side, double size, const V3& cluster, double tint, double half_width, bool is_blossom, int tile) {
  const Recipe& p = p_;
  if (is_blossom && !blossoms && p.organ != "native") return;
  if (bare_ && !is_blossom && bare_random_() < bare_) {
    // Uses up the numbers of the missing leaf, so that its neighbours stay in place.
    random.skip(3);
    return;
  }
  double w = half_width;
  if (has_own_organ_) {
    // The flowers of eucalypts gather at the tips of shoots and face out or up.
    const double chance = is_gum_blossom_ && spray_t_ ? (*spray_t_ > 0.58 ? 1.8 : 0.16) : 1;
    if (organ_random_() < p.organ_density * chance) {
      is_blossom = true;
      w = p.organ == "cone" ? 0.294 : 0.5;
      size *= p.organ_size;
      if (is_gum_blossom_ || p.organ != "flower") {
        // The cones of firs and true cedars stand up on their branches.
        const std::string_view name = p.species;
        const bool is_upright = is_gum_blossom_ || (p.organ == "cone" && ((name.ends_with(" Fir") && !name.starts_with("Douglas")) ||
                                                                          name == "Atlas Cedar" || name == "Deodar Cedar" ||
                                                                          name.starts_with("Cedar of")));
        dir = (dir * (is_gum_blossom_ ? 0.84 : 0.31) + up * (is_upright ? 1 : -1)).normalized();
        side = (side + dir * -side.dot(dir)).normalized();
      }
    }
  }
  if (!is_blossom && profile.juvenile && profile.youth.value_or(0)) {
    dir = (dir + up * (-*profile.youth * 1.38)).normalized();
    size *= 1 + 1.18 * *profile.youth;
  }
  const V3 end = base + dir * (size * 0.58);
  const bool is_twig = conifer && !is_blossom;
  V3 shoot_normal, n;
  if (is_twig) {
    shoot_normal = side.cross(dir).normalized();
    n = (shoot_normal * 0.43 + up * 0.77 + dir * 0.29).normalized();
    // The tufts of one branch are lit together as a round cushion.
    if (conifer->burst) n = (n * 0.45 + (end - cluster).normalized() * 0.5 + up * 0.3).normalized();
  } else {
    n = ((end - cluster).normalized() + up * 0.65 + dir * 0.32).normalized();
  }
  if (profile.turned && !is_blossom) {
    // Large soft leaves face out of the crown. Now and then one turns over and shows its pale side.
    const double facing = (side.y * dir.z - side.z * dir.y) * base.x + (side.x * dir.y - side.y * dir.x) * base.z +
                          (side.z * dir.x - side.x * dir.z) * 0.08 * p.height;
    if ((facing < 0) != (leaves % profile.turned == 2)) side = -side;
  }
  // A flower at the foot of a leaf must not change the shoot.
  Random& rand = is_blossom && blossoms ? flowering_->random : is_blossom && is_axillary_ ? organ_random_ : random;
  const double shade = (0.945 + (rand() * 2 - 1) * (is_twig ? 0.074 : 0.22)) * tint;
  const double ratio = (is_twig ? 0.25 + rand() * 0.23 : rand() * 0.63 + 0.06) * p.variation;
  Colour colour = leaf_colour_.lerp(tip_colour_, ratio);
  for (int c = 0; c < 3; c++)
    colour[c] = has_organ_atlas_ ? shade * (1 + (ratio - 0.3) * 0.45)
                                 : std::min(4.2, colour[c] / std::max(0.012, leaf_colour_[c] * 0.7 + tip_colour_[c] * 0.3)) * shade;
  if (kind_.bush && is_blossom && is_bloom_) {
    // Takes the yellow cast off the pale petals of shrubs.
    colour.g *= 1.04;
    colour.b *= 1.14;
  }
  if (is_twig && !has_organ_atlas_) {
    // The needles of one tree have the same hue, with a trace of the colour of the tips.
    const double mean = 0.2126 * colour.r + 0.7152 * colour.g + 0.0722 * colour.b;
    for (int c = 0; c < 3; c++) colour[c] = mean + (colour[c] - mean) * 0.22;
  }
  const double roll = rand(), curl = (roll * 2 - 1) * 0.12 + 0.085;
  if (blossoms && is_blossom) colour = Colour::grey(tint * (0.94 + 0.12 * roll));

  // Which quarter of the picture: leaves in the first two or in all, flowers in the last two.
  if (tile < 0) tile = leaves % 2;
  int variant = is_mixed || has_plumes || is_axillary_ || blossoms ? (is_blossom ? 2 + tile : leaves % 2) : leaves % 4;
  if (kind_.has_canes) variant = is_blossom ? 2 : leaves % 2;
  if (is_bloom_ && !kind_.bush && !is_axillary_ && !kind_.has_canes) {
    const double chance = profile.bloomScale ? organ_random_() : random();
    const bool is_flower = chance < profile.bloom.value_or(0.7);
    variant = (is_flower ? 2 : 0) + leaves % 2;
    if (is_flower) {
      w = 0.52;
      size *= profile.bloomScale.value_or(1);
    }
  }
  if (p.organ == "native" && has_flower_shape_) {
    // Blossom sits on the outer shoots in the sun.
    const bool is_magnolia = p.shape == "magnolia";
    const bool is_flower = random() < (is_magnolia ? (tint > 1.03 ? 0.23 : 0.035) : tint > 1.02 ? 0.67 : 0.16);
    variant = (is_flower ? 2 : 0) + leaves % 2;
    if (is_flower) size *= is_magnolia ? 1.23 : 0.83;
  }
  if (p.organ == "none") variant %= 2;
  if (is_twig) variant = int(roll * (has_own_organ_ || blossoms || p.organ == "none" ? 2 : is_detailed_ ? 3 : 4));
  if (is_detailed_ && variant == 3) variant = 2;
  if (const NativeLeaf* native = is_blossom ? nullptr : nativeLeaf(p)) {
    const int step = leaves % 10;
    variant = native->leaflets ? 0 : native->is_trinerved ? (step < 4 ? 0 : step < 7 ? 1 : 2) : leaves % 2;
    w = native->width;
  }
  if (gum_scale && !is_blossom) {
    // Always keep the first blade on its own, even in a sparse crown.
    variant = leaves > 0 && spray_random_() < spray_share_ ? 1 : 0;
    if (variant) {
      size *= gum_scale;
      w = spray_width;
    } else if (profile.spray && profile.spray->span) {
      size *= profile.spray->span / *profile.twigs;
    }
  }
  if (profile.sunTile && !is_blossom && variant < 2) {
    const double sun = base.y / p.height + 0.7 * std::hypot(base.x, base.z) / (p.height * p.spread) + 0.3 * (roll - 0.5);
    variant = sun > *profile.sunTile ? 1 : 0;
  }
  if (autumn_ && !is_blossom && !(variant >= 2 && (blossoms || (has_organ_atlas_ && p.organ == "native")))) autumn_->apply(base, roll, shade, colour);

  const uint32_t first = batch.count;
  for (int row = 0; row < blade_rows; row++)
    for (int column = 0; column <= blade_columns; column++) {
      const double y = double(row) / (blade_rows - 1), x = 2.0 * column / blade_columns - 1, wide = std::abs(x);
      V3 at = base + dir * (size * y) + side * (size * w * x);
      if (is_twig) {
        // Both flanks fold around the shoot. The middle of its foot stays on the twig.
        const double lift = w * y * (wide * (0.32 + p.leaf_fold + p.leaf_cup * y) + p.leaf_twist * x);
        at += shoot_normal * (size * (lift - p.leaf_curl * y * y));
      } else if (!is_blossom) {
        const double lift = w * (p.leaf_fold * wide + p.leaf_cup * x * x * (0.5 + y) + p.leaf_twist * x * y) - p.leaf_curl * y * y;
        at += n * (lift * size);
      }
      if (is_paddle) {
        // The rib in the middle keeps its place, while the strips to its sides twist and hang.
        const double wave = std::sin(y * 26 + variant * 1.71 + x * 3);
        at.z += size * w * (0.16 * wave * x * x + x * y * 0.36);
        at.y -= size * (0.14 * std::pow(y, 3) + 0.044 * x * x * y);
      }
      if (!is_twig) at.y += size * (wide * w * (0.21 + 0.1 * y) - y * curl + std::sin(PI * y) * (0.087 + curl * 0.22));
      const V3 normal = n + side * (x * ((is_twig ? 0.29 : 0.41) + p.leaf_fold + p.leaf_cup * y) + p.leaf_twist * y) + dir * ((y - 0.5) * 0.38);
      batch.vertex(at, normal.normalized(), (variant % 2 + 0.5 + x * 0.495) * 0.5, (variant / 2 + 0.005 + y * 0.99) * 0.5, colour);
    }
  const uint32_t columns = uint32_t(blade_columns), stride = columns + 1;
  for (uint32_t row = first; row + stride < batch.count; row += stride)
    for (uint32_t i = row; i < row + columns; i++) batch.quad(i, i + 1, i + stride + 1, i + stride);
  leaves++;
}

void Foliage::bend(double size, const V3& dir, const V3& side, double turn, double fold) {
  Mesh& mesh = batch.mesh;
  const size_t first = batch.count - 3 * size_t(blade_rows);
  const V3 normal = side.cross(dir);
  const double step = size / (blade_rows - 1);
  V3 middle = mesh.position(first + 1);
  for (int row = 0; row < blade_rows; row++) {
    const double t = double(row) / (blade_rows - 1), angle = turn * std::pow(t, 1.35);
    if (row) {
      const double half = turn * std::pow(t - 0.5 / (blade_rows - 1), 1.35);
      middle += dir * (std::cos(half) * step) + normal * (-std::sin(half) * step);
    }
    const V3 across = normal * std::cos(angle) + dir * std::sin(angle);
    for (int column = 0; column < 3; column++) {
      const double e = (column - 1) * width * size, lift = std::abs(e) * fold * (1 - 0.5 * t), k = (1 - column) * fold * 0.8;
      const size_t i = first + 3 * size_t(row) + size_t(column);
      mesh.setPosition(i, middle + side * e + across * lift);
      mesh.setNormal(i, (across + side * k) * (1 / std::sqrt(1 + k * k)));
    }
  }
}

void Foliage::bloom(const V3& base, const V3& dir, const V3& side, double size, double half_width, int tile, double tint,
                    const V3& normal, double cup, double round) {
  // Slightly offsets the yellow cast of warm light on pale petals.
  tint *= 0.76;
  const Colour colour{tint, tint * 1.02, tint * 1.07};
  const uint32_t first = batch.count;
  for (int row = 0; row < rows; row++)
    for (int column = 0; column <= 2; column++) {
      const double y = double(row) / (rows - 1), x = column - 1;
      const double edge = x * x + (rows > 2 ? square(2 * y - 1) : 0);
      V3 n = normal + side * (x * round);
      // A deep cup closes over a berry, so its light turns in both directions.
      if (cup < -0.4) n += dir * ((2 * y - 1) * round);
      batch.vertex(base + dir * (size * y) + side * (size * half_width * x) + normal * (size * cup * edge), n.normalized(),
                   (tile % 2 + 0.5 + x * 0.495) * 0.5, (tile / 2 + 0.005 + y * 0.99) * 0.5, colour);
    }
  // The front must face the way the normal points, or the flower is lit from behind.
  const bool is_front = side.cross(dir).dot(normal) > 0;
  for (uint32_t row = first; row + 3 < batch.count; row += 3)
    for (uint32_t i = row; i < row + 2; i++) {
      if (is_front) batch.quad(i, i + 1, i + 4, i + 3);
      else batch.quad(i + 1, i, i + 3, i + 4);
    }
  leaves++;
}

// Ribs run out from the stalk over a grid in polar form. The tips of the fingers bend on their own.
void Foliage::fan(const V3& base, const V3& dir, const V3& side, double size, double shade, bool is_dry) {
  const Recipe& p = p_;
  const V3 normal = side.cross(dir).normalized();
  const int variant = leaves % (is_detailed_ ? 3 : 4);
  const double tint = 1 + 0.22 * j() * p.variation, fingers = profile.fingers.value_or(21) + variant, split = profile.split.value_or(0.3);
  for (int k = 0; k < fan_rows; k++) {
    const double t = 0.002 + 0.998 * k / (fan_rows - 1);
    for (int i = 0; i <= fan_ribs; i++) {
      const double a = 3.04 * (double(i) / fan_ribs - 0.5), x = std::sin(a), y = std::cos(a), ridge = std::sin(a * fingers);
      const double fold = (is_detailed_ ? 0.043 : 0.024) * ridge * ridge + 0.18 * x * x;
      const double flex = square(std::max(0.0, (t - 1 + split) / split));
      V3 at = base + dir * (size * t * (0.11 + y * 0.76)) + side * (size * t * x * (is_dry ? 0.49 : 0.76)) + normal * (size * t * fold);
      at.y -= size * (t * t * (0.16 + p.droop * 0.28) +
                      flex * (kind_.washingtonia ? 0.167 : kind_.windmill ? 0.045 : 0.073) * (1 + std::sin(19 * a + variant)));
      const V3 n = normal + up * (0.46 * t) + side * (0.33 * x + 0.36 * std::sin(a * 2 * fingers));
      const Colour colour = is_dry ? Colour(1.32, 0.57, 0.42) * (tint * (0.55 + 0.32 * t)) : Colour::grey(shade * tint * (0.67 + t * 0.46));
      batch.vertex(at, n.normalized(), (variant % 2 + 0.5 + 0.495 * t * x) * 0.5, (variant / 2 + 0.18 + 0.758 * t * y) * 0.5, colour);
      if (k && i) {
        const uint32_t q = batch.count - 1, ribs = uint32_t(fan_ribs);
        batch.quad(q - ribs - 2, q - ribs - 1, q, q - 1);
      }
    }
  }
  leaves++;
}

// --- Along a shoot ------------------------------------------------------------

Foliage::Bank Foliage::bank(const Limb& line, const V3& chord, double phase) const {
  const double length = shootLength();
  Bank bank{.chord = chord, .phase = phase};
  bank.flank = chord.cross(std::abs(chord.y) > 0.95 ? V3{0, 0, 1} : up).normalized().turned(chord, 0.37 * std::sin(phase));
  bank.normal = bank.flank.cross(chord);
  const double span = line[0].distanceTo(line.points.back());
  bank.size = std::min(length * (profile.pine ? 1.12 : 1.24), length * 0.86 + span * 0.72) * (0.96 + 0.12 * std::cos(phase));
  return bank;
}

// Some pines carry their needles in brushes at the ends of the twigs. Their shoots turn right around the tip, so that a
// brush looks full from every side.
double Foliage::burst(const Bank& bank, const V3& tangent, int i, double t, V3& dir, V3& side) {
  const double turn = bank.phase + i * 2.39996 + 0.3 * j();
  const double open = t == 1 ? 0.08 * j() : 1.42 - 0.72 * t + 0.42 * j();
  dir = tangent * std::cos(open) + bank.flank * (std::sin(open) * std::cos(turn)) + bank.normal * (std::sin(open) * std::sin(turn));
  // The shoots of this year turn to the light, unless long limp needles pull them down.
  dir.y += 0.3 - 0.75 * p_.droop - 1.25 * conifer->weep;
  dir = dir.normalized();
  side = dir.cross(std::abs(dir.dot(bank.normal)) < 0.9 ? bank.normal : bank.flank).normalized().turned(dir, 1.1 * i + 0.4 * j());
  if (side.z * dir.x < side.x * dir.z) side = -side;  // the lit face of the card stays on top
  return bank.size * (0.8 + 0.12 * t) * (1 + 0.21 * j());
}

// Only single needles spiral around a shoot. The shoots themselves lie to both sides of the bough.
double Foliage::place(const Bank& bank, const Limb& line, size_t k, int i, double t, V3& dir, V3& side) {
  const V3 tangent = (line[k + 1] - line[k]).normalized().lerp(bank.chord, 0.36).normalized();
  if (conifer->burst) return burst(bank, tangent, i, t, dir, side);
  const bool is_pine = profile.pine.has_value(), is_leader = t == 1;
  const double jitter = j();
  const double sign = (i % 2 ? -1 : 1) * (std::cos(bank.phase) < 0 ? -1 : 1);
  const double sweep = is_leader ? jitter * 0.07 : sign * (1.12 - 0.54 * t + 0.32 * jitter);
  const double lift = (is_pine ? 0.39 - 0.55 * p_.droop : 0.31 * t - 0.53 * p_.droop) + j() * (is_pine ? 0.36 : 0.37);
  dir = (tangent + bank.flank * sweep + bank.normal * lift).normalized();
  // A little twist shows the sides of a shoot without turning whole cards over.
  side = dir.cross(bank.normal).normalized().turned(dir, (is_pine ? 0.84 : 0.64) * std::sin(bank.phase + i * 2.4) + (is_pine ? 0.19 : 0.24) * j());
  return bank.size * (is_leader ? 1.06 : 0.83 + 0.11 * t) * (1 + 0.21 * j());
}

void Foliage::spray(const Limb& line, const V3& cluster, double tint, double multiplier, double start, double extent) {
  const Recipe& p = p_;
  const Kind& kind = kind_;
  const bool is_native = p.arrangement == "native";
  const double number = has_native_boughs && (kind.giant || kind.dawn) ? 13
                        : (has_native_boughs && (kind.larch || kind.redwood || kind.bald)) || kind.spruce ? 9
                        : kind.oak ? 19
                                   : 17;
  const int count = int(rounded(p.density / p.leaf_spacing * response_.spacing * number * multiplier * profile.dense * (1 + j() * 0.25)));
  const double phase = random() * 6.28;
  const int group = p.arrangement == "opposite" || (is_native && is_opposite_gum_) ? 2
                    : p.arrangement == "whorled"                                   ? int(p.whorl_size)
                    : is_native && kind.ginkgo && p.shape == "fan"                 ? 4
                                                                                   : 1;
  const bool is_alternate = p.arrangement == "alternate" || (is_native && (kind.willow || is_gum_));
  const V3 tangent = (line.points.back() - line[0]).normalized();
  Bank bank;
  V3 u, v;
  if (has_bank_) {
    bank = this->bank(line, tangent, phase);
  } else if (conifer) {
    u = tangent.cross(std::abs(tangent.y) > 0.95 ? V3{0, 0, 1} : up).normalized();
    v = tangent.cross(u);
  }
  const double local_tint = tint * (1 + j() * (conifer ? 0.09 : 0.21));
  // The needles of some pines stand in tufts at the ends of bare shoots.
  const double first = std::max(start, profile.tipSpray ? 0.86 : has_bank_ && conifer->burst ? 0.5 - 0.35 * conifer->weep : is_gum_ ? 0.18 : 0.045);
  // The leaves of some beeches lie in level plates.
  const bool has_plates = kind.crown && kind.crown->plates;
  double shrub_size = 1;
  if (kind.bush)
    shrub_size = p.species == "Mānuka" ? 2.6 : isOne(p.species, {"Common Heather", "Rosemary", "Aak"}) ? 2.25 : 1.56;
  for (int i = 0; i < count; i++) {
    const double along = group == 1 ? i + random() : (i / group + 0.5) * count / std::ceil(double(count) / group);
    const double t = has_bank_ && i == count - 1 ? 1 : first + (1 - first) * along / count;
    const double s = t * double(line.size() - 1);
    const size_t k = std::min(line.size() - 2, size_t(s));
    const V3 base = line[k].lerp(line[k + 1], s - double(k));
    spray_t_ = t;
    V3 dir, side;
    if (has_bank_) {
      const double size = place(bank, line, k, i, t, dir, side) * extent;
      blade(base, dir, side, size, cluster, local_tint * (0.91 + 0.16 * t), width * conifer->aspect, false);
      continue;
    }
    const double a = group > 1 ? phase + i / group * PI * 0.5 + i % group * 2 * PI / group
                               : (is_alternate ? i * PI : i * 2.39996) + phase + j() * (is_native ? 0.45 : 0.072);
    if (conifer) {
      dir = tangent * (0.6 + 0.23 * j() + 0.45 * t) + u * (std::cos(a) * 0.8) + v * (std::sin(a) * 0.8);
      dir.y -= p.droop * (1 - t * 0.54);
      dir = dir.normalized();
      side = u * -std::sin(a) + v * std::cos(a);
      side = (side + dir * -side.dot(dir)).normalized().turned(dir, j() * 0.79);
      const double size = shootLength() * (1 + j() * 0.14);
      blade(base, dir, side, size, cluster, local_tint, width * conifer->aspect, false);
      continue;
    }
    dir = (V3{std::cos(a), j() * 0.74 + 0.39 - p.droop, std::sin(a)} + tangent * (kind.willow ? 1.15 : 0.47) + up * profile.upright).normalized();
    if (has_plates) dir = V3{dir.x, dir.y * 0.45, dir.z}.normalized();
    side = V3{-std::sin(a), 0, std::cos(a)}.turned(dir, j() * (has_plates ? 0.6 : 0.97));
    if (is_gum_) {
      // Grown gum leaves hang, often with the blade upright. The youngest still lift a little.
      dir.y -= (0.94 + 0.3 * p.droop - 0.34 * t) * (1 - 0.73 * profile.gumJuvenile.value_or(0));
      dir = dir.normalized();
      side = dir.cross(up).normalized().turned(dir, j() * 1.34);
    }
    const double size = adult_gum_length.value_or(p.leaf_size * scale) * profile.lengthScale.value_or(1) * shrub_size *
                        (1 + j() * 0.31) * (kind.spruce || kind.pine ? 1.36 : 1);
    blade(base, dir, side, size, cluster, local_tint);
    // Single flowers share a node with the upper leaves.
    if (is_axillary_ && i % group == 0 && t > 0.46) {
      // Those of the ulmo stand in the sun, on the outside of the crown.
      const bool is_ulmo = profile.axillary == "ulmo";
      const double sun = is_ulmo ? std::min(1.0, 1.7 * std::hypot(base.x, base.z) / (p.height * p.spread) + std::max(0.0, base.y / p.height - 0.75)) : 1;
      if (organ_random_() >= p.organ_density * sun) continue;
      const V3 facing = (profile.axillary == "longstalk" ? dir * 0.27 - up
                         : is_ulmo                       ? dir * 0.5 + V3{base.x, 0, base.z}.normalized() + up * 0.6
                                                         : dir + tangent * 0.68 + up * 0.34)
                            .normalized();
      blade(base, facing, (side + facing * -side.dot(facing)).normalized(), size * p.organ_size * (is_ulmo ? 1.3 : 1), cluster,
            local_tint * (is_ulmo ? 1.9 : 1), 0.5, true);
    }
  }
  spray_t_.reset();
}

void Foliage::plume(const V3& tip, const V3& cluster, double tint) {
  const Recipe& p = p_;
  const int count = int(rounded(p.density * (p.shape == "silk" ? 3 : 5)));
  const double phase = random() * 2 * PI;
  for (int k = 0; k < count; k++) {
    const double a = phase + k * 2.4;
    const V3 dir = (radial(a) + up * (1.15 + 0.6 * j())).normalized();
    blade(tip, dir, radial(a + PI / 2), scale * p.leaf_size * (1.03 + 0.2 * j()), cluster, tint, 0.58, true);
  }
}

void Foliage::flowers(const Limb& line, const V3& cluster, double tint) {
  const Recipe& p = p_;
  const bool is_pendant = p.shape == "raceme";
  const int count = int(rounded(p.density * (is_pendant ? 2 : double(line.size()) * 1.43)));
  for (int i = 0; i < count; i++) {
    const V3 start = line.at((i + random()) / count);
    const double a = random() * 2 * PI;
    const double length = scale * p.leaf_size * (2.1 + 0.56 * j()) * (0.77 + p.droop);
    const int n = is_pendant ? 17 : 6;
    for (int k = 0; k < n; k++) {
      const double t = double(k) / n, az = a + k * 2.4;
      const V3 base = is_pendant ? start + up * (-t * length) + radial(a) * (t * t * length * 0.13) : start;
      const V3 dir = (radial(az) + up * (is_pendant ? -(0.55 + t) : 0.93 * j())).normalized();
      const double size = p.leaf_size * scale * (is_pendant ? 0.55 - 0.23 * t : 0.46) * (1 + 0.19 * j());
      blade(base, dir, radial(az + PI / 2).turned(dir, j() * 0.85), size, cluster, tint, 0.54, true);
    }
  }
}

void Foliage::scales(const Limb& line, double tint) {
  const Recipe& p = p_;
  const int count = int(rounded(p.density * response_.spacing * double(line.size() - 1) * (kind_.puzzle ? 8 : 6)));
  for (int m = 0; m < count; m++) {
    const double t = (m + random()) / count;
    const V3 base = line.at(t), dir = (line.at(std::min(1.0, t + 0.02)) - base).normalized();
    const V3 normal = dir.cross(std::abs(dir.y) > 0.95 ? V3{1, 0, 0} : up).normalized().turned(dir, m * 2.4 + (kind_.puzzle ? 0.042 : 0.15) * j());
    const double size = p.leaf_size * scale * (1.06 + 0.2 * j());
    blade(base, (dir + normal * 0.84).normalized(), dir.cross(normal), size, line[0], tint);
  }
}

void Foliage::rosette(const V3& origin, double tilt, double a) {
  const Recipe& p = p_;
  const int tuft = kind_.crown ? kind_.crown->tuft : 0;
  const bool is_quiver = kind_.quiver, is_cabbage = kind_.cabbage || tuft;
  const int amount = int(rounded(p.density * (tuft ? tuft : is_quiver ? 68 : is_cabbage ? 142 : 172)));
  for (int k = 0; k < amount; k++) {
    const double angle = k * 2.39996 + a, age = double(k) / amount;
    const double polar = (is_quiver ? 1.42 : is_cabbage ? 1.85 : 1.72) * std::sqrt(age) + p.droop * 0.39 + 0.092 * std::sin(7 * angle);
    const bool is_dry = !is_quiver && age > (is_cabbage ? 0.91 : 0.87) && p.habit != "pruned";
    V3 dir = (radial(angle) * std::sin(polar) + up * std::cos(polar) + radial(a) * tilt).normalized();
    if (is_cabbage) dir = (dir + up * (-0.81 * std::pow(age, 1.7))).normalized();
    if (is_dry) dir = (dir + up * (-1.04 - 1.7 * age)).normalized();
    const uint32_t first = batch.count;
    const double size = scale * p.leaf_size * ((is_quiver ? 1.98 : is_cabbage ? 3.51 : 2.15) + 0.42 * j()) *
                        (!is_dry ? 1 : is_cabbage ? 1.11 : 0.8);
    blade(origin, dir, radial(angle + PI / 2), size, origin, 1.29 - 0.63 * k / amount);
    if (!is_dry || has_own_organ_ || p.shape != "sword") continue;
    for (uint32_t b = first; b < batch.count; b++) {
      const V3 c = batch.mesh.colour(b);
      batch.mesh.setColour(b, {c.x * 1.86, c.y * 0.86, c.z * 0.66});
    }
  }
}

}  // namespace treegen
