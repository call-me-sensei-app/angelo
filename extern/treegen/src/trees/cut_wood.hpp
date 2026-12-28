// The end grain of wood that was lopped or broke off: which trees show it, where each end lies in its picture, and the
// picture itself. Ported from cut-wood.js, without the ends of a trunk that somebody saws through.
#pragma once
#include <array>
#include <vector>

#include "../maths.hpp"
#include "../pictures.hpp"

namespace treegen {

// Conditions that leave blunt, open wood.
bool isLopped(std::string_view habit);
// What a recipe can leave open. The picture and the wood are made apart from each other, so both ask.
enum class CutEnds { none, limbs, trunk };
CutEnds cutEnds(const Recipe& recipe);

// A square of the picture. Snow can lie on the ends in some of them. Lengths are shares of the picture.
struct CutTile {
  double x, y, size;
  bool is_trunk, is_level;
};

// Hands out squares to one end after the other, turned at random, so that no two neighbours look the same.
class CutChart {
 public:
  explicit CutChart(const Recipe& recipe);

  struct Place {
    CutTile tile;
    double turn;
    // The spot in the picture at an angle and a share of the radius.
    std::array<double, 2> at(double angle, double share = 1) const;
  };
  Place next(bool is_trunk, bool is_level = false);

 private:
  bool is_snowy_;
  std::vector<CutTile> tiles_;
  Random random_;
  size_t next_;
};

// For a recipe that is `weathered` already and has `cutEnds`.
Maps paintCutWood(const Recipe& recipe);

}  // namespace treegen
