#include "canopy.hpp"

#include <algorithm>
#include <array>

#include "../plants/surfaces.hpp"
#include "blooms.hpp"
#include "conifer.hpp"
#include "flower_heads.hpp"
#include "leaf_sprig.hpp"
#include "native_leaf.hpp"
#include "pictures.hpp"
#include "shrub_blooms.hpp"

namespace treegen {

namespace {

constexpr uint32_t fine_triangles = 14000;  // the first sprigs get more corners

bool isOne(std::string_view word, std::initializer_list<std::string_view> list) {
  return std::ranges::find(list, word) != list.end();
}

// --- Leaves as models ---------------------------------------------------------

// One blade, folded and twisted, with the outline that is painted on its picture, teeth and all.
void modelBlade(Batch& batch, const LeafCard& card, const Contour& outline, const LeafProfile& profile, const Recipe& p) {
  const int rows = int(outline.size()) - 1, cols = 6;
  const bool is_stiff = isOne(p.shape, {"sword", "succulent", "scale"});
  const double fold = is_stiff ? 0.52 : p.shape == "frond" ? 0.38 : 0.22;
  const double curve = profile.bend.value_or(0) * (card.tile % 2 ? 1 : -1);
  for (int j = 0; j <= rows; j++) {
    const double t = double(j) / rows;
    const auto [left, right] = outline[size_t(j)];
    const double middle = -std::sin(PI * t) * (curve + 0.035 * std::sin(t * 4 + card.tile * 3));
    const double arch = -p.leaf_curl * t * t + std::sin(t * PI) * (is_stiff ? 0.028 : 0.085 + 0.032 * std::sin(card.phase));
    for (int k = 0; k <= cols; k++) {
      const double x = k * 2.0 / cols - 1, u = middle + std::abs(x) * ((x < 0 ? left : right) - middle), edge = u - middle;
      const double lift = (fold + p.leaf_fold) * std::abs(edge) + p.leaf_cup * edge * edge + p.leaf_twist * edge * t +
                          edge * ((t - 0.4) * 0.32 * std::cos(card.phase) + 0.048 * std::sin(17 * t + card.phase)) +
                          profile.wave * edge * std::abs(edge) * std::sin(22 * t + card.phase + (x < 0 ? 1.6 : 0));
      const double pleat = 0.014 * std::sin(t * profile.ribs.value_or(9) * PI * 2 - std::abs(edge) * 7) * edge * edge;
      const V3 at = card.base + card.dir * (t * card.length) + card.side * (card.width * u) + card.axis * (card.length * arch + card.width * (lift + pleat));
      batch.vertex(at, card.axis, (card.tile % 2 + 0.5 + 0.495 * u) * 0.5, ((card.tile >> 1) + 0.005 + 0.99 * t) * 0.5, card.tint);
      if (k && j) {
        const uint32_t q = batch.count - 1;
        batch.quad(q - cols - 2, q - cols - 1, q, q - 1);
      }
    }
  }
}

// Leaflets that all start at the end of the stalk.
void modelFingers(Surfaces& brush, const LeafProfile& profile, const LeafCard& card) {
  const int count = int(profile.fingers.value_or(3));
  const double length = card.length;
  const V3 joint = card.base + card.dir * (0.26 * length);
  brush.tube(card.base, joint, 0.011 * length, 0.006 * length, card.green);
  for (int k = 0; k < count; k++) {
    const double f = double(k) / (count - 1) * 2 - 1, angle = f * (count == 3 ? 1.04 : 1.36);
    const V3 ray = card.dir * std::cos(angle) + card.side * std::sin(angle);
    brush.blade(joint, card.axis, ray, length * (0.72 - 0.22 * f * f), length * 0.48 / std::sqrt(count) * 0.65 * profile.fingerWidth.value_or(1),
                0.085 * length * std::sin(k + card.phase), length * 0.058, card.green, {.flare = 0.23, .ripple = 0.045, .phase = k + card.phase});
  }
}

// Leaflets in pairs along a stalk, needles, or twigs with scales.
void modelSpray(Surfaces& brush, const Recipe& p, const LeafProfile& profile, const LeafCard& card) {
  const auto& [base, dir, side, axis, len, width, tint, green, tile, phase, is_organ] = card;
  const bool has_scales = profile.scales, is_conifer = p.shape == "needle" || p.shape == "pine", is_fern = p.shape == "fern";
  const int tuft = int(profile.tuft.value_or(1));
  const bool is_dense = is_conifer && !has_scales && tuft == 1;
  const int pairs = is_dense ? int(rounded(*profile.pairs * 1.36)) : int(profile.pairs.value_or(profile.rows.value_or(7) - 2));
  const bool is_flat = isOne(p.species, {"English Yew", "Dawn Redwood", "Bald Cypress", "Coast Redwood", "Siberian Fir", "Douglas Fir"});
  const bool has_terminal = profile.terminal.value_or(false), has_bud = p.shape == "pine" || p.species.ends_with("Spruce") || p.species == "Douglas Fir";
  const double end = profile.bifoliate ? 0.35 : is_conifer ? 0.92 : has_terminal ? 0.68 : 0.81;
  const Colour twig = has_bud ? green.lerp(Colour("#7b492a"), 0.75) : green;
  const V3 tip = base + dir * (end * len);
  brush.tube(base, tip, len * (is_conifer ? 0.016 : 0.009), 0.004 * len, twig);
  if (has_bud) {
    // Scales overlap on the bud between the last needles.
    brush.bead(tip, dir, 0.026 * len, 0.048 * len, twig);
    for (int j = 0; j < 7; j++)
      brush.blade(tip + dir * (len * (j * 0.006 - 0.05)), side.turned(dir, j * 2.4), dir, 0.065 * len, 0.016 * len, 0.027 * len, 0.009 * len, twig, {.rows = 4, .cols = 2});
  }
  if (has_terminal) {
    BladeStyle style;
    if (profile.tooth.value_or(0) && profile.terminalTeeth.value_or(0)) {
      style.rows = 24;
      style.teeth = *profile.terminalTeeth;
    }
    brush.blade(tip, axis, dir, 0.31 * len, 0.085 * len, 0.018 * len, 0.025 * len, green, style);
  }
  const bool has_blade = !profile.blade.empty(), has_teeth = profile.tooth.value_or(0) && has_blade;
  const double stagger = has_blade ? profile.stagger.value_or(0) * 0.5 * (end - 0.128) / std::max(1, pairs - 1) : 0.009;
  for (int i = 0; i < pairs; i++)
    for (const int sign : {-1, 1}) {
      const double f = pairs == 1 ? 0.4 : double(i) / (pairs - 1), t = (pairs == 1 ? 0.34 : 0.115 + (end - 0.128) * f) + stagger * sign;
      const V3 root = base + dir * (t * len);
      const double span = width * (1 - 0.32 * f * f) * (0.92 + 0.05 * std::sin(i * 33 + phase));
      V3 radial = side * sign;
      if (is_conifer && !has_scales) {
        if (!is_flat) radial = radial.turned(dir, i * 2.4 + phase);
        for (int j = 0; j < tuft; j++) {
          const double a = 2 * PI * j / tuft + phase + i, reach = span * (1 + 0.19 * std::sin(a) * (tuft > 1));
          const V3 ray = radial.turned(dir, (tuft > 1 ? 0.49 : 0.1) * std::cos(a));
          const double rise = std::min((1 - t) * len, len * *profile.rise * (1 + 0.32 * std::cos(a)));
          V3 needle = ray * reach + dir * rise;
          if (p.species == "Mexican Weeping Pine") needle += up * (-len * 0.32);
          brush.blade(root, is_flat ? axis : dir.cross(ray).normalized(), needle.normalized(), needle.length(),
                      len * (is_flat ? 0.012 : is_dense ? 0.013 : 0.0095), len * 0.021 * std::sin(a), len * 0.018,
                      green * (0.87 + 0.31 * f + 0.13 * std::sin(a * 43)), {.shape = 0.27, .fold = 0.52, .rows = 4, .cols = 2});
        }
        continue;
      }
      const V3 step = radial * span + dir * (len * profile.rise.value_or(is_fern ? 0.083 : 0.145) * (1 - 0.55 * f));
      const double length = step.length();
      const V3 ray = step.normalized();
      const int pinnae = int(profile.pinnae.value_or(0));
      if (pinnae || has_scales) {
        brush.tube(root, root + ray * length, len * (has_scales ? 0.018 : 0.0045), len * 0.003, green, 4);
        const int number = pinnae ? pinnae : 7;
        const V3 across = axis.cross(ray);
        for (int j = 0; j < number; j++)
          for (const int face : {-1, 1}) {
            const double q = double(j) / number, l = (has_scales ? 0.145 : 0.24 / std::pow(pairs, 0.68)) * len * (1 - 0.4 * q * q);
            const V3 outward = (across * face + ray * (has_scales ? 1.8 : 0.62 + 0.1 * std::sin(j + phase))).normalized();
            brush.blade(root + ray * (q * length), axis, outward, l, length * (has_scales ? 0.047 : 0.37 / number), l * 0.12 * std::sin(j + phase), 0.08 * l,
                        green, {.shape = has_scales ? 0.98 : 0.5, .rows = 3, .cols = 2});
          }
        continue;
      }
      const double half = profile.bifoliate ? 0.246 * len : is_fern ? len * 0.35 / pairs : std::min(0.103 * len, len * profile.leafletWidth.value_or(0.32) / pairs);
      brush.blade(root, axis, ray, length, half, span * 0.14 * std::sin(i + phase), 0.08 * span, green,
                  {.teeth = has_teeth ? 8.0 : 0.0, .shape = is_fern ? 0.52 : 0.72, .ripple = is_fern ? 0.13 : 0.046, .rows = has_teeth ? 24 : is_fern ? 6 : 9, .cols = 4, .phase = double(i)});
    }
}

// A whole compound leaf or leafy twig, laid out as in its picture: `growSprig` in forest-leaves.js.
void modelSprig(Batch& batch, Surfaces& brush, const Sprig& sprig, const LeafCard& card, bool is_fine) {
  const auto& [base, dir, side, axis, len, width, tint, green, tile, phase, is_organ] = card;
  const double whorl = sprig.whorl, read = sprig.teeth ? 1 : 0.9;
  const int rows = is_fine ? sprig.rows : sprig.coarse, cols = is_fine ? 4 : 2;
  if (sprig.form != "single")
    brush.tube(base, base + dir * (len * sprig.twig_end), len * sprig.twig_width, len * sprig.twig_width * 0.55,
               Colour(sprig.twig.empty() ? "#a8b860" : sprig.twig) * tint, is_fine ? 5 : 3);
  const std::vector<SprigLeaf> leaves = sprigLeaves(sprig, tile);
  for (int k = 0; k < int(leaves.size()); k++) {
    const SprigLeaf& leaf = leaves[size_t(k)];
    const double s = std::sin(leaf.angle), c = std::cos(leaf.angle), size = leaf.length * len;
    const V3 outward = side * std::cos(leaf.roll) + axis * std::sin(leaf.roll), ray = (dir * c + outward * s).normalized();
    V3 normal = axis * (1 - whorl) + dir * whorl;
    normal = (normal + ray * -normal.dot(ray)).normalized();
    const V3 across = ray.cross(normal), foot = base + dir * (leaf.y * len);
    for (int j = 0; j <= rows; j++) {
      // Closer rows round off the tip.
      const double q = double(j) / rows, t = 0.35 * q + 0.65 * std::sin(PI / 2 * q);
      const double along = clamp(t, 0.004, 0.985) * leaf.length;  // stays inside of the picture
      const double edge = std::max(leaf.half * sprigWidth(sprig, t) * (sprig.teeth ? 1.03 : 1), t < 0.5 ? 0.0045 : 0.0008);
      const double middle = leaf.bend(k, t);
      for (int i = 0; i <= cols; i++) {
        const double x = 2.0 * i / cols - 1, f = std::abs(x), flat = x * edge;
        const double ripple = is_fine ? 0.5 * sprig.wave * f * f * std::sin(2 * PI * sprig.waves * t + (x < 0 ? -1 : 1) * 1.3 + k) : 0;
        const double lift = size * (sprig.arch * std::sin(PI * t) - sprig.curl * t * t) + len * edge * (sprig.fold * f + ripple);
        const V3 at = foot + ray * (size * t) + across * ((flat + middle) * len) + normal * lift;
        const double u = middle + flat * read, right = along * s + u * c, high = leaf.y + along * c - u * s;
        batch.vertex(at, normal, (tile % 2 + 0.5 + 0.495 * clamp(right / sprig.width, -1, 1)) * 0.5,
                     ((tile >> 1) + 0.005 + 0.99 * clamp(high)) * 0.5, tint);
        if (i && j) {
          const uint32_t b = batch.count - 1, wide = uint32_t(cols);
          batch.quad(b - wide - 2, b - wide - 1, b, b - 1);
        }
      }
    }
  }
}

// --- Which leaves -------------------------------------------------------------

class Canopy {
 public:
  Canopy(const Recipe& p, Foliage& crown);
  void grow();

