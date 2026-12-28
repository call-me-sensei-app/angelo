// The pictures of leaves, with a different one in every quarter. If a tree flowers or bears fruit, that fills the two
// upper ones. Ported from `paintLeaves` and `bladeContours` in maps.js.
#include "../bands.hpp"
#include "flower_heads.hpp"
#include "leaf_blades.hpp"
#include "leaf_marks.hpp"
#include "leaf_organs.hpp"
#include "pictures.hpp"

namespace treegen {

namespace leaf {

namespace {

using std::abs, std::sin, std::sqrt;

class Painter {
 public:
  Painter(Canvas& canvas, const Design& design, const Organs& organs, const Colour& tint, const Colour& tip)
      : canvas_(canvas),
        design_(design),
        recipe_(design.recipe),
        blades_(design, canvas.n),
        organs_(organs),
        tint_(tint),
        tip_(tip),
        season_(autumnMix(design.recipe)),
        roughness_(design.recipe.leaf_roughness.value_or(0.55)),
        has_calm_leaves_((organs.areThere() || !design.profile.axillary.empty()) && !organs.areChosen()),
        marks_(readMarks(design.profile.marks)),
        is_paddle_(design.shape == Shape::paddle),
        foot_(is_paddle_ ? (2.0 / canvas.n - 0.021) / 0.958 : 0),
        is_glossy_(design.recipe.species == "Black Chokeberry" || design.recipe.species == "Black Cherry") {
    if (!design.profile.dry.empty()) dry_ = Colour(design.profile.dry).toSrgb();
  }

  void paint(int first_row, int last_row) {
    const int n = canvas_.n, half = n / 2;
    const Noise noise(recipe_.seed + 13);
    Noise::Rows specks(noise, n, {151, 167}), patches(noise, n, {25, 28}), mottling(noise, n, {64, 51});
    Random random(recipe_.seed);
    size_t texel = size_t(first_row) * size_t(n);
    random.skip(texel);
    for (int j = first_row; j < last_row; j++) {
      specks.setRow(j);
      patches.setRow(j);
      mottling.setRow(j);
      const double along = ((j % half + 0.5) / half - 0.021) / 0.958;
      for (int column = 0; column < 2; column++) {
        const int variant = column + (j < half ? 0 : 2);
        const Strand strands[] = {design_.strandAt(variant, -1, along), design_.strandAt(variant, 0, along),
                                  design_.strandAt(variant, 1, along)};
        const double shift = shiftAt(variant, along);
        for (int k = column * half; k < (column + 1) * half; k++, texel++) {
          const double grain = random() - 0.5, place = (k - column * half + 0.5) / half;
          const double across = 2 * place - 1 + shift, x = abs(across), speck = specks[k];
          const Strand& strand = strands[across < 0 ? 0 : across > 0 ? 2 : 1];
          const Spot spot{.strand = strand,
                          .across = across,
                          .x = x,
                          .grain = grain,
                          .mottled = patches[k],
                          .speck = speck,
                          .mottling = mottling[k],
                          .serration = strand.serration + 0.014 * (speck - 0.5),
                          .is_stem = x < (design_.petiole ? 0.022 : 0.029) && along >= 0 && along < 0.49};
          // Air along all edges keeps the neighbours in the picture out of sight, however small it gets.
          const bool is_edge = place < 2.0 / n || place > 1 - 2.0 / n || along <= foot_ || along >= 1;
          write(texel, spot, is_edge);
        }
      }
    }
  }

 private:
  // How far the midrib bends aside.
  double shiftAt(int variant, double v) const {
    const double bend =
        design_.bend * (variant % 2 ? 1 : -1) * (design_.profile.gumBlade && variant % 2 == 0 ? 0.39 : 1);
    return sin(v * PI) * (0.035 * sin(v * 4 + variant * 3) + bend);
  }

  void write(size_t texel, const Spot& p, bool is_edge);
  // The green of leaves as they are young and as they turn.
  Colour leafColour(Colour colour, const Spot& p, double vein, double tone, double mottle) const;

