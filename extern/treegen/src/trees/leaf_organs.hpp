// The upper two quarters of a picture that hold flowers, fruit or cones. Ported from `paintLeaves` in maps.js.
#pragma once
#include "leaf_sprays.hpp"

namespace treegen::leaf {

class Organs {
 public:
  explicit Organs(const Design& design);

  // Whether the plant bears any. Then they take the place of the leaves in the quarters 2 and 3.
  bool areThere() const { return are_there_; }
  bool areChosen() const { return are_chosen_; }  // by somebody, instead of those of the species
  bool areRound() const { return are_round_; }    // fruit and berries, shaded like balls

  Mark draw(const Spot& spot) const;
  // `colour` is that of the leaves there, `foliage` that of all leaves, `tip` that of the flowers. All are sRGB.
  Colour colourOf(const Spot& spot, const Mark& mark, Colour colour, const Colour& foliage, const Colour& tip) const;

 private:
  enum class Kind {
    none, panicle, cone, fruit, gum, mimosa, wattle, firebush, plume, calyx, bell, pincushion, forsythia, sickle,
    pendant, buttonbush, protea, ulmo, longstalk, corolla,
  };
  // How shrubs flower, as far as it changes the picture.
  enum class Bloom { other, bells, lacecap, trumpets, pincushion, forsythia, pendant };
  // Plants whose flowers or fruit look like no other.
  enum class Plant {
    other, elderberry, sumac, gooseberry, surinam_cherry, brittlebush, sickle_bush, dogwood, jungle_geranium, kerda,
    andean_fuchsia, red_trumpet, blushing_bride, king_protea,
  };
  Kind kindOf(int variant, const Design& design) const;

  void drawPanicle(const Spot& spot, Mark& mark) const;
  void drawCone(const Spot& spot, Mark& mark) const;
  void drawFruit(const Spot& spot, Mark& mark) const;
  void drawFruitGroup(const Spot& spot, Mark& mark) const;
  void drawGum(const Spot& spot, Mark& mark) const;
  void drawFirebush(const Spot& spot, Mark& mark) const;
  void drawPlume(const Spot& spot, Mark& mark) const;
  void drawUlmo(const Spot& spot, Mark& mark) const;
  void drawCorolla(const Spot& spot, Mark& mark) const;
  Colour petalColour(const Spot& spot, const Mark& mark, Colour colour, const Colour& foliage, const Colour& tip) const;

  Kind kinds_[4];
  Plant plant_;
  Bloom bloom_;
  Shape shape_;
  bool are_there_, are_chosen_, are_round_;
  bool has_berries_, has_funnel_, is_silk_, is_apple_;
  Colour own_colour_;
  double petals_;  // how many
  int across_ = 0, down_ = 0;  // how many small fruit one card holds, 0 for a single large one
  bool has_bracts_;
};

}  // namespace treegen::leaf
