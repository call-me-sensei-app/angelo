// Spines, ribbed stems, fleshy leaves and flowers of cacti, succulents, orchids and other tropical plants. Ported from
// nature/organs.js.
//
//   needle    addNeedle     a spine                     pulp       addPulp       a solid fleshy leaf, returns its tip
//   strand    addStrand     a hair or thread            lamina     addLamina     a broad leaf with a midrib
//   pleated   addPleated    a stem with ribs            clefts     addClefts     a deeply divided leaf
//   areoles   visitAreoles  places along those ribs     heart      heartOutline  the margin of a heart, for lamina
//   spines    addSpines     a star of spines on one     heartAxis  heartAxis     where its rows meet the midrib
//   corolla   addCorolla    a smooth open flower        petiole    addPetiole    a leaf stalk, returns its path
//   trumpet   addTrumpet    a tubular flower
//   ray       addRay        a blade that knows its pitch (ray in jungle.js and bower.js)
#pragma once
#include "nature/brush.hpp"

namespace treegen {

// A spine is a single tapered ribbon, so a dense coat stays inexpensive. `across` is the way it is wide.
void addNeedle(Brush& b, const V3& at, const V3& direction, double length, double width, const Colour& colour,
               std::optional<V3> across = {});

// A soft hair or thin curling thread.
struct StrandStyle {
  int rows = 3;
  V3 side = upward;  // the way it is wide
};
void addStrand(Brush& b, const Brush::Path& path, double width, const Colour& colour, const StrandStyle& style = {});

struct PleatStyle {
  int ribs = 0;
  double depth = 0.2;
  int rows = 24;  // half as many again from close by
  std::optional<Colour> ridge{};  // the same as the rest
  double tint = 0.3;
  std::function<Colour(double, const Colour&)> tone{};  // (t, colour)
};
// A point on the crest of a rib and the middle of the stem beside it.
struct Crest {
  V3 place, centre;
};
// Returns the lines of the crests, so that spines grow exactly on the ribs.
std::vector<std::vector<Crest>> addPleated(Brush& b, const Brush::Path& path, const Brush::Radius& radius,
                                           const Colour& colour, const PleatStyle& style);

// Where spines sit on a rib: `{ pt, out, along, side, t, k, j }`.
struct Areole {
  V3 place, out, along, side;
  double t;
  int k, j;  // which rib, and which one on it
};
// Evenly spaced along the crests.
void visitAreoles(const std::vector<std::vector<Crest>>& lines, int tiers,
                  const std::function<void(const Areole&)>& visit, double from = 0.03, double to = 0.985);

// A star of radial spines around one areole, each leaning out of the stem.
struct SpineStyle {
  double lean = 0.5, spin = 0.4;
};
void addSpines(Brush& b, const Areole& areole, int count, double length, double width, const Colour& colour,
               const SpineStyle& style = {});

// Petals of an even colour that meet in a tinted throat and have a rounded, notched or pointed end.
struct CorollaStyle {
  V3 axis = upward;
  int petals = 5, layers = 1;
  double cup = 0.3, width = 0.42;
  double round = 5, waist = 0.62;
  std::optional<Colour> throat{};  // a darker tone of the rest
  double curl = 0.12;
  int rows = 6, cols = 4;
  double fold = 0.12, inner = 0.62, start = 0.02, ruffle = 0;
  double square = 0, dome = 0;  // keeps small petals blunt, lifts the inner whorls
  double bowl = 0;              // bends a petal out at its base and then upright
  std::optional<double> spin{};  // the phase of the plant
  std::optional<Colour> eye{};   // a bead in the middle
};
void addCorolla(Brush& b, const V3& at, double radius, const Colour& colour, const CorollaStyle& style = {});

// A tube that opens into short lobes and joins its stalk at a point.
struct TrumpetStyle {
  double flare = 1.6;
  int lobes = 5;
  double sag = 0;
  int rows = 6, cols = 10;
  double cut = 0.5;
  std::optional<Colour> tip{};  // the same as the rest
  double waist = 0.62;
};
void addTrumpet(Brush& b, const V3& at, const V3& direction, double length, double radius, const Colour& colour,
                const TrumpetStyle& style = {});

// A solid fleshy leaf. The closed section has a flat face and a rounded back.
struct PulpStyle {
  V3 face = upward;
  std::function<double(double)> shape{};  // (y): the width as a share. Without it a blunt oval
  double neck = 0.14, bend = 0, keel = 0.4;
  std::optional<int> rows{}, cols{};  // 12 and 12 from close by, 7 and 8 otherwise
  int tile = 3;
  double arc = 0;
  std::function<Colour(double, double, const Colour&, double)> paint{};  // (y, x, colour, s), s > 0 on the face
  std::function<double(double, double)> wave{};                          // (y, x): a height as a share of the width
};
V3 addPulp(Brush& b, const V3& at, const V3& direction, double length, double width, double thickness,
           const Colour& colour, const PulpStyle& style = {});

// A point of the margin, in lengths of the leaf from its stalk. In JavaScript [forward, sideways].
struct Rim {
  double forward, sideways;
};
// (t, s, j): t runs along the margin, s is -1 or 1 for the two halves and j the row.
using Outline = std::function<Rim(double, double, double)>;

// A broad blade whose rows follow the side veins from the midrib to the margin, so basal lobes can sweep back behind
// the stalk.
struct LaminaStyle {
  Outline outline{};
  int rows = 0;
  std::optional<int> cols{};  // 12 from close by, 8 otherwise
  V3 face = upward;
  double droop = 0.25, fold = 0.16, quilt = 0.02, wave = 0, waves = 5;
  std::function<double(int)> row{};         // (j): its t, usually j / rows
  std::function<double(double)> axis_row{};  // (t): where it leaves the midrib, usually t
  std::function<double(double, double, double)> reach{};  // (j, s, t): less than 1 opens a slit in the margin
  std::function<double(double, double, double, double)> lift{};     // (j, s, stop, t)
  std::function<Colour(double, double, const Colour&, int)> paint{};  // (t, x, colour, j)
  std::optional<Colour> vein{};                                       // the midrib
  int tile = 1;
};
// Returns the surface, (x, t), for hairs, dots and other details.
std::function<V3(double, double)> addLamina(Brush& b, const V3& at, const V3& direction, double length,
                                            const Colour& colour, const LaminaStyle& style);

// A deeply divided blade. Every lobe is a strip from the midrib to the margin, so its side vein, curved edges and
// rounded tip follow the lobe itself.
struct CleftStyle {
  Outline outline{};
  std::function<double(double)> axis_row{};
  int lobes = 0;
  // (q, k, s): the part of its space that lobe k fills at a distance from the midrib. Lobes that touch, part and touch
  // again leave a hole between them.
  std::function<double(double, int, int)> open{};
  int rows = 10, cols = 2;
  double bow = 0.1, droop = 0.2, fold = 0.2, sway = 0.02;
  Colour vein{};
  std::function<Colour(double, double, const Colour&)> paint{};  // (q, x, colour)
};
void addClefts(Brush& b, const V3& at, const V3& direction, double length, const Colour& colour,
               const CleftStyle& style);

// The margin of a heart or arrow blade. `lobe` is the length of the basal lobes, `width` half of the width and `sharp`
// the pull towards a long point.
struct HeartStyle {
  double lobe = 0.3, width = 0.45, sharp = 1, gap = 0.06, shoulder = 0.12;
};
Outline heartOutline(const HeartStyle& style = {});
inline double heartAxis(double t) { return std::pow(std::max(0.0, (t - 0.16) / 0.84), 1.15); }

// A leaf stalk that curves out of the crown and holds its blade at the tip.
struct PetioleStyle {
  double bow = 0.12, taper = 0.62;
  int rows = 6, cols = 6;
  double sheath = 0;
};
Brush::Path addPetiole(Brush& b, const V3& from, const V3& to, double radius, const Colour& colour,
                       const PetioleStyle& style = {});

// A blade given by its length and pitch instead of its reach and rise. Returns its tip.
inline V3 addRay(Brush& b, const V3& at, double angle, double length, double pitch, double width, const Colour& colour,
                 const LeafStyle& style = {}) {
  const double d = 1 / std::sqrt(1 + pitch * pitch);
  return b.blade(at, angle, length * d, length * d * pitch, width, colour, style);
}

}  // namespace treegen
