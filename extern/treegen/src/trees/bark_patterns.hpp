// The patterns that kinds of bark are cut with. One is chosen for a trunk by the names of its bark and species, and
// is then asked about every spot.
#pragma once
#include <algorithm>
#include <initializer_list>

#include "bark.hpp"

namespace treegen {

struct BarkKind {
  std::string_view type, species;
  double groove_scale, groove_depth, seed;

  // How often something repeats around or along a tile. Always a whole number, so that there is no seam, and no more
  // than the noise has room for.
  int period(double n) const { return int(clamp(rounded(n / groove_scale), 2, 255)); }
};

// Fading in and out, for any x.
constexpr double eased(double x) { return smooth(clamp(x)); }
// One on a line and zero at this width from it.
inline double fade(double distance, double width) { return eased(1 - std::abs(distance) / width); }
// The same for lines at every whole number.
inline double fadeWhole(double x, double width) { return fade(x - rounded(x), width); }

// What a pattern cuts out of the trunk, lifts off it, and leaves in another colour.
struct BarkCut {
  double groove = 0, lift = 0, stain = 0, fleck = 0;
};

inline bool isOneOf(std::string_view name, std::initializer_list<std::string_view> names) {
  return std::ranges::find(names, name) != names.end();
}

// How the smooth bark of a gum tree is shed. Scales are whole numbers of patches around and along a tile. Contrast
// controls how far the layers that stay and those that are laid bare differ. The colour of the bark remains the
// pigment of them all.
struct GumSkin {
  std::string_view species, type, style;
  int across, along;
  double contrast, warm, cool;
};
// Null if the species is no such gum, or wears another type of bark.
const GumSkin* gumSkin(std::string_view type, std::string_view species);
BarkPattern gumBark(const GumSkin& skin, const BarkKind& kind, const Noise& noise);  // gum_bark.cpp

// The bark of palms, tree ferns and some evergreens, of trees that shed sheets or flakes, of palms like canes, and of
// everything else. Empty if there is none.
BarkPattern evergreenBark(const BarkKind& kind, const Noise& noise);  // evergreen_bark.cpp
BarkPattern sheetBark(const BarkKind& kind, const Noise& noise);      // sheet_bark.cpp
BarkPattern flakeBark(const BarkKind& kind, const Noise& noise);
BarkPattern caneBark(const BarkKind& kind, const Noise& noise);
BarkPattern woodyBark(const BarkKind& kind, const Noise& noise);      // bark_patterns.cpp

// Whether bark comes off in sheets, those of `sheetBark`.
bool isSheet(std::string_view type, std::string_view species);

// Pores that lie on their side, with tapered ends. One for each cell, clear of its border, so that every mark is whole
// and the picture repeats.
double poreAt(const Noise& noise, double u, double v, int columns, int rows, double density);
// Separate marks scattered over cells: 1 at the middle of a mark and 0 outside of it. A diamond has straight sides
// and pointed ends, others are round.
double markAt(const Noise& noise, double u, double v, int columns, int rows, double density, bool is_diamond = false);

}  // namespace treegen
