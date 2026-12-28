// The flowers and fruit that define a tree: one design per species, drawn with all petals for the shoots that are
// looked at from close by, with few triangles for the rest of the crown, and as a picture for cards. Ported from
// tree-flower-geometry.js and from `flowerColour` in tree-flowers.js.
#pragma once
#include <array>
#include <optional>
#include <string_view>
#include <vector>

#include "../pictures.hpp"
#include "../table.hpp"
#include "blooms.hpp"

namespace treegen {

// Lengths inside of a head are relative to each other. Pairs hold a number for few triangles and one for many.
struct FlowerDesign {
  using Pair = std::array<double, 2>;
  // `head` is how the flowers stand: one, ball, flat, mop, spike or cone. `kind` is what one of them looks like.
  std::string_view head = "one", kind, style, profile = "ball", solid;
  std::string_view colour, tips;  // of the petals, and of the new growth if that is another
  Pair n{1, 1}, stamens{0, 0}, hairs{24, 24};
  double many = 1;  // the larger `n`, if there are two
  std::optional<Pair> sides;
  double f = 0.4, r = 0.3;  // the size of a flower, and how far they stand from the middle
  std::optional<double> stem, stem_width, wide, boss_size, boss_height, notch, core, lean_tip, spin, tilt;
  double pale = 0, face = 0;

  double petals = 5, whorls = 1, cup = 0.3, curl = 0, fold = 0.18, claw_at = 0.35, tube = 0, bore = 0.09,
         boss_at = 0.06;
  double stamen = 0.4, stamen_spread = 0.24, stamen_width = 0.035;
  double frill = 0, around = 5, length = 2, lip = 1, waist = 0.4, throat = 0.6, lobe = 0.75, lobe_cup = 0.15,
         eye_reach = 1;
  double calyx = 0.35, arch = 0.55, rays = 0, hair_cover = 1, hair = 0.05;
  double shade = 0.82, ribs = 0, rib = 0.12, girth = 1;
  double cover = 0.8, rise = 0.3, steps = 12, coarse = 4, berries = 0, sag = 1;
  double from = 0.2, lean = 0.4, taper = 0.35, shrink = 0.35;
  bool has_lobes = true, is_airy = false;

  std::optional<Colour> stalk, eye, boss, anther, filament, marked, tube_colour, sepals, core0, core1;
  std::vector<Colour> shades;  // that neighbours take turns with
};

class FlowerHead {
 public:
  // `design` is what `treeFlower` returns.
  FlowerHead(const Row& design, const Recipe& recipe);

  // A head as long as the card, or as wide if that is more.
  void grow(Sink& sink, const LeafCard& card, bool is_full) const;
  // Fills the two upper quarters of a picture with the same model.
  void paint(Canvas& canvas) const;

  double height() const { return height_; }         // for its longest side
  double halfWidth() const { return half_width_; }

 private:
  void build(Sink& sink, const LeafCard& card, bool is_full) const;
  LeafCard upright(double length, double phase) const;

  FlowerDesign near_, far_;
  Colour petal_, leaf_;
  double seed_, unit_ = 1, height_ = 1, half_width_ = 0.5;
};

}  // namespace treegen
