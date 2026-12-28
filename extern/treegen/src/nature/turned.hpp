// Walls turned around a foot, bracket fungi and the wood that carries them. Ported from nature/turned.js.
//
//   vessel    addVessel    a cup, sponge or acorn cup      brackets   brackets    whole plants, as `Form`: forms
//   deadwood  addDeadwood  a weathered piece of wood                              shelf, sulphur and oyster
//   bracket   addBracket   one bracket                     morelPits  MorelPits   in reliefs.hpp
#pragma once
#include "nature/brush.hpp"

namespace treegen {

// A point of the wall, `[radius, height]` in JavaScript.
struct Turning {
  double radius, height;
};
// (k, a): k runs from 0 at the foot to 1 at the rim.
using Profile = std::function<Turning(double, double)>;
struct VesselStyle {
  int rows = 0, cols = 0;  // the rows are shared by both faces
  int tile = 3;
  std::optional<int> inner_tile{};                             // the same as outside
  std::function<void(V3&, double, double, double)> warp{};     // moves a point: (point, k, a, radius)
  std::function<Colour(double, double, bool)> paint{};         // (k, a, is_inner)
  std::function<V3(const V3&)> place{};  // moves the finished point, for vessels that do not stand upright
};
// A closed wall. The inner face is offset along its normal, so the wall keeps an even thickness and closes with a
// rounded lip instead of two crossing sheets.
void addVessel(Brush& b, const V3& foot, const Profile& profile, double wall, const VesselStyle& style);

struct DeadwoodStyle {
  double broken = 0.1;
  bool is_foot = false;  // stands on the ground, so that only the upper end is torn
  Colour bark = Colour("#7d6a56");
};
// The bark uses the tile of the leaves.
void addDeadwood(Brush& b, const V3& from, const V3& to, double radius, const DeadwoodStyle& style = {});

struct BracketStyle {
  double thick = 0, round = 0.6, wave = 0.03, waves = 7, lift = 0.2, droop = 0.2, neck = 0;
  int rows = 0, cols = 0;
  int top_tile = 3, under_tile = 2;
  std::function<Colour(double, double)> top{}, under{};  // (k, x): from the wood to the margin, and around it
  double tilt = 0, phase = 0;
};
// A domed top and a paler underside that meet in a rounded margin. `round` shapes the outline.
void addBracket(Brush& b, const V3& root, double facing, double size, const BracketStyle& style);

void brackets(Brush& b);

}  // namespace treegen
