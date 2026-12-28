// The quarters of a picture that hold leaves. Ported from `paintLeaves` in maps.js.
#pragma once
#include "leaf_sprays.hpp"

namespace treegen::leaf {

class Blades {
 public:
  // `n` is how many texels wide the whole picture is.
  Blades(const Design& design, int n);
  Mark draw(const Spot& spot) const;

 private:
  // What decides about the outline and the veins in the end.
  enum class Kind { plain, own, fingers, heart, trefoil, palm, needles, leaflets };
  Kind kindOf(int variant) const;

  void drawPlain(const Spot& spot, Mark& mark) const;
  void drawOwn(const Spot& spot, Mark& mark) const;
  void drawSeaGrape(const Spot& spot, Mark& mark) const;
  void drawPaddle(const Spot& spot, Mark& mark) const;
  void drawSucculent(const Spot& spot, Mark& mark) const;
  void drawFern(const Spot& spot, Mark& mark) const;
  void drawPleats(const Spot& spot, Mark& mark) const;
  void drawFan(const Spot& spot, Mark& mark) const;
  void drawSword(const Spot& spot, Mark& mark) const;
  void drawFingers(const Spot& spot, Mark& mark) const;
  void drawHeart(const Spot& spot, Mark& mark) const;
  void drawTrefoil(const Spot& spot, Mark& mark) const;
  void drawPalm(const Spot& spot, Mark& mark) const;
  double palmEdge(const Spot& spot, double angle, double a, double sector) const;
  // Cuts and veins that somebody asked for.
  void finish(const Spot& spot, Mark& mark) const;

  // The finest veins, from 0 on a vein to 1.
  double network(const Spot& spot) const;

  const Design& design_;
  const int n_;
  Kind kinds_[4];
  bool has_own_shape_;  // such as a paddle or a fan
  bool has_pointed_heart_;
  // How the lobes of maples and planes differ: the width of their shoulders, the size of their lobules, how pointed
  // they are, how short those at the foot, and how deep the bays between them.
  struct {
    double shoulder = 0.032, lobule = 0.123, power = 1, cut = 0.28, bay = 1;
  } palm_;
  double finger_width_;
  double split_;  // how deep the tip is split
};

}  // namespace treegen::leaf
