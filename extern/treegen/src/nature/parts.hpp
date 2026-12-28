// Petals, leaves, hairs and flowers that many small plants share. Ported from nature/parts.js, and `compound` from
// nature/edible.js.
//
//   sheet     addSheet     a petal or leaf along an arc     fan       addFan       a lobed blade that fans out
//   hair      addHair      a ribbon                         funnel    addFunnel    a bindweed
//   stamens   addStamens   a tuft inside of a flower        floret    addFloret    a small star in one piece
//   flower    addFlower    whorls of sheets                 speck     addSpeck     the cheapest flower
//   compound  addCompound  a leaf of leaflets               mound     addMound     a domed carpet
//   cover     Cover        spreads shoots over a mound
// The arguments keep their order: brush, place, axis or direction, sizes, colour, style.
#pragma once
#include "nature/brush.hpp"

namespace treegen {

// The part of a direction that stands off an axis.
inline V3 awayFrom(const V3& axis, const V3& direction) {
  return (direction + axis * -direction.dot(axis)).normalized();
}

// A petal or leaf that bends along an arc of a circle. The tilt runs from the axis: 0 stands along it, PI / 2 lies flat
// and more than that hangs back down.
struct SheetStyle {
  V3 axis = upward;
  double from = 0.9;           // the tilt at the base
  std::optional<double> to{};  // and at the tip. Usually 0.4 more
  double widest = 0.55, narrow = 0.2, tip = 0.6, cup = 0.2, fold = 0;
  double back = 0, corner = 1.4;  // sweeps the corners of the base behind the stalk, for hearts and arrows
  double wave = 0, waves = 3;     // with a wave it draws one more number, after that for the colour
  double tooth = 0, bite = 4;
  std::function<double(double)> lobes{};  // (s): the width as a share
  double twist = 0, curve = 0;
  int tile = 1, cols = 4;
  std::optional<int> rows{};  // 10 from close by, 7 otherwise
  std::array<double, 2> light{0.8, 1.06};
  std::optional<double> rib{};                                   // 0.16 for leaves, which are tile 1
  std::function<Colour(double, double, const Colour&)> paint{};  // (t, x, colour)
  std::function<double(double, double)> relief{};                // (t, x): a height as a share of the width
};
// A point of the sheet: x runs from -1 to 1 across it and t from 0 to 1 along it. Mind the order.
using Sheet = std::function<V3(double x, double t)>;
Sheet addSheet(Brush& b, const V3& at, const V3& direction, double length, double width, const Colour& colour,
               const SheetStyle& style = {});
inline Sheet addSheet(Brush& b, const V3& at, double angle, double length, double width, const Colour& colour,
                      const SheetStyle& style = {}) {
  return addSheet(b, at, polar(angle), length, width, colour, style);
}

// One narrow ribbon of a few triangles for hairs, filaments and needles.
struct HairStyle {
  int rows = 2;
  double tilt = 0, taper = 0.9;
  int tile = 0;
};
void addHair(Brush& b, const Brush::Path& path, double width, const Colour& colour, const HairStyle& style = {});
// Straight, or rising between its ends like the half of a wave.
inline void addHairBetween(Brush& b, const V3& from, const V3& to, double width, const Colour& colour,
                           const HairStyle& style = {}, double rise = 0) {
  addHair(b, [&](double t) { return from.lerp(to, t) + upward * (rise * std::sin(PI * t)); }, width, colour, style);
}

struct StamenStyle {
  std::optional<Colour> anther{};  // the same as the filaments
  double spread = 0.9;
  std::optional<double> width{};  // 0.05 of the radius
  double inner = 0.2;
};
void addStamens(Brush& b, const V3& at, const V3& axis, int count, double radius, double height, const Colour& colour,
                const StamenStyle& style = {});

// A ring of petals. Whorls run from the outside in.
struct Whorl {
  int count;
  double from, to;       // the tilt at the base and at the tip
  double length, width;  // as shares of the radius
  std::optional<Colour> colour{};
};
struct FlowerStyle {
  V3 axis = upward;
  double tip = 0.6, cup = 0.3;
  int sepals = 0;
  double sepal = 0.18;             // the width of a sepal
  std::optional<Colour> calyx{};   // the colour of the plant
  double stalk = 0.12;
  std::optional<double> turn{};    // `turnBy`, the phase of the plant
  std::function<void(SheetStyle&)> petal{};  // `petal: { ... }`: changes whatever it likes in the style of a petal
};
void addFlower(Brush& b, const V3& at, double radius, const Colour& colour, const std::vector<Whorl>& whorls,
               const FlowerStyle& style = {});

struct FunnelStyle {
  std::optional<Colour> throat{}, star{};  // both the same as the rest
  int folds = 5;
};
void addFunnel(Brush& b, const V3& at, const V3& axis, double length, double radius, const Colour& colour,
               const FunnelStyle& style = {});

// An open star or saucer in one piece. It stays cheap in spikes of flowers.
struct FloretStyle {
  int points = 5;
  double cup = 0.3;
  std::optional<Colour> heart{};  // the same as the rest
  double depth = 0.45, angle = 0;
};
void addFloret(Brush& b, const V3& at, const V3& axis, double radius, const Colour& colour,
               const FloretStyle& style = {});

struct SpeckStyle {
  double angle = 0;
  std::optional<Colour> heart{};  // a darker tone of the rest
};
void addSpeck(Brush& b, const V3& at, const V3& axis, double radius, const Colour& colour,
              const SpeckStyle& style = {});

struct FanStyle {
  int lobes = 5;
  double depth = 0.35;
  double teeth = 3;
  double tooth = 0.06, span = 2.6, tilt = 1.25, droop = 0.25, pleat = 0.05;
  int rows = 5;
  double basal = 0.62;
  std::array<double, 2> light{0.82, 1.05};
  double round = 0.7;
  std::optional<int> seg{};  // columns in a lobe: 8 from close by, 6 otherwise
};
void addFan(Brush& b, const V3& at, double angle, double radius, const Colour& colour, const FanStyle& style = {});

struct MoundStyle {
  double bumps = 0.07;
  int rows = 12, cols = 30;
  double edge = 0.05;
};
// Its surface at an angle and a radius from 0 to 1.
using Mound = std::function<V3(double angle, double q)>;
Mound addMound(Brush& b, double radius, double height, const Colour& colour, const MoundStyle& style = {});

// Radii that cover a mound evenly. A plain spiral is even from above and leaves the steep rim bare, so the shoots are
// spaced by the area of the slope instead.
class Cover {
 public:
  Cover(double count, double radius, double height);
  double operator()(double i) const;  // the radius of shoot i, from 0 to 1

 private:
  static constexpr int steps = 64;
  double count_;
  std::array<double, steps + 1> area_{};
};

// Compound leaves share one toothed leaflet. Those at the sides sit lower down the stalk and the one at the end is the
// largest.
struct CompoundStyle {
  double rise = 0.5, apart = 0;
  bool is_palmate = false;
  double wide = 0.31, droop = 0.75;
  std::optional<Colour> pale{};  // the veins
  double tip = 0.85, tooth = 0.2;
  int rows = 8, cols = 4;  // from close by 12 and 4 in any case
};
void addCompound(Brush& b, const V3& from, double angle, double size, int pairs, const Colour& colour,
                 const CompoundStyle& style = {});

}  // namespace treegen
