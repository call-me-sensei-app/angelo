// The flowers and fruit of shrubs: cards in front of the leaves, with pictures of their own. Ported from
// plants/shrub-blooms.js.
//
// tables::shrub_styles says how those of a species look. `cm` is the size of one flower, head or raceme, and `count`
// the number on a full plant of the usual height. Everything else describes the drawing or how the cards are arranged.
#pragma once
#include "crowns.hpp"

namespace treegen {

// What a shrub shows, each empty if there is none: `shrubOrgans`. Both only if the plant flowers late.
struct ShrubOrgans {
  Row fruit, flower;
  explicit operator bool() const { return fruit || flower; }
  bool areBoth() const { return fruit && flower; }
};
ShrubOrgans shrubOrgans(const Recipe& recipe);

// Half the width of a card for its length.
double bloomCardWidth(const Row& style);

// Places them on the shoots of one stem: `shrubBloom` and `arrange`. Uses the random numbers of the foliage alone, so
// flowers never move wood.
class ShrubBlooms {
 public:
  explicit ShrubBlooms(Grower& grow);
  explicit operator bool() const { return bool(organs_); }
  // Whether a species flowers on bare wood.
  bool isLeafless() const { return organs_.flower.number("leafless") != 0; }
  // `number` counts the shoots of a fork. The first two only carry what grows along a shoot.
  void grow(const Limb& shoot, int number);

 private:
  void grow(const Row& style, int tile, const Limb& shoot, int number);

  Grower& grow_;
  const Recipe& p_;
  const ShrubOrgans organs_;
  double unit_;             // how large the plant is, compared with others of its species
  double clear_;            // holds the heads at the ends of shoots clear of the last leaves
  std::vector<V3> placed_;  // large heads, which keep their distance
};

}  // namespace treegen