  Canvas& canvas_;
  const Design& design_;
  const Recipe& recipe_;
  const Blades blades_;
  const Organs& organs_;
  const Colour tint_, tip_;  // sRGB
  const double season_, roughness_;
  const bool has_calm_leaves_;  // the colour of tips is kept for flowers
  const Marks marks_;
  const bool is_paddle_;
  const double foot_;  // where the picture of a leaf begins. The stalk of a paddle stops one texel short of its petiole
  const bool is_glossy_;
  std::optional<Colour> dry_;  // of a dead pinna
};

void Painter::write(size_t texel, const Spot& p, bool is_edge) {
  const LeafProfile& leaf = design_.profile;
  const Strand& s = p.strand;
  const double f = s.f, x = p.x;
  const bool is_organ = organs_.areThere() && s.variant > 1;
  Mark mark = is_organ ? organs_.draw(p) : blades_.draw(p);
  Marking marking;
  if (is_organ) {
    mark.width = design_.widthAt(p);
  } else if (marks_ != Marks::none) {
    marking = markLeaf(marks_, p, mark.width, mark.is_leaf);
    mark.is_leaf = marking.is_leaf;
  }
  const double freckles =
      smooth(clamp((0.47 * p.mottled + 0.38 * p.mottling + 0.15 * p.speck - 0.69) * 12)) * recipe_.spots;
  const double vein = mark.vein * recipe_.veins;
  const double mottle =
      0.136 * (p.mottled - 0.5) + 0.092 * (p.mottling - 0.5) + 0.053 * (p.speck - 0.5) + 0.048 * p.grain;
  const double rim = clamp((x - mark.width + 0.065) * 14) * 0.08;
  double tone = clamp(mark.tone + 0.36 * s.v + 0.24 * vein + 0.07 * s.variant + 0.43 * mottle + rim);
  if (has_calm_leaves_) tone = is_organ ? 0.96 + 0.04 * tone : 0.055 * tone;

  float height =
      float(0.093 * (1 - x) + 0.059 * vein + 0.165 * mottle - 0.031 * freckles + 0.01 * sin(45 * x + f * 15));
  double value = 0.82 + 0.18 * f + mottle + 0.226 * vein - 0.25 * freckles;
  double rough = roughness_ - 0.12 * vein + 0.12 * p.grain + 0.15 * freckles;
  Colour colour = tint_.lerp(tip_, tone);
  if (is_organ) {
    mark.vein = vein;
    colour = organs_.colourOf(p, mark, colour, tint_, tip_);
    if (organs_.areRound()) {
      const double radius = clamp(std::hypot(p.across, (f - 0.54) * 2.19)), bulge = sqrt(1 - radius * radius);
      value *= 0.42 + 0.58 * bulge;
      height = float(height + 0.5 * bulge);
      rough = 0.44 + 0.07 * p.grain;
    }
  } else {
    // The olive stalk of a paddle fades into the midrib of the blade.
    if (is_paddle_) colour = colour.lerp({0.56, 0.58, 0.29}, clamp((0.075 - x) * 40) * clamp(1.35 - 5 * s.v));
    if (leaf.marble) {
      const double islands = smooth(clamp((0.55 * p.mottled + 0.45 * p.mottling - 0.43) * 7)) * clamp(1 - 1.2 * vein);
      colour = colour.lerp(tip_ * 1.12, leaf.marble * islands);
    }
    if (leaf.gumWax) {
      const double wax = leaf.gumWax * (0.57 + 0.37 * p.mottled + 0.11 * s.variant);
      rough += 0.17 * wax;
      colour = colour.lerp({0.53, 0.64, 0.68}, wax);
    }
    colour = leafColour(colour, p, vein, tone, mottle);
    if (marks_ != Marks::none) colour = colour.lerp(marking.tint, marking.amount) * marking.light;
  }
  if (is_glossy_) rough *= 0.63;
  colour = colour.lerp({0.47, 0.25, 0.106}, freckles * 0.84);
  // The third quarter of some tree ferns holds a dead, brown pinna.
  if (dry_ && s.variant == 2) colour = *dry_ * (0.8 + 0.4 * tone);
  colour *= 255 * value;

  const size_t i = texel * 4;
  for (int c = 0; c < 3; c++) canvas_.albedo[i + size_t(c)] = toByte(colour[c]);
  canvas_.albedo[i + 3] = mark.is_leaf && !is_edge ? toByte(255 * mark.cover) : 0;
  canvas_.orm[i] = toByte((0.81 + 0.18 * f - 0.19 * freckles) * 255);
  canvas_.orm[i + 1] = toByte(rough * 255);
  canvas_.orm[i + 3] = 255;
  canvas_.height[texel] = height;
}

Colour Painter::leafColour(Colour colour, const Spot& p, double vein, double tone, double mottle) const {
  if (const double youth = design_.profile.youth.value_or(0)) {
    const auto& flush = design_.profile.flush;
    colour = flush ? colour.lerp({(*flush)[0], (*flush)[1], (*flush)[2]}, youth)
                   : colour.lerp({0.67, 0.71, 0.13}, youth * 0.56);
  }
  if (season_) {
    // Colour breaks out unevenly between the veins.
    const double age = smooth(clamp(0.61 + mottle * 9 + (p.strand.f - 0.65) * 0.67 + 0.38 * p.x - 1.65 * vein));
    const double light = 0.93 + 0.17 * tone + mottle;
    const Colour turned(parchment[0] * light * (0.91 + 0.12 * age), parchment[1] * light * (1.19 - 0.46 * age),
                        parchment[2] * light * (1.19 - 0.61 * age));
    colour = colour.lerp(turned, season_);
  }
  return colour;
}

}  // namespace

}  // namespace leaf

// `paintLeaves` in maps.js.
static void paintBlades(Canvas& canvas, const Recipe& p) {
  const leaf::Design design(p);
  const leaf::Organs organs(design);
  const Colour tint = Colour(p.leaf).toSrgb(), tip = Colour(p.tips).toSrgb();
  const bool is_conifer = design.profile.conifer() != nullptr;
  if (is_conifer) {
    paintConifer(canvas, p, design.profile, tint, tip, organs.areThere() ? 2 : isTreeMesh(p) ? 3 : 4);
    if (!organs.areThere()) return;
  }
  inBands(is_conifer ? canvas.n / 2 : 0, canvas.n,
          [&](int from, int to) { leaf::Painter(canvas, design, organs, tint, tip).paint(from, to); });
  if (design.profile.adultLength || design.profile.twigs) paintGumSpray(canvas, p, design.profile);
}

void paintTreeLeaves(Canvas& canvas, const Recipe& p) {
  paintBlades(canvas, p);
  const LeafProfile profile = leafProfile(p);
  if (profile.sprig) paintSprigs(canvas, p, *profile.sprig);
  // The two upper quarters.
  paintShrubBlooms(canvas, p);
  if (const Row* flower = treeFlower(p)) FlowerHead(*flower, p).paint(canvas);
  canvas.has_fruit_patch = !isTreeMesh(p) && treeFruit(p);
}

std::array<Contour, 3> bladeContours(const Recipe& p, int rows) {
  constexpr int n = 128, side = n / 2;
  Canvas canvas(n);
  paintBlades(canvas, p);
  std::array<Contour, 3> contours;
  for (int tile = 0; tile < 3; tile++)
    for (int j = 0; j <= rows; j++) {
      // The rows above and below count too, so that sharp lobes fit in.
      double left = side / 2 - 1, right = side / 2 + 1;
      const int last = std::min(side, int(std::ceil(double(j + 1) * side / rows)));
      for (int y = std::max(0, int(std::floor(double(j - 1) * side / rows))); y < last; y++)
        for (int x = 0; x < side; x++)
          if (canvas.albedo[4 * (size_t(y + tile / 2 * side) * n + size_t(tile % 2 * side + x)) + 3]) {
            left = std::min(left, x - 2.0);
            right = std::max(right, x + 3.0);
          }
      contours[size_t(tile)].push_back({std::max(-1.0, left * 2 / side - 1), std::min(1.0, right * 2 / side - 1)});
    }
  return contours;
}

}  // namespace treegen
