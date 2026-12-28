// The organs that wild flowers are built from: smooth stalks, curved leaves and petals, bodies of revolution.
// Ported from plants/wild-organs.js.
#pragma once
#include <functional>
#include <span>

#include "plants/directions.hpp"
#include "plants/surfaces.hpp"

namespace treegen {

// Changes the colour of a surface. `t` runs from its base to its tip. `x` is the place across it: from -1 to 1 on a
// strip, sideways on a plate and once around a lathe. `y` is the place along a plate, or the number of a side.
using Shade = std::function<void(Colour&, double t, double x, double y)>;

// Half the width of a blade, from its base at 0 to its tip at 1.
using Profile = double (*)(double t);
Profile profileOf(std::string_view name);

// A leaf plane that bends down. It leaves `base` at `pitch` above the plane across `axis` and falls by `droop`.
class LeafPlane {
 public:
  LeafPlane(const V3& base, const V3& direction, const V3& axis, double length, double pitch, double droop,
            double roll = 0);
  V3 operator()(double x, double y, double lift = 0) const;

 private:
  V3 base_, direction_, axis_, across_;
  double pitch_, droop_, bend_, cos_roll_, sin_roll_;
};

struct StalkStyle {
  int sides = 5, steps = 0;  // no steps: as many as it has points for
  std::optional<Colour> end{};
};

struct StripStyle {
  V3 axis = up;
  int panel = 0;
  std::string_view shape = "lance";
  double pitch = 0.5, droop = 0.6, roll = 0;
  int rows = 7, cols = 2;
  double fold = 0.16, ripple = 0, notch = 0, fringe = 0, teeth = 0;
  int lobes = 0;
  double depth = 0.6, sweep = 0.6;  // of the lobes
  double thick = 0;                 // succulent
  std::optional<Colour> edge{};
  Shade shade{};
};

struct PlateStyle {
  V3 axis = up;
  int panel = 0;
  double pitch = 0.2, droop = 0.5, roll = 0;
  int rings = 3;
  double cup = 0.12, nerve = 0, width = 1, teeth = 0, wave = 0;
  bool is_palmate = false;
  Shade shade{};
};

struct LatheStyle {
  int sides = 8, panel = 1;
  Shade shade{};
};

// Half an outline, from the notch behind the stalk round to the tip. `nerve` is one along a rib.
struct OutlinePoint {
  double x, y, nerve;
};

// A distance along the axis and the radius there.
struct Turned {
  double y, radius;
};

// Lengths are metres on a plant of its usual height, and `scale` makes them those of the recipe.
class Organs {
 public:
  Organs(Sink& sink, const Recipe& recipe, double scale, double line);

  struct Corner {
    V3 position;
    Colour colour;
    double u, v;
  };
  // Rows of corners that `sample(t, u, row, column)` gives.
  void grid(int rows, int cols, int panel, auto&& sample) {
    for (int j = 0; j <= rows; j++)
      for (int i = 0; i <= cols; i++) {
        vertex(sample(double(j) / rows, double(i) / cols, j, i), panel);
        if (i && j) draw_.stitch(draw_.sink().count - 1, uint32_t(cols));
      }
  }
  // One smooth tube. Its rings are shared, so that bends and joints look like one stem. Returns its end.
  V3 curve(std::vector<V3> points, double from, double to, const Colour& colour, const StalkStyle& style = {});
  // Blades like straps, lances and spoons, also with lobes.
  void strip(const V3& base, const V3& direction, double length, double width, const Colour& colour,
             const StripStyle& style);
  // Any outline that can be seen from the stalk: hearts, arrows and hands.
  void plate(const V3& base, const V3& direction, double length, std::span<const OutlinePoint> outline,
             const Colour& colour, const PlateStyle& style);
  // Returns the end of its axis.
  V3 lathe(const V3& base, const V3& axis, std::span<const Turned> rows, const Colour& colour,
           const LatheStyle& style = {});
  V3 lathe(const V3& base, const V3& axis, std::initializer_list<Turned> rows, const Colour& colour,
           const LatheStyle& style = {}) {
    return lathe(base, axis, std::span(rows.begin(), rows.size()), colour, style);
  }
  void ball(const V3& centre, const V3& axis, double width, double height, const Colour& colour, int sides = 6,
            int rows = 4, int panel = 1);

 private:
  void vertex(const Corner& corner, int panel);

  Recipe recipe_;
  Surfaces draw_;
  double line_;  // the least radius of a stalk
};

}  // namespace treegen
