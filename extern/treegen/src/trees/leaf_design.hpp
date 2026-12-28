// How wide a blade is at every height, and where its veins run. Ported from leaf-design.js and from the outlines in
// `paintLeaves` of maps.js.
//
// A picture asks for this at hundreds of thousands of spots. So the words of a recipe are read only once, into a
// `Design`, and what is the same along one half of a blade at one height is worked out only once, as a `Strand`.
#pragma once
#include <cmath>
#include <string_view>

#include "leaves.hpp"

namespace treegen::leaf {

// --- Words ----------------------------------------------------------------------

enum class Shape {
  other, oak, maple, star, round, lance, frond, wattle, compound, needle, pine, scale, palmate, pleated, fern, fan,
  bloom, sword, flame, redbud, floss, raceme, brush, silk, tulip, succulent, paddle, seagrape, apple,
};
enum class Form {
  none, other, hackberry, elm, chestnut, triangle, diamond, pointed, ovate, obovate, mucronate, oblong, lance, strap,
  cordate, notched, rhombic, fiddle, spoon, bilobed, mitten, lobed, mixed,
  // Trees of New Zealand.
  red_beech, hard_beech, mountain_beech, black_beech, celery, toatoa, rewarewa,
};
enum class Margin { native, entire, serrate, twice_serrate, scalloped, spiny, wavy };
enum class Venation { native, pinnate, palmate, parallel, arcuate, marginal, forked };
// Species whose own blade is drawn in a way that no other shares.
enum class Blade {
  none, other, english_oak, cottonwood, orange, sagebrush, silver_birch, river_birch, coconut, royal_palm, wine_palm,
  canary_palm, date_palm, yellowwood, silver_fern, tulip_tree, ginkgo, monkey_puzzle, dragon_tree, joshua_tree,
  cabbage_tree, redbud, lime, golden_chain,
};
enum class Oak { none, rounded, pointed, waisted };
enum class Palm { none, red, sugar, trident, star, broad, silver, fine, hawthorn, rounded };

template <typename T>
struct Word {
  std::string_view text;
  T meaning;
};
template <typename T, size_t n>
T read(const Word<T> (&words)[n], std::string_view text, T otherwise) {
  for (const Word<T>& word : words)
    if (word.text == text) return word.meaning;
  return otherwise;
}

// --- Outline --------------------------------------------------------------------

// How far a margin of this kind reaches in or out, `phase` teeth along the edge: `edgeOffset`.
double edgeOffset(Margin margin, double phase, double depth);

// The width of a blade from its foot to its tip. Most are of this kind.
struct WidthCurve {
  double scale, power, base = 1, slope = 0;
  double cut = 0, cut_power = 1;  // narrows it towards the tip
  // `arch` is sin(PI * f).
  double operator()(double f, double arch) const;
};

// What is left to do for the width once a spot along a strand is known.
enum class Rule {
  fixed, serrated, narrow, gum, toothed, scalloped, pointed_lobes, deep_bays, round_bays, oak, lobed, sagebrush,
  coconut, red_beech,
};

// One half of one leaf at one height.
struct Strand {
  int variant = 0;      // which of the four leaves of the picture
  double side = 0;      // -1 to the left of the midrib, 1 to the right
  double v = 0, f = 0;  // the share of the way up the card, and up the blade without its stalk
  double arch = 0;      // sin(PI * f): from 0 at both ends to 1 in the middle
  double serration = 0;

  // Side veins follow lines along which this stays the same.
  double drift = 0, curve = 0, swing = 0, shift = 0;
  double lateral(double x) const { return f - drift * x - curve * x * x + swing * x + shift; }

  Rule rule = Rule::fixed;
  double width = 0;  // before the rule is applied. With lobes, where there is no bay
  double limit = INFINITY, least = -INFINITY;
  double phase = 0, waves = 0, depth = 0;               // of lobes
  double gain = 1, lift = 0;                            // what becomes of their width
  double point = 1, offset = 0, stretch = 1, apex = 1;  // what somebody changed: tip, margin, taper, apex
};

// One texel of a leaf.
struct Spot {
  const Strand& strand;
  double across;  // from the midrib, from -1 to 1
  double x;       // the same without its sign
  double grain, mottled, speck, mottling;  // noise
  double serration;
  bool is_stem;

  double midrib() const { return std::exp(-x * 66); }  // the vein in the middle
};

// Everything that stays the same all over a picture.
class Design {
 public:
  explicit Design(const Recipe& recipe);

  Strand strandAt(int variant, double side, double v) const;
  double widthAt(const Spot& spot) const;
  // Veins that somebody chose, or that run along the margin: `veinPattern`.
  double veinPattern(const Spot& spot, double width) const;

  const Recipe& recipe;
  const LeafProfile profile;
  const Shape shape;
  const Form form;
  const Blade blade;
  const Oak oak;
  const Palm palm;
  const Margin margin;
  const Venation venation;
  const double ribs, teeth, bend;
  const double petiole;  // 0 if it has the usual length

 private:
  void layVeins(Strand& s) const;
  void shapeEdge(Strand& s) const;
  void shapeLobes(Strand& s) const;
  bool shapeBlade(Strand& s) const;
  bool shapeForm(Strand& s) const;
  bool shapeNative(Strand& s) const;
  void shapeUsual(Strand& s) const;
  void shapeBays(Strand& s) const;
  void finishEdge(Strand& s) const;

  const WidthCurve* own_curve_;  // of the species, if there is one
  bool is_firm_;                 // that curve is kept by lance-shaped leaves too
  bool is_old_oak_;              // an oak without lobes of its own
  double acuminate_;             // the share of the blade that is drawn out to a point
};

}  // namespace treegen::leaf