 private:
  V3 point(size_t corner) const { return cards_.position(corner); }
  int tileAt(size_t leaf) const {
    const size_t corner = leaf * stride_ + 1;
    return int(std::floor(cards_.uvs[2 * corner] * 2) + 2 * std::floor(cards_.uvs[2 * corner + 1] * 2));
  }
  bool isOrgan(int tile) const { return is_mixed_ && tile == 2; }
  LeafCard card(size_t leaf) const;
  void model(size_t leaf, bool is_closest);
  void select(size_t leaf, bool is_organ) {
    selected_[leaf] = true;
    if (is_organ && is_fruit_) selected_[leaf + 1] = true;
  }
  const ConiferShoot& shoot(int tile) {
    auto& shoot = shoots_[size_t(tile)];
    if (!shoot) shoot = coniferShoot(p_, profile_, tile);
    return *shoot;
  }

  static constexpr size_t root_ = 1;  // the middle of the foot of a card

  const Recipe& p_;
  Foliage& crown_;
  const Mesh& cards_;
  const LeafProfile& profile_;
  Recipe organ_recipe_, brush_recipe_;
  bool is_fruit_, is_mixed_;
  const bool has_painted_flowers_;  // heads of a shrub are put together from cards, so they stay whole
  double season_;
  const NativeLeaf* native_;
  std::optional<FlowerHead> head_;  // if its flowers have a design of their own
  Batch models_;
  Surfaces brush_;
  std::vector<char> selected_;
  size_t stride_, tip_;  // corners of a card, and the middle of its end
  std::array<std::optional<ConiferShoot>, 4> shoots_;
  std::optional<std::array<Contour, 3>> contours_;
  std::array<double, 2> costs_{NAN, NAN};  // triangles of the last leaf and the last flower
};

Canopy::Canopy(const Recipe& p, Foliage& crown)
    : p_(p), crown_(crown), cards_(crown.batch.mesh), profile_(crown.profile), organ_recipe_(p), has_painted_flowers_(shrubOrgans(p)), season_(autumnMix(p)), native_(nativeLeaf(p)), brush_(models_, brush_recipe_), selected_(size_t(crown.leaves)), stride_(crown.cornersPerLeaf()), tip_(stride_ - 2) {
  brush_recipe_.height = 1;
  brush_recipe_.species = p.species;
  if (crown.blossoms) head_.emplace(*crown.blossoms, p);
  const std::string_view form = organShape(p);
  const bool is_own = !crown.blossoms && hasOwnOrgan(p);
  if (is_own) {
    organ_recipe_.shape = form;
    organ_recipe_.tips = p.organ_colour;
  } else if (form == "bloom" && !profile_.axillary.empty()) {
    organ_recipe_.shape = profile_.axillary;
  }
  is_fruit_ = !crown.blossoms && !is_own && isFruitShape(form);
  is_mixed_ = crown.blossoms || is_own || is_fruit_ || isFloweringShape(form);
}

LeafCard Canopy::card(size_t leaf) const {
  const size_t first = leaf * stride_;
  LeafCard card;
  card.base = point(first + root_);
  const V3 run = point(first + tip_) - card.base;
  card.length = run.length();
  card.dir = run.normalized();
  const V3 across = point(first + 2) - point(first);
  card.width = across.length() * 0.5;
  card.axis = across.cross(card.dir).normalized();
  card.side = card.dir.cross(card.axis);
  card.tile = tileAt(leaf);
  card.is_organ = isOrgan(card.tile);
  const V3 tint = cards_.colour(first + root_);
  card.tint = {tint.x, tint.y, tint.z};
  card.green = Colour(p_.leaf);
  // The needles in the pictures mix with the colour of the tips as sRGB.
  if (profile_.conifer()) card.green = card.green.toSrgb().lerp(Colour(p_.tips).toSrgb(), 0.26).toLinear();
  else if (!is_mixed_) card.green = card.green.lerp(Colour(p_.tips), 0.29);
  if (season_ && !card.is_organ) card.green = atlasColour(card.green, season_);
  card.green *= card.tint;
  card.phase = double(leaf) * 2.39996;
  return card;
}

void Canopy::model(size_t leaf, bool is_closest) {
  const LeafCard card = this->card(leaf);
  const uint32_t before = models_.triangles;
  if (card.is_organ && head_) {
    head_->grow(models_, card, true);
  } else if (card.is_organ) {
    growBloom(brush_, organ_recipe_, card);
  } else if (native_ && native_->leaflets) {
    addCompoundLeaf(brush_, *native_, card.base, card.dir, card.side, card.length, card.green, card.tint);
  } else if (native_) {
    addFoldedLeaf(models_, card.base, card.dir, card.side, card.length, card.width, card.tint, card.tile);
    brush_.tube(card.base, card.base + card.dir * (card.length * native_->petiole), card.length * 0.009, card.length * 0.006, card.green, 5);
  } else if (profile_.sprig) {
    modelSprig(models_, brush_, *profile_.sprig, card, is_closest || models_.triangles < fine_triangles);
  } else if (profile_.conifer()) {
    meshConifer(brush_, shoot(card.tile), {card.base, card.dir, card.side, card.axis, card.length, card.green});
  } else if (profile_.pairs.value_or(0) || profile_.scales) {
    modelSpray(brush_, p_, profile_, card);
  } else if (profile_.fingers.value_or(0) || p_.shape == "raceme") {
    modelFingers(brush_, profile_, card);
  } else {
    if (!contours_) contours_ = bladeContours(p_, 16);
    modelBlade(models_, card, (*contours_)[size_t(card.tile)], profile_, p_);
    const bool has_red_stalk = isOne(p_.species, {"Silver Birch", "Red Maple", "Snow Gum", "Red Mangrove"});
    const double stalk = profile_.petiole.value_or(0) ? *profile_.petiole + 0.035 : 0.115;
    brush_.tube(card.base, card.base + card.dir * (card.length * stalk), card.length * 0.008, card.length * 0.005,
                has_red_stalk ? card.green.lerp(Colour("#a74a31"), 0.7) : card.green, 5);
  }
  costs_[card.is_organ] = models_.triangles - before;
  select(leaf, card.is_organ);
}

void Canopy::grow() {
  const size_t count = size_t(crown_.leaves);
  const V3 view = V3{0.31, 0.42, 1}.normalized();
  // The best leaf and the best flower to look at from a little above.
  struct Best {
    size_t leaf;
    double score;
  };
  std::array<std::optional<Best>, 2> best;
  std::vector<size_t> candidates, organs;
  for (size_t i = 0; i < count; i++) {
    const size_t first = i * stride_;
    const int tile = tileAt(i);
    if (crown_.gum_scale && tile == 1) continue;  // A whole shoot must not turn into one giant blade.
    if (has_painted_flowers_ && tile > 1) continue;
    const bool is_organ = isOrgan(tile);
    const V3 base = point(first + root_), run = point(first + tip_) - base, normal = (point(first + 2) - point(first)).cross(run).normalized();
    const double bonus = native_ && native_->is_trinerved && tile == 2 ? p_.height : 0;
    const double score = bonus + base.dot(view) + 0.55 * run.dot(view) + run.length() * 0.84 * std::abs(normal.dot(view));
    if (!best[is_organ] || score > best[is_organ]->score) best[is_organ] = {i, score};
    if (!profile_.keepGrid) candidates.push_back(i);
    if (is_organ) organs.push_back(i);
    if (is_organ && is_fruit_) i++;  // two crossed cards are one fruit
  }
  // First their neighbours, then the outer tips in all directions.
  std::vector<V3> centres;
  for (const auto& chosen : best)
    if (chosen) {
      model(chosen->leaf, true);
      centres.push_back(point(chosen->leaf * stride_ + 1));
    }
  const V3 origin{0, p_.height * 0.63, 0};
  const double range = square(p_.leaf_size * p_.height * 0.24);
  std::vector<float> distance(count);
  for (const size_t i : candidates) {
    const V3 at = point(i * stride_ + 1);
    double near = (at - centres[0]).lengthSq();
    if (centres.size() > 1) near = std::min(near, (at - centres[1]).lengthSq());
    distance[i] = float(near < range ? near : range + p_.height * p_.height / (1 + (at - origin).lengthSq()));
  }
  std::ranges::stable_sort(candidates, {}, [&](size_t i) { return distance[i]; });
  for (const size_t i : candidates) {
    if (selected_[i]) continue;
    const int tile = tileAt(i);
    const bool is_shoot = profile_.conifer() && !isOrgan(tile);
    const double cost = is_shoot ? shoot(tile).triangles() : costs_[isOrgan(tile)];
    if (models_.triangles + cost > profile_.refine) {
      // Shoots differ, so a smaller one may still fit.
      if (profile_.conifer()) continue;
      break;
    }
    model(i, false);
  }
  // All other flowers and fruit become simple models, but not without end if somebody asked for very many.
  std::erase_if(organs, [&](size_t i) { return selected_[i] != 0; });
  if (hasOwnOrgan(p_) && !crown_.blossoms && organs.size() > 256) organs.resize(256);
  for (const size_t i : organs) select(i, true);

  // Closes the gaps that the cards leave behind.
  auto& index = crown_.batch.mesh.index;
  const size_t step = index.size() / count;
  size_t end = 0;
  for (size_t i = 0; i < count; i++) {
    if (selected_[i]) continue;
    std::copy_n(index.begin() + ptrdiff_t(i * step), step, index.begin() + ptrdiff_t(end));
    end += step;
  }
  index.resize(end);
  // The cards of simple flowers are read before the crown grows.
  std::vector<LeafCard> simple;
  for (const size_t i : organs) simple.push_back(card(i));
  models_.mesh.computeNormals();
  const uint32_t first = crown_.batch.count;
  crown_.batch.mesh.append(models_.mesh);
  crown_.batch.count = first + models_.count;
  if (!simple.empty()) appendBlossoms(crown_.batch, organ_recipe_, head_ ? &*head_ : nullptr, simple);
}

}  // namespace

void modelOuterLeaves(const Recipe& recipe, Foliage& crown) {
  // The fans of palms and the torn leaves of the traveller's tree are curved already.
  if (crown.leaves && !crown.has_curved_fans && !crown.is_paddle) Canopy(recipe, crown).grow();
}

}  // namespace treegen
