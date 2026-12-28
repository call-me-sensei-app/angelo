// The leaves of herbs: `foliage` in plants/herb.js.
#include "plants/herb.hpp"

namespace treegen {

using std::sin;

namespace {

// One leaf, where it leaves the stem at `at`.
struct Leaf {
  V3 at, out;
  double angle, length, width;  // half of the width
  Colour colour;
  int pair;  // which of the leaves at this place
  double t;  // how far up the stem that is
  double scale;
  bool is_basal;
};

// The rosette of Prairie Dock has large sheets on stalks. Those of an onion are straps that start at the ground.
void drawRosetteLeaf(Herb& h, const Leaf& leaf, bool is_onion) {
  const auto& [at, out, a, length, width, colour, pair, t, scale, is_basal] = leaf;
  const V3 foot = is_onion ? at : at + out * 0.08 + up * 0.18;
  if (!is_onion) h.twig(at, foot, 0.005);
  const double reach = length * (0.27 + h.random() * 0.58), rise = length * (0.52 + 0.45 * h.random());
  if (is_onion)
    h.draw.blade(foot, up, out, reach, width, rise, length * 0.25, colour,
                 {.shape = 0.79, .flare = -0.62, .ripple = 0.13, .rows = 14, .cols = 4});
  else
    h.draw.blade(foot, up, out, reach, width, rise, length * 0.08, colour,
                 {.serration = 0.09, .shape = 0.43, .flare = -0.94, .ripple = 0.13, .rows = 14, .cols = 4});
}

// Leaflets in pairs along a stalk.
void drawPinnate(Herb& h, const Leaf& leaf, int pairs) {
  const V3 tip = leaf.at + leaf.out * leaf.length + up * (leaf.length * 0.29);
  h.twig(leaf.at, tip, pairs == 8 ? 0.0014 : 0.0006);
  for (int k = 0; k < pairs; k++)
    for (const double sign : {-1.0, 1.0})
      h.draw.blade(leaf.at.lerp(tip, double(k + 1) / pairs), up, ray(leaf.angle + sign * 1.06), leaf.length * 0.29,
                   leaf.width, leaf.length * 0.08, leaf.length * 0.04, leaf.colour,
                   {.shape = 0.4, .rows = 5, .cols = 2});
}

// Prairie Smoke: a stalk that arches over the crown, with leaflets of which each pair is a little apart.
void drawSmokeLeaf(Herb& h, const Leaf& leaf) {
  const double lift = 0.25 + 0.58 * h.random();
  const auto along = [&](double u) {
    return leaf.at + leaf.out * (leaf.length * u * (0.98 - 0.34 * lift)) +
           up * (leaf.length * u * (lift + 0.36 - 0.47 * u));
  };
  V3 last = leaf.at;
  for (int k = 1; k <= h.s.divided; k++) {
    const double u = double(k) / h.s.divided;
    const V3 next = along(u);
    h.twig(last, next, 0.001);
    for (const double sign : {-1.0, 1.0}) {
      const double reach = leaf.width * (0.43 + 0.61 * sin(2.8 * u));
      h.draw.blade(along(u - (sign + 1) * 0.013), up, ray(leaf.angle + sign * (1.34 - 0.51 * u)), reach, 0.27 * reach,
                   reach * (0.14 + 0.39 * h.random()), 0.003, leaf.colour, {.serration = 0.32, .rows = 7, .cols = 2});
    }
    last = next;
  }
}

// Segments in pairs that taper along a rising stalk, with deep gaps between them.
void drawCutLeaf(Herb& h, const Leaf& leaf) {
  const V3 tip = leaf.at + leaf.out * (leaf.length * 0.79) + up * (leaf.length * (0.33 + 0.45 * h.random()));
  h.twig(leaf.at, tip, 0.014 * leaf.length);
  for (int k = 1; k <= h.s.divided; k++) {
    const double u = double(k) / (h.s.divided + 1);
    for (const double sign : {-1.0, 1.0})
      h.draw.blade(leaf.at.lerp(tip, u), up, ray(leaf.angle + sign * 1.1), leaf.width * sin(2.9 * u),
                   leaf.length * 0.7 / h.s.divided, leaf.width * 0.2, leaf.width * 0.14, leaf.colour,
                   {.serration = 0.26, .rows = 8, .cols = 2});
  }
}

// Three leaflets, or a ring of them.
void drawLeaflets(Herb& h, const Leaf& leaf) {
  const int count = h.s.leaflets ? h.s.leaflets : 3;
  const bool is_threefold = count == 3;
  const V3 hub = leaf.at + leaf.out * (leaf.length * (is_threefold ? 0.96 : 2.12)) +
                 up * (leaf.length * (h.s.head == "pea" ? 1.04 : 0.56));
  h.twig(leaf.at, hub, 0.0014);
  const BladeStyle style{.serration = is_threefold ? 0.24 : 0.0, .shape = 0.63, .flare = 0.49, .rows = 10, .cols = 2};
  for (int k = 0; k < count; k++) {
    const V3 out = ray(leaf.angle + (k - (count - 1) / 2.0) * (is_threefold ? 1.07 : 6.283 / count));
    const V3 stalk = is_threefold ? hub + out * (leaf.length * 0.52) : hub;
    if (is_threefold) h.twig(hub, stalk, 0.001);
    h.draw.blade(stalk, up, out, leaf.length, leaf.width, leaf.length * 0.13, leaf.length * 0.12, leaf.colour, style);
  }
}

// Long leaves that rise at different angles: those of Rattlesnake Master and Ohio Spiderwort.
void drawLongLeaf(Herb& h, const Leaf& leaf) {
  const HerbRow& s = h.s;
  if (s.is_jointed) h.draw.bead(leaf.at, up, 0.007 * leaf.scale, 0.008 * leaf.scale, leaf.colour);
  const double angle = s.is_jointed ? 0.15 + h.random() * 0.64 : 0.16 + h.random() * 1.17;
  h.draw.blade(leaf.at, up, leaf.out, leaf.length * std::cos(angle), leaf.width, leaf.length * sin(angle),
               leaf.length * (s.is_arched ? 0.34 : 0.13), leaf.colour,
               {.serration = s.is_arched ? 0.0 : 0.21,
                .fold = s.is_jointed ? 0.58 : 0.18,
                .rows = 12,
                .cols = 2,
                .torsion = h.random()});
}

void drawSimpleLeaf(Herb& h, const Leaf& leaf, double rise) {
  const HerbRow& s = h.s;
  const bool is_oval = s.shape == "oval", is_linear = s.shape == "linear";
  BladeStyle style;
  style.rows = s.is_spotted ? 20 : is_linear ? 4 : 9;
  style.cols = 2;
  style.shape = is_oval ? 0.31 : is_linear ? 0.29 : 0.87;
  style.flare = s.is_clasping ? -0.65 : 0;
  style.ripple = 0.12;
  style.torsion = (h.random() - 0.5) * 1.45;
  style.serration = s.is_spotted ? 0.22 : h.p.species == "Oxeye Sunflower" ? 0.15 : 0;
  h.draw.blade(leaf.at, up, leaf.out, leaf.length, leaf.width, rise, leaf.length * 0.11, leaf.colour, style);
  if (is_oval || s.is_spotted)  // a pale midrib
    h.draw.blade(leaf.at, up, leaf.out, 0.96 * leaf.length, 0.00095, rise * 0.96 + 0.004, leaf.length * 0.107,
                 leaf.colour * 1.75, {.cols = 1});
}

void drawLeaf(Herb& h, const Leaf& leaf) {
  const HerbRow& s = h.s;
  const std::string& species = h.p.species;
  const double l = leaf.length, w = leaf.width;
  if (species == "Prairie Dock" || s.head == "onion") return drawRosetteLeaf(h, leaf, s.head == "onion");
  if (s.head == "thimble" || s.head == "senna") return drawPinnate(h, leaf, s.head == "senna" ? 8 : 3);
  if (leaf.is_basal && species == "Sky-blue Aster") {
    const V3 foot = leaf.at + leaf.out * 0.065 + up * 0.04;
    h.twig(leaf.at, foot, 0.0014);
    return h.draw.blade(foot, up, leaf.out, l * 0.72, w * 1.36, 0.042, 0.019, leaf.colour,
                        {.shape = 0.38, .flare = -1.1});
  }
  if (s.head == "smoke" && leaf.is_basal) return drawSmokeLeaf(h, leaf);
  if (s.divided > 1) return drawCutLeaf(h, leaf);

  if (species == "Tall Coreopsis")
    for (const double sign : {-1.0, 1.0})
      h.draw.blade(leaf.at, up, ray(leaf.angle + sign * 0.52), l * 0.69, w * 0.77, 0.025, 0.01, leaf.colour);
  if (s.is_threelobed && leaf.t < 0.55)
    for (const double sign : {-1.0, 1.0})
      h.draw.blade(leaf.at + leaf.out * (l * 0.23), up, ray(leaf.angle + sign * 0.8), 0.52 * l, 0.43 * w, 0.09 * l,
                   0.04 * l, leaf.colour);
  if (s.is_perfoliate) {
    // Broad bases that have grown together wrap the stem, before the two tips part.
    h.draw.blade(leaf.at, up, leaf.out, l * 0.48, w, 0.002, 0.003, leaf.colour, {.shape = 0.25, .flare = -0.8});
    if (!leaf.pair) h.draw.bead(leaf.at, up, w * 0.79, 0.002, leaf.colour, 10, 2);
  }
  if (s.leaflets || s.shape == "ternate") return drawLeaflets(h, leaf);
  const double rise = l * ((s.is_clasping ? 0.46 : 0.08) + 0.28 * leaf.t + 0.26 * (h.random() - 0.5));
  if (s.is_clasping) h.draw.bead(leaf.at, up, w * 0.38, w * 0.5, leaf.colour, 5, 2);
  if (s.is_arched || s.head == "globe") drawLongLeaf(h, leaf);
  else drawSimpleLeaf(h, leaf, rise);
}

}  // namespace

void drawLeaves(Herb& h, const Stalk& stalk, int nodes, double angle, double scale, bool is_basal) {
  const HerbRow& s = h.s;
  const int count = is_basal ? 1 : s.arrangement == "opposite" ? 2 : s.whorl;
  const double taper = is_basal ? 0 : s.habit.taper;
  for (int i = 0; i < nodes; i++) {
    const double t = double(i) / nodes;
    const V3 at = stalk.at(is_basal ? 0.02 : s.habit.low + (s.habit.high - s.habit.low) * t);
    for (int j = 0; j < count; j++) {
      const double a = angle + i * (count == 2 ? PI / 2 : turn) + j * 2 * PI / count;
      const double size = scale * (0.9 + 0.17 * h.random()) * (1 - taper * t * t);
      const Colour colour = h.leaf * (0.76 + 0.53 * h.random());
      drawLeaf(h, {at, ray(a), a, s.length * size, s.width * size * 0.5, colour, j, t, scale, is_basal});
    }
  }
}

}  // namespace treegen
