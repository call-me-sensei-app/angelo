// Seaweeds, and the ruffled sheets that lettuce corals share with them. Ported from nature/sheets.js.
//
//   ruffle        addRuffle      a thin sheet that fans out of a narrow holdfast
//   bladderwrack  bladderwrack   a whole plant, as `Form`
//   giantKelp     giantKelp      a whole plant, as `Form`
#pragma once
#include "nature/brush.hpp"

namespace treegen {

struct RuffleStyle {
  double spread = 1.2, rise = 1, curl = 0.4, fold = 0.2, waves = 3, seed = 0;
  int tile = 1;
  int rows = 0, cols = 0;
  std::function<Colour(double, double, double)> paint{};  // (t, x, wave)
};
void addRuffle(Brush& b, const V3& root, double angle, double size, const RuffleStyle& style);

void bladderwrack(Brush& b);
void giantKelp(Brush& b);

}  // namespace treegen
