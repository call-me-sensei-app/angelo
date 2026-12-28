// What the leaves and needle shoots of a tree look like: shared by its growth, its pictures and its close-up
// leaves. Ported from foliage.js, pine.js, spruce.js, branchlet.js, designer.js and autumn.js.
#pragma once
#include <array>
#include <optional>
#include <string_view>

#include "maths.hpp"
#include "recipe.hpp"
#include "table.hpp"

namespace treegen {

// --- Conifers -----------------------------------------------------------------

// A shoot of a conifer fills one card. Lengths are metres.
struct Shoot {
  double length;  // of the stem
  double scale;   // the same as a share of the usual `leaf_size` of the species
  double aspect;  // half the width of a card for its length
  bool burst = false;  // needles crowd in brushes at the ends of twigs
  double weep = 0;     // how limp the needles or cords hang
};

struct SpruceShoot : Shoot {
  double min, max;  // length of the needles in millimetres
  double sweep;     // how far side shoots lift
  double depth;     // how needles spread around the axis
};

struct PineShoot : Shoot {
  double needle;
  bool is_foxtail = false;  // slim brushes along a twig, as the two bristlecones have
};

// How the cords of a few conifers of New Zealand part: `giantBranchlets` in giants-models.js.
struct CordPlan {
  bool burst = false;
  double weep = 0;
  std::string_view plan;  // cord, fern or nothing
  double angle = 0, fingers = 0, tilt = 0, gap = 0;
  bool square = false;  // every second pair of scales turns to the faces
};

// All other conifers.
struct Branchlet : Shoot {
  std::string_view layout;  // awl, lance, ranks, whorl, spur, fir, larch, coastal, opposite, alternate, sequoia, fan...
  double size, width;       // length and half the width of a blade
  int forks;                // side shoots
  CordPlan cords{};
};

// The length of one shoot in this tree.
inline double shootLength(double height, double leaf_size, const Shoot& kind) {
  return std::min(0.14 * height, leaf_size * kind.scale);
}

// --- Outline and veins --------------------------------------------------------

// The lobes of a pinna of a tree fern.
struct Pinnule {
  double half, depth, lobes, tip, round;
};

// A flat, two-ranked spray of small blades: `sprig` in giants.js.
struct Spray {
  std::string_view style = "ranks", twig;
  double span = 0;  // the length that it is drawn at, in blades. 0 is that of `twigs`
  int forks = 7;
  double angle = 0.95, gap = 0.62, turn = 0.95, rise = 0.12, thick = 1;
  bool opposite = false;
};

// One card that carries a whole compound leaf, a tuft or a leafy twig: `leafSpray` in forest.js. Lengths are shares of
// the card.
struct Sprig {
  std::string_view form, twig;
  int pairs = 0, count = 0, rows = 10, coarse = 5;
  double width = 0, first = 0, last = 0, length = 0.98, half = 0, angle = 0, hub = 0;
  double belly = 1, round = 0.75, stalk = 0.08;
  double ribs = 9, teeth = 0, tooth = 0.1, veins = 1, midrib = 1;
  double twig_end = 0.7, twig_width = 0.008;
  double wave = 0, waves = 4, whorl = 0, fold = 0.16, arch = 0.07, curl = 0.1;
};

// The design of a leaf, with the names of the JavaScript version. What is missing there is missing here.
struct LeafProfile {
  using Number = std::optional<double>;
  std::string_view form, oak, palm, axillary, marks;
  std::string_view blade;  // the species whose outline is drawn
  Number width, pairs, pinnae, curve, ribs, teeth, bend, slender, terminalWidth, rise, tuft, leafletWidth, fingers,
      fingerWidth, petiolule, tooth, rows, firstPair, lastPair, depth, lobes, bloom, stagger, petiole, split,
      acuminate, bracts, secondary, sweep, spread, terminalTeeth, lengthScale, joints, bloomScale, cleft, twigs;
  std::optional<bool> terminal;
  bool divided = false, bifoliate = false, arcuate = false, compound = false, serrated = false, scales = false,
       finePinnules = false, jointed = false, alternatePinnules = false, pointedHeart = false, basalRibs = false,
       threeLobed = false, circular = false, obovate = false, tipSpray = false, blunt = false, juvenile = false,
       pointed = false, lobed = false, deepSinus = false, equalPairs = false, lobedPinnae = false, rounded = false,
       largeUpperPair = false, waist = false, butterfly = false, wedge = false, gumBlade = false,
       angled = false, needled = false, brush = false;
  std::optional<std::array<double, 3>> flush;  // the colour of young leaves
  Number adultLength;                          // of the leaves of a eucalypt, in metres
  Number gumJuvenile;                          // from 0 for grown to 1 for young leaves of one
  double gumWax = 0;
  double marble = 0;  // pale islands between the veins
  double thin = 1;    // needles
  double upright = 0;  // how much the leaves on a shoot point up
  double dense = 1;    // how many there are on a shoot
  int turned = 0;      // leaves face out of the crown, but one in so many shows its pale side
  Number sunTile;      // from this height on leaves take the second picture
  double wave = 0;     // of the margins of modelled leaves
  double refine = 64000;  // how many triangles modelled leaves may take
  bool keepGrid = false;  // leaves that are never modelled
  std::string_view dry;  // the colour of a dead pinna of a tree fern
  std::optional<Pinnule> pinnule;
  std::optional<Spray> spray;
  std::optional<Sprig> sprig;
  Number youth;
  std::optional<SpruceShoot> spruce;
  std::optional<PineShoot> pine;
  std::optional<Branchlet> branchlet;

  // The kind of shoot of a conifer, or nothing.
  const Shoot* conifer() const {
    if (spruce) return &*spruce;
    if (pine) return &*pine;
    return branchlet ? &*branchlet : nullptr;
  }
};

LeafProfile leafProfile(const Recipe& recipe);  // `foliageProfile`
inline constexpr double spray_width = 0.42;
double gumSprayScale(const Recipe& recipe, const LeafProfile& profile);

// Flowers, fruit or cones that somebody chose instead of those of the species.
inline bool hasOwnOrgan(const Recipe& recipe) { return recipe.organ == "flower" || recipe.organ == "fruit" || recipe.organ == "cone"; }
// The flowers of a tree that have a design of their own, or nothing: `treeFlower` in tree-flowers.js.
const Row* treeFlower(const Recipe& recipe);
// The fruit of a tree that are too large, or in the wrong place, for the cards of its crown, or nothing: `treeFruit` in
// plants/tree-fruit.js. Trees that are young, bare or cut have none.
const Row* treeFruit(const Recipe& recipe);
// The shape that decides which flowers and fruit a tree bears: `organShape`.
std::string_view organShape(const Recipe& recipe);
// A eucalypt with flowers: `gumBlossom`.
bool isGumBlossom(const Recipe& recipe);

// --- Autumn -------------------------------------------------------------------

// How much of the green has moved from the picture into the colours of the corners, from 0 to 1. A green picture
// cannot be turned into amber by multiplying it.
double autumnMix(const Recipe& recipe);
inline constexpr std::array<double, 3> parchment{0.94, 0.88, 0.69};  // what is left in the picture
Colour atlasColour(const Colour& green, double mix);

}  // namespace treegen
