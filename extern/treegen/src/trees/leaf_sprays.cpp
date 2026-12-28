#include "leaf_sprays.hpp"

namespace treegen::leaf {

using std::abs, std::cos, std::exp, std::max, std::min, std::pow, std::sin;

namespace {

// Many small, nearly equal, round leaflets right up to the tip, as Kōwhai has them.
void drawEqualPairs(double pairs, bool has_terminal, const Spot& p, Mark& mark) {
  const double x = p.x, v = p.strand.v, side = p.strand.side;
  const double start = pairs == 1 ? 0.43 : 0.115, pitch = pairs == 1 ? 0.49 : 0.79 / pairs;
  const double row = (v - start - x * 0.048) / pitch - side * 0.046;
  const double distance = abs(row - min(pairs - 1, max(0.0, rounded(row))));
  const double along = x / (0.84 + 0.06 * sin(2.3 * rounded(row) + side + p.strand.variant));
  const bool is_blade = along < 1 && distance < 0.39 * pow(sin(PI * along), 0.48);
  const bool is_tip = has_terminal && x < 0.142 * pow(sin(PI * clamp((v - 0.899) / 0.098)), 0.5);
  const double stalk_end = has_terminal ? 0.928 : start + pitch * (pairs - 1 + 0.046);
  mark.is_leaf = is_blade || is_tip || (x < 0.039 && v < stalk_end);
  mark.vein = is_tip ? exp(-x * 43) : exp(-distance * 19);
}

// Where a spot lies on one leaflet of a pair.
struct Leaflet {
  double t;    // from the axis of the leaf to the tip of the leaflet
  double row;  // from its midrib, with a sign
  double d;    // and without
  double i;    // counts the pairs from below
  double age;  // the same from 0 to 1
};

// Silky oak has deeply cut lobes that sweep forward and are joined along the pinna.
void drawLobedPinna(double pinnae, const Leaflet& at, const Spot& p, Mark& mark) {
  const double t = at.t, d = at.d, i = at.i, count = pinnae - rounded(2 * at.age);
  const int variant = p.strand.variant;
  const double lobe = (count + 0.72) * t - d * 1.77 + 0.09 * sin(7 * t + p.strand.side + i);
  const double centre = abs(lobe - rounded(lobe));
  const double length = 0.416 + 0.066 * sin(4 * rounded(lobe) + variant + i);
  const double width = 0.31 * (1 - pow(d / length, 3)), midrib = 0.095 * (1 - pow(t, 6));
  mark.is_leaf = d < midrib || (lobe > 0.5 && lobe < count - 0.5 && centre < width);
  mark.vein = 0.81 * exp(-d * 21) + 0.5 * exp(-centre * 17);
}

// Narrow axes with separate leaflets, not an edge like a saw.
void drawPinnules(const LeafProfile& leaf, double pairs, double pinnae, const Leaflet& at, const Spot& p, Mark& mark) {
  const double t = at.t, d = at.d, i = at.i, side = p.strand.side;
  const int variant = p.strand.variant;
  const bool is_long = (pairs == 3 && pinnae >= 10) || leaf.finePinnules;
  const double sweep = is_long ? 1.65 + 0.42 * sin(11 * t + i + side) : 0.72;
  const double cell = t * (pinnae + 0.42) - sweep * d - 0.27 - (leaf.alternatePinnules && at.row > 0 ? 0.4 : 0);
  const double distance = abs(cell - rounded(cell));
  const double span = leaf.finePinnules ? 0.33 + 0.053 * sin(7 * cell + side + variant)
                      : is_long         ? 0.348 + 0.045 * sin(2.7 * rounded(cell) + i + variant)
                      : pairs == 2      ? 0.21
                                        : 0.451;
  const double share = d / (span * (1 - 0.37 * t * t));
  const bool is_axis = d < (is_long ? 0.021 : 0.048) && t * pinnae < pinnae - (leaf.alternatePinnules ? 0.43 : 0.65);
  mark.is_leaf =
      is_axis || (cell > -0.48 && cell < pinnae - 0.5 && share < 1 &&
                  distance < (0.35 + 0.042 * sin(4 * cell + i + variant)) * pow(sin(PI * clamp(share)), 0.53));
  mark.vein = 0.71 * exp(-d * 26) + 0.52 * exp(-distance * 19);
}

// A leaf with one axis and leaflets on both sides. Where it is divided twice, each side axis looks the same again.
// Everything is counted in rows, so that veins stay attached whatever the number of pairs is.
void drawPairs(const LeafProfile& leaf, double pairs, const Spot& p, Mark& mark) {
  const double x = p.x, v = p.strand.v, side = p.strand.side;
  const int variant = p.strand.variant;
  const bool has_terminal = leaf.terminal.value_or(true);
  if (leaf.bifoliate) {
    // Two obovate blades part at the end of one stalk.
    const double y = v - 0.22, along = 0.62 * x + 0.95 * y, across = abs(0.71 * x - 0.9 * y);
    const double width = (0.12 + 0.23 * along) * pow(sin(PI * clamp(along)), 0.55);
    mark.is_leaf = (x < 0.03 && y < 0.03) || (along > 0 && along < 1 && across < width);
    mark.vein = exp(-across * 65) + 0.34 * exp(-abs(sin(23 * along - 9 * across)) * 8);
    return;
  }
  if (leaf.equalPairs) return drawEqualPairs(pairs, has_terminal, p, mark);
  const double pinnae = leaf.pinnae.value_or(0), stagger = leaf.stagger.value_or(0), tooth = leaf.tooth.value_or(0);
  const double start = pairs == 1 ? 0.334 : leaf.firstPair.value_or(0.117);
  const double end = pairs == 1 ? start : leaf.lastPair.value_or(has_terminal ? 0.671 : 0.799);
  const double pitch = pairs == 1 ? 0.45 : (end - start) / (pairs - 1);
  const double along = (v - start - leaf.rise.value_or(0.145) * x - 0.023 * x * x -
                        0.011 * x * sin(12 * v + variant + 2.4 * side)) / pitch - stagger * side * 0.5;
  Leaflet at;
  at.i = min(pairs - 1, max(0.0, rounded(along)));
  at.age = at.i / max(1.0, pairs - 1);
  // The upper three leaflets of shagbark hickory are larger than the lowest pair.
  const double span = leaf.largeUpperPair ? 0.61 + 0.3 * at.age : 0.936 - 0.257 * at.age * at.age;
  at.t = x / (span * (0.976 + 0.024 * sin(4.8 * at.i + variant + side)));
  at.row = along - at.i - leaf.curve.value_or(0) * at.t * (1 - at.t);
  at.d = abs(at.row);
  if (at.t < 1 && at.d < 0.69) {
    if (leaf.lobedPinnae) {
      drawLobedPinna(pinnae, at, p, mark);
    } else if (pinnae) {
      drawPinnules(leaf, pairs, pinnae, at, p, mark);
    } else {
      // A blade starts beyond its short stalk.
      const double stalk = leaf.petiolule.value_or(0), t = at.t, d = at.d;
      const double blade = max(0.0, t - stalk) / (1 - stalk);
      const double width =
          leaf.slender.value_or(leaf.butterfly ? 0.62 : 0.427) * pow(sin(PI * blade), leaf.butterfly ? 0.37 : 0.68);
      const double place = 8 * t + 0.22 * variant;
      const double edge = 1 - tooth * (1 - (place - std::floor(place)));
      mark.is_leaf = d < width * edge || (t < stalk && d < 0.026);
      mark.vein = 0.91 * exp(-d * 31) + 0.37 * exp(-abs(sin(22 * t - 6 * d + 0.3 * side)) * 9);
    }
  }
  const bool is_axis = x < 0.024 && v > 0.003 && v < end + (has_terminal ? 0.15 : 0.023 + pitch * stagger * 0.5);
  const double foot = end + leaf.petiolule.value_or(0.014);
  const double apex = clamp((v - foot) / (0.975 - foot));
  const auto isTip = [&] {
    const double width =
        leaf.terminalWidth.value_or(pairs == 1 ? 0.309 : 0.176) * pow(sin(PI * apex), 0.64) * (0.87 + 0.24 * apex);
    return x < width * (1 - tooth * (1 - std::fmod(8 * apex, 1)));
  };
  if (is_axis || (has_terminal && isTip())) {
    mark.is_leaf = true;
    mark.vein = exp(-x * 54) + 0.32 * exp(-abs(sin(23 * apex - 13 * x)) * 9);
  }
}

// Branchlets with joints part from the main shoot at one node after the other.
void drawJoints(double joints, const Spot& p, Mark& mark) {
  const double x = p.x, v = p.strand.v, phase = joints * v * 2 * PI;
  double distance = x, node = phase;
  for (int twig = 0; twig < 6; twig++) {
    const double seed = 4.83 * twig + p.strand.side * 1.21 + p.strand.variant;
    const double start = 0.066 + 0.106 * twig + 0.031 * sin(seed);
    const double t = (v - start) / (0.664 - 0.062 * twig + 0.11 * sin(2 * seed));
    if (t <= 0 || t >= 1) continue;
    const double spread = 0.861 - 0.088 * twig + 0.085 * cos(seed);
    const double axis = t * (spread + 0.187 * (1 - t) + 0.047 * sin(4 * t + seed));
    if (abs(x - axis) < distance) {
      distance = abs(x - axis);
      node = phase + seed;
    }
  }
  const double joint = pow(0.5 + 0.5 * cos(node), 7);
  mark.is_leaf = v > 0 && distance < (0.023 + 0.014 * joint) * clamp((1 - v) * 23);
  mark.vein = 0.29 + 0.61 * joint;
}

// Scales that overlap along the branchlets of a cypress.
void drawScales(const LeafProfile& leaf, const Spot& p, Mark& mark) {
  const double x = p.x, v = p.strand.v, rows = leaf.rows.value_or(7);
  const double phase = (v - leaf.rise.value_or(0.37) * x) * rows + p.strand.side * 0.26, row = rounded(phase);
  const double reach = (0.76 + 0.09 * cos(row * 16 + p.strand.variant)) * (1 - 0.036 * row);
  const double overlap = abs(sin((x * 16 + v * 19) * PI));
  const double width = (0.34 + 0.088 * overlap) * clamp((reach - x) * 4);
  mark.is_leaf = (x < 0.095 * (1 - v * 0.64) && v < 0.97) || (row >= 1 && row <= rows - 2 && abs(phase - row) < width);
  mark.vein = 0.44 * overlap + 0.32 * exp(-abs(phase - row) * 12);
}

}  // namespace

void drawLeaflets(const Design& design, const Spot& p, Mark& mark) {
  const LeafProfile& leaf = design.profile;
  const double pairs = leaf.pairs.value_or(6);
  mark.is_leaf = false;
  mark.vein = 0;
  if ((design.blade != Blade::none || leaf.slender.value_or(0) || leaf.divided) && leaf.pairs.value_or(0))
    return drawPairs(leaf, pairs, p, mark);
  const double x = p.x, v = p.strand.v, side = p.strand.side, pinnae = leaf.pinnae.value_or(0);
  const bool has_terminal = leaf.terminal.value_or(true);
  const double last = has_terminal ? 0.69 : 0.745, start = pairs == 1 ? 0.37 : 0.13;
  const double step = pairs == 1 ? 0.46 : (last - start) / (pairs - 1);
  const double row = (v - start - x * (pairs == 1 ? 0.28 : 0.141) - 0.015 * x * x) / step + 0.045 * side;
  const double id = min(pairs - 1, max(0.0, rounded(row))), d = abs(row - id);
  const double tip_start = pairs == 1 ? 0.48 : last, tip = clamp((v - tip_start) / (0.97 - tip_start));
  const bool is_middle = has_terminal && x < (0.156 + (pairs == 1 ? 0.218 : 0)) * pow(sin(tip * PI), 0.65);
  const bool is_stalk = x < 0.028 && v > 0 && v < (leaf.bifoliate ? start + 0.02 : has_terminal ? 0.82 : last + 0.026);
  if (is_middle || is_stalk) {
    mark.is_leaf = true;
    mark.vein = exp(-x * 47);
    return;
  }
  const double length =
      (0.91 - 0.28 * square(id / max(1.0, pairs - 1))) * (0.96 + 0.037 * sin(id * 29 + p.strand.variant + side));
  const double t = clamp((x - 0.01) / length), secondary = t * pinnae + 0.14 * side;
  const double width = (leaf.bifoliate ? 0.66 : pinnae ? 0.45 : 0.42) * pow(sin(t * PI), pinnae ? 0.34 : 0.61);
  const double serration = pinnae ? 1 - 0.67 * pow(abs(sin(PI * secondary)), 6) : 1;
  mark.is_leaf = x < length && d < width * serration;
  mark.vein = 0.78 * exp(-d * 24) + 0.35 * exp(-abs(sin(PI * secondary + 3 * d)) * 8);
}

// Needles spread from one point of attachment after the other. Those of pines share a foot in pairs, while shoots of
// firs and redwoods carry flat single ones.
void drawNeedles(const Design& design, const Spot& p, Mark& mark) {
  const LeafProfile& leaf = design.profile;
  if (leaf.jointed) return drawJoints(leaf.joints.value_or(11), p, mark);
  if (leaf.scales) return drawScales(leaf, p, mark);
  const double x = p.x, v = p.strand.v, side = p.strand.side;
  const int variant = p.strand.variant;
  const double pairs = leaf.pairs.value_or(15), tuft = leaf.tuft.value_or(1), rise = leaf.rise.value_or(0.32);
  const double stem = 1 - rise * 0.96, pitch = (stem - 0.065) / pairs;
  const double row =
      (v - 0.065 - rise * x - 0.038 * x * x * side - 0.027 * x * (1 - x) * sin(7 * v + variant)) / pitch + 0.16 * side;
  const double cap = clamp((v - stem + pitch) / (1 - stem + pitch));
  // Young needles carry on from the last bud, or the stem would end as if it were cut.
  const double angle = std::atan2(x, cap);
  const double fan = angle * (tuft == 1 ? 21 : 26) + 0.56 * sin(5 * angle + variant + side) + 0.31 * cap;
  const double end = 0.82 + 0.125 * cos(4.9 * rounded(fan / PI) + variant + side) - 0.19 * x;
  const bool is_crown = cap > 0 && angle < 0.64 && cap < end && abs(sin(fan)) * cap < 0.59 * clamp((end - cap) * 7);
  mark.is_leaf = is_crown || (x < 0.037 * (1 - 0.64 * cap) && v >= 0 && v < 0.961);
  mark.vein = 0;
  for (int j = 0; j < tuft; j++) {
    const double k = (j + 0.5) / tuft - 0.5;
    const double local = row + k * x * (tuft > 2 ? 2.05 : 1.05) + 0.19 * sin(v * 15 + side + variant) * x;
    const double id = rounded(local);
    if (id < 0 || id >= pairs) continue;
    const double jitter = sin(13.53 * id + 22.7 * j + variant + side);
    const double length = (0.792 + (leaf.blunt ? 0.2 : 0.158) * jitter) * (0.66 + 0.34 * sin(PI * (id + 0.5) / pairs));
    if (x > length) continue;
    const double d = abs(local - id + 0.26 * jitter * x + 0.105 * sin(5.7 * id + variant));
    const double taper = leaf.blunt ? std::sqrt(clamp((length - x) * 26)) : clamp((length - x) * 8 + 0.03);
    const double width = leaf.thin * (tuft == 1 ? 0.37 : tuft == 2 ? 0.237 : 0.12) * taper;
    if (d >= width) continue;
    mark.is_leaf = true;
    mark.vein = max(mark.vein, 0.59 * (1 - d / width));
  }
  mark.vein += 0.42 * exp(-x * 54);
}

}  // namespace treegen::leaf
