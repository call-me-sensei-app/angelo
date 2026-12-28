// The pieces that small plants are made of: stalks, berries and blades. Ported from plants/surfaces.js.
#pragma once
#include "mesh.hpp"
#include "recipe.hpp"

namespace treegen {

inline const V3 up{0, 1, 0};

// Directions around an axis, so that florets on the side open away from their stalk: `frame`.
class Frame {
 public:
  explicit Frame(const V3& axis);
  V3 operator()(double angle) const { return u_ * std::cos(angle) + v_ * std::sin(angle); }

 private:
  V3 u_, v_;
};

struct BladeStyle {
  int panel = 0;  // of the picture: 0 leaf, 1 petal, 2 marked petal, 3 pollen and fruit
  double notch = 0, teeth = 0, serration = 0, shape = 0.72, fold = 0.18, flare = 0, ripple = 0;
  int rows = 8, cols = 4;
  double phase = 0, torsion = 0;
  std::optional<Colour> tip_colour{}, margin{};
};

// Lengths are shares of the height of the plant.
class Surfaces {
 public:
  Surfaces(Sink& sink, const Recipe& recipe);

  void vertex(const V3& position, int panel, double u, double v, const Colour& colour);
  // Joins the last corner with those before it and in the row of `width` below.
  void stitch(uint32_t corner, uint32_t width) {
    sink_.quad(corner - width - 2, corner - width - 1, corner, corner - 1);
  }

  void tube(const V3& from, const V3& to, double radius, double tip, const Colour& colour, int sides = 6);
  void bead(const V3& centre, const V3& axis, double width, double height, const Colour& colour, int sides = 7,
            int rows = 4, std::string_view fruit = {});
  // A folded ribbon along a curved midrib.
  void blade(const V3& base, const V3& axis, const V3& direction, double length, double width, double rise,
             double arch, const Colour& colour, const BladeStyle& style = {});
  // A flat ribbon through some points, for spikelets, awns and silky hairs.
  void strip(std::span<const V3> points, std::span<const double> widths, const V3& across, const Colour& colour);
  void strip(std::initializer_list<V3> points, std::initializer_list<double> widths, const V3& across,
             const Colour& colour) {
    strip(std::span(points.begin(), points.size()), std::span(widths.begin(), widths.size()), across, colour);
  }
  // One pinnatifid sheet whose lobes sweep towards the tip.
  void compassLeaf(const V3& base, const V3& direction, double length, double width, double inclination,
                   const Colour& colour);
  // A single sheet that radiates from its stalk, with a notch along the back.
  void fanLeaf(const V3& origin, const V3& forward, const Colour& colour);

  Sink& sink() { return sink_; }

 private:
  Sink& sink_;
  const Recipe& recipe_;
  double leaf_share_;  // how much of the leaf panel is used along its length
};

}  // namespace treegen
