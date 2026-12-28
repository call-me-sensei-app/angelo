// Flowers along a stem: `inflorescence` and the second half of `shoot` in plants/herb.js.
#include "plants/herb.hpp"

namespace treegen {

using std::cos, std::pow, std::sin, std::sqrt;

namespace {

// Nodding Wild Onion: the end of the stem bends down, and flowers hang from it on thin stalks.
void drawOnion(Herb& h, const Stalk& stem, double a) {
  Random& random = h.random;
  V3 hub = stem.end;
  const double radius = 0.018 + 0.012 * random();
  for (int j = 1; j <= 8; j++) {
    const double t = PI * j / 8;
    const V3 next = stem.end + ray(a) * (radius * (1 - cos(t))) + up * (radius * sin(t));
    h.twig(hub, next, 0.002);
    hub = next;
  }
  for (int k = 0; k < 24; k++) {
    const V3 axis = (ray(a + k * turn) + up * (-0.18 - k * 0.09)).normalized();
    const V3 neck = hub + axis * (0.035 + 0.017 * random()), rim = neck + up * -0.01;
    h.twig(hub, neck, 0.0006);
    h.draw.tube(neck, rim, 0.002, 0.005, h.tips, 7);
    h.flower(rim, -up, 0.006, 6);
  }
}

// Purple Prairie Clover has a single cone, whose ring of flowers moves up.
void drawThimble(Herb& h, const Stalk& stem) {
  const V3 hub = stem.at(1);
  h.draw.bead(hub, up, 0.009, 0.022, Colour("#73447d"));
  for (int j = 0; j < 38; j++) {
    const V3 out = ray(j * turn), neck = hub + out * 0.007 + up * (-0.009 + j * 0.00024);
    const double reach = 0.006 + 0.005 * h.random();
    h.draw.blade(neck, up, out, reach, 0.0027, 0.005, 0.002, h.tips * (0.74 + 0.56 * h.random()));
  }
}

// Open flowers at the end of a short tube: Hairy Beardtongue and Maryland Senna.
void drawLoose(Herb& h, const Stalk& stem, double a) {
  const bool is_beard = h.s.head == "beard";
  for (int k = 0; k < 17; k++) {
    const V3 out = ray(a + turn * k), base = stem.at(0.69 + 0.019 * k);
    const V3 neck = base + out * ((is_beard ? 0.026 : 0.12) * (1 - k / 24.0)) + up * 0.015;
    h.twig(base, neck, 0.001);
    const V3 axis = (out + up * (is_beard ? -0.26 : 0.49)).normalized(), rim = neck + axis * (is_beard ? 0.024 : 0.006);
    h.draw.tube(neck, rim, 0.002, 0.006, h.tips, 8);
    h.flower(rim, axis, is_beard ? 0.007 : 0.018, 5, is_beard ? Colour("#faf2fa") : h.tips);
  }
}

// Virginia Bluebells hang, the buds among them still pink.
void drawBells(Herb& h, const Stalk& stem, double a) {
  for (int k = 0; k < 8; k++) {
    const V3 out = ray(a + k * turn), base = stem.at(0.83 + 0.02 * k);
    const V3 neck = stem.end + out * ((0.023 + h.random() * 0.045) * 0.72) + up * (-0.016 - 0.004 * k);
    const V3 bend = base.lerp(neck, 0.6) + up * 0.032;
    h.twig(base, bend, 0.0014);
    h.twig(bend, neck, 0.0011);
    const V3 axis = (out + up * -1.8).normalized(), rim = neck + axis * 0.022;
    if (k < 3) {
      h.draw.bead(neck, axis, 0.007, 0.011, Colour("#ed86aa"));
      continue;
    }
    h.draw.tube(neck, rim, 0.002, 0.011, h.tips, 8);
    h.flower(rim, axis, 0.012, 5);
  }
}

void drawPhlox(Herb& h, const Stalk& stem, double a) {
  for (int k = 0; k < 8; k++) {
    const V3 out = ray(a + k * turn), base = stem.at(0.83 + 0.02 * k);
    const V3 neck = stem.end + out * ((0.023 + h.random() * 0.045) * 0.66) + up * (-0.002 * k);
    h.twig(base, neck, 0.0011);
    const V3 axis = (out + up * 1.6).normalized(), rim = neck + axis * 0.022;
    h.draw.tube(neck, rim, 0.002, 0.002, h.tips, 8);
    h.flower(rim, axis, 0.013, 5);
  }
}

// Blue Vervain branches into ten spikes. Obedient Plant has one, with its flowers in four rows.
void drawSpikes(Herb& h, const Stalk& stem, double a) {
  const bool is_vervain = h.s.head == "vervain";
  const double r = is_vervain ? 0.004 : 0.006;
  for (int j = 0; j < (is_vervain ? 10 : 1); j++) {
    const V3 base = stem.at(0.61 + j * 0.025);
    const V3 top = j ? stem.end + ray(a + turn * j) * (0.19 - j * 0.013) + up * (-0.235 + 0.023 * j) : stem.end;
    const V3 foot = j ? top + up * -0.105 : stem.at(is_vervain ? 0.89 : 0.77);
    h.twig(base, foot, 0.0016);
    h.twig(foot, top, 0.002);
    for (int k = 0; k < 48; k++) {
      const double t = k / 48.0;
      const V3 at = foot.lerp(top, t), out = (ray(a + k * (is_vervain ? turn : PI / 2)) + up * 0.36).normalized();
      h.draw.bead(at + out * r, out, r, r * 1.3, t > 0.7 ? h.tips : h.leaf, 5, 3);
      if (t <= (is_vervain ? 0.38 : 0.1) || t >= 0.72) continue;
      const V3 lip = at + out * (is_vervain ? 0.009 : 0.027);
      h.draw.tube(at, lip, r * 0.48, r, h.tips, 6);
      if (is_vervain) {
        h.flower(lip, out, 0.004, 5);
        continue;
      }
      for (const double sign : {-1.0, 1.0})
        h.draw.blade(lip, up, ray(a + k * PI / 2), 0.01, 0.006, sign * 0.007, sign * 0.002, h.tips, {.panel = 1});
    }
  }
}

// Culver's Root: six candles.
void drawCandles(Herb& h, const Stalk& stem, double a) {
  for (int j = 0; j < 6; j++) {
    const V3 base = stem.at(1 - h.s.spike);
    const V3 tip = j ? base + ray(a + j * turn) * 0.071 + up * (0.31 + 0.12 * h.random()) : stem.end;
    h.twig(base, tip, 0.0018);
    for (int k = 0; k < 80; k++) {
      const double u = k / 80.0, w = h.s.radius * (1 - 0.76 * u);
      h.draw.bead(base.lerp(tip, 0.32 + 0.68 * u) + ray(k * turn) * (0.55 * w), up, 0.64 * w, w, h.tips, 4, 2);
    }
  }
}

// Rough Blazing Star: heads without stalks in dark cups.
void drawBlazingStar(Herb& h, const Stalk& stem, double a) {
  for (int j = 0; j < 10; j++) {
    const V3 at = stem.at(1 - h.s.spike * j / 10) + ray(a + j * turn) * 0.009;
    h.draw.bead(at, up, 0.009, 0.008, h.leaf * 0.74);
    h.fan(at + up * 0.006, a + j * turn, 48);
  }
}

// Flowers close to the stem, with a few that are still or again closed. The `brush` of Marsh Blazing Star opens from
// the top.
void drawDenseSpike(Herb& h, const Stalk& stem, double a) {
  const HerbRow& s = h.s;
  const bool is_brush = s.head == "brush", is_lip = s.head == "lip";
  const int count = is_brush ? 76 : is_lip ? 20 : 24;
  for (int k = 0; k < count; k++) {
    const double t = double(k) / count, w = s.radius * (1 - 0.28 * t), angle = a + k * turn;
    const V3 base = stem.at(1 - s.spike * (1 - t)), out = ray(angle), at = base + out * (w * 0.68);
    const bool is_closed = h.has_buds || (is_brush ? t < 0.24 : t > 0.87);
    h.draw.tube(base, at, w * 0.29, w * 0.36, is_closed ? h.leaf : h.tips, 5);
    if (is_closed) {
      h.draw.bead(at, up, w * 0.42, w * 0.55, is_brush ? h.tips * 0.46 : h.leaf, 5, 3);
    } else if (is_brush) {
      h.fan(at, angle, 22);
    } else if (is_lip) {
      h.draw.blade(base, up, out, w * 1.41, w * 0.32, -0.008, 0.003, h.leaf, {.serration = 0.12});
      for (int j = -1; j <= 1; j++)
        h.draw.blade(at, up, ray(angle + j * 0.63), w * 0.65, w * 0.22, -w * 0.25, w * 0.09, h.tips, {.panel = 1});
      for (const double side : {-1.0, 1.0})
        h.draw.blade(at, up, ray(angle + side * 0.28), w * 0.36, w * 0.16, w * 0.63, 0, h.tips, {.panel = 1});
      h.draw.bead(at, out, w * 0.22, w * 0.16, h.core);
    } else {
      for (const double side : {-1.0, 1.0})
        h.draw.blade(at, up, ray(angle + side * 0.6), w * 0.69, w * 0.28, -w * 0.25, 0.003, h.tips, {.panel = 1});
      h.draw.bead(at, out, w * 0.48, w * 0.48, h.tips);
      h.draw.blade(at, up, out, w * 0.28, w * 0.55, w * 0.79, 0, h.core, {.panel = 1});
    }
  }
}

}  // namespace

bool drawInflorescence(Herb& h, const Stalk& stem, double a) {
  const std::string_view head = h.s.head;
  if (head == "onion") drawOnion(h, stem, a);
  else if (head == "thimble") drawThimble(h, stem);
  else if (head == "beard" || head == "senna") drawLoose(h, stem, a);
  else if (head == "bells") drawBells(h, stem, a);
  else if (head == "phlox") drawPhlox(h, stem, a);
  else if (head == "vervain" || head == "obedient") drawSpikes(h, stem, a);
  else if (head == "spire") drawCandles(h, stem, a);
  else if (head == "button") drawBlazingStar(h, stem, a);
  else if (h.s.spike) drawDenseSpike(h, stem, a);
  else return false;
  return true;
}

}  // namespace treegen
