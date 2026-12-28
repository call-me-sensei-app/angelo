// Large leaved plants of warm forests and gardens: aroids, bananas, bromeliads and gingers. Ported from
// nature/tropics.js.
#include "nature/forms.hpp"
#include "nature/organs.hpp"

namespace treegen {

using std::abs, std::cos, std::floor, std::max, std::min, std::pow, std::sin, std::sqrt;

namespace {

const Colour white;

// --- Aroids -------------------------------------------------------------------

// Size of the blade, height and spread of the stalks, pitch of the blades at the outside and in the centre of the
// clump, and the outline of a leaf. Those with lobes are cut.
struct Aroid {
  std::string_view form;
  double length, high, wide, outer_pitch, inner_pitch;
  HeartStyle shape;
  double stalk, droop;
  int rows, cols;
  double wave;
  int lobes = 0;
  double bow = 0;
};
constexpr Aroid aroids[] = {
    {"ear", 0.5, 0.66, 0.44, -0.8, 1.3, {0.33, 0.5, 0.85, 0.03}, 0.02, 0.16, 26, 10, 0.07},
    {"taro", 0.52, 0.66, 0.42, -0.75, 0.5, {0.34, 0.42, 0.7, 0.03}, 0.021, 0.2, 26, 10, 0.07},
    {"caladium", 0.37, 0.66, 0.5, -0.85, 0.05, {0.5, 0.54, 1.5, 0.12, 0.02}, 0.007, 0.12, 27, 12, 0.05},
    {"anthurium", 0.36, 0.56, 0.42, -0.6, 0.3, {0.3, 0.36, 0.9, 0.02}, 0.0075, 0.16, 20, 8, 0.03},
    {"monstera", 0.5, 0.66, 0.5, -0.85, 0.2, {0.3, 0.56, 0.42, 0.02}, 0.013, 0.24, 0, 0, 0, 8, 0.1},
    {"split", 0.5, 0.62, 0.52, -0.6, 0.5, {0.36, 0.52, 0.85, 0.03}, 0.0125, 0.24, 0, 0, 0, 9, 0.12},
};

// The lobes of a monstera part at a hole beside the midrib, meet again and end in a slit.
double holed(double q, int k, int s) {
  const double hole = max(0.0, 1 - square((q - 0.27) / 0.12)) * ((k + (s > 0)) % 3 ? 0.5 : 0.3);
  const double slit = clamp((q - (k % 2 ? 0.46 : 0.54)) * 5) * 0.2;
  return (1 - hole - slit) * (1 - pow(clamp((q - 0.8) / 0.2), 3) * 0.62);
}
// Those of a tree philodendron are narrow, wavy and cut most of the way in.
double wavy(double q, int k, int s) {
  return (1 - clamp((q - 0.2) * 5) * (0.4 + 0.1 * sin(12 * q + k + s))) *
         (1 - pow(clamp((q - 0.72) / 0.28), 2.4) * 0.8);
}

void addCutLeaf(Brush& b, const Aroid& s, const V3& at, const V3& dir, double size, const Colour& colour,
                const Colour& vein) {
  const bool is_split = b.form == "split";
  addClefts(b, at, dir, size, colour,
            {.outline = heartOutline(s.shape),
             .axis_row = [](double t) { return pow(max(0.0, (t - 0.17) / 0.83), 1.05); }, .lobes = s.lobes,
             .open = is_split ? wavy : holed, .rows = b.close ? (is_split ? 16 : 12) : is_split ? 12 : 11,
             .cols = b.close ? 4 : 2, .bow = s.bow, .droop = s.droop, .sway = is_split ? 0.06 : 0.025, .vein = vein,
             .paint = [&](double q, double x, const Colour& c) {
               return c.lerp(vein, 0.4 * max(0.0, 1 - 4 * abs(x)) * (1 - 0.6 * q));
             }});
}

void addWholeLeaf(Brush& b, const Aroid& s, const V3& at, const V3& dir, double size, const Colour& colour,
                  const Colour& vein) {
  const bool is_white = b.form == "caladium", is_ear = b.form == "ear";
  const Colour paper = b.accent.lerp(white, 0.45);
  LaminaStyle leaf{.outline = heartOutline(s.shape),
                   .rows = b.close && !is_white ? int(rounded(s.rows * 1.4)) : s.rows,
                   .cols = b.close ? s.cols + 4 : s.cols, .droop = s.droop, .fold = is_white ? 0.1 : 0.2,
                   .quilt = is_ear ? 0.006 : 0.012, .wave = s.wave, .axis_row = heartAxis, .vein = vein,
                   .tile = is_white ? 3 : 1};
  if (is_white) {
    // Rows close up around each vein, so the green lines stay thin.
    leaf.row = [&](int j) { return (j % 3 == 1 ? j - 0.78 : j % 3 == 2 ? j + 0.78 : j) / s.rows; };
    // White panels between green veins, inside a green margin.
    leaf.paint = [&](double, double x, const Colour&, int j) {
      const double q = abs(x);
      return q > 0.96 || q < 0.03 ? b.base * 0.8 : paper.lerp(b.base, j % 3 == 0 ? 0.95 - 0.25 * q : 0.03);
    };
  } else {
    leaf.paint = [&](double, double x, const Colour& c, int j) {
      return j % 3 ? c : c.lerp(vein, (is_ear ? 0.16 : 0.45) * (1 - abs(x)));
    };
  }
  addLamina(b, at, dir, size, colour, leaf);
}

// Glossy red spathes, each with a pale spike.
void addSpathes(Brush& b) {
  const Colour tip("#f0f0d2");
  for (int i = 0; i < 5; i++) {
    const double a = b.phase + 1.2 + i * golden;
    const V3 at = polar(a, 0.12 + 0.05 * i, 0.98 - 0.06 * i + 0.05 * b.random());
    addPetiole(b, polar(a, 0.02), at, 0.006, b.base.lerp(b.accent, 0.12), {.bow = 0.06, .taper = 0.8, .cols = 5});
    addLamina(b, at, polar(a, 1, -0.55).normalized(), 0.21, b.accent,
              {.outline = heartOutline({.lobe = 0.3, .width = 0.46, .sharp = 0.62, .gap = 0.015, .shoulder = 0.1}),
               .rows = 20, .cols = 8, .droop = 0.1, .fold = 0.24, .quilt = 0.022, .axis_row = heartAxis,
               .paint = [](double, double x, const Colour& c, int) { return c * (1.12 - 0.14 * abs(x)); },
               .tile = 3});
    const V3 axis = (polar(a) + upward * 0.95).normalized();
    b.sweep([&](double t) { return at + axis * (0.13 * t); },
            [](double t) { return 0.0105 * (1 - 0.35 * t) * sqrt(max(0.01, 1 - pow(t, 10))); }, Colour("#f3d98a"),
            {.rows = 8, .cols = 8, .tile = 3, .paint = [&](double t, double x, const Colour& c, const V3&) {
               return c.lerp(tip, t) * (0.95 + 0.08 * cos(40 * t + 4 * x));
             }});
  }
}

void aroid(Brush& b) {
  const std::string_view f = b.form;
  const Aroid& s = *std::ranges::find(aroids, f, &Aroid::form);
  const bool is_split = f == "split", is_anthurium = f == "anthurium";
  const int count = b.count + (f == "monstera" || is_anthurium ? 3 : 0);
  const Colour vein = is_anthurium ? b.base.lerp(Colour("#a5c882"), 0.5) : b.base.lerp(b.accent, 0.65);
  const double crown = is_split ? 0.2 : f == "ear" ? 0.12 : 0;
  if (crown > 0) {
    // A short trunk marked by old leaf scars.
    const Colour scar("#e0d2ac");
    b.sweep([&](double t) { return polar(b.phase, 0.03 * sin(3 * t), crown * t); },
            [&](double t) { return (is_split ? 0.05 : 0.045) * (1.05 - 0.2 * t); },
            Colour(is_split ? "#8b7a5e" : "#7b7350"),
            {.rows = 12, .cols = 14, .tile = 3, .paint = [&](double t, double a, const Colour& c, const V3&) {
               const bool is_scar =
                   is_split && cos(3 * a + int(t * 6) % 2 * PI) > 0.72 && cos(t * 12 * PI) < 0.1;
               return (c * (0.95 + 0.1 * cos(40 * t))).lerp(scar, is_scar ? 0.6 : 0);
             }});
  }
  for (int i = 0; i < count; i++) {
    const double t = (i + 0.4) / count, a = b.phase + i * golden + 0.12 * b.random();
    const double size = s.length * (1 - 0.3 * t * t) * (0.88 + 0.22 * b.rng());
    const V3 from = polar(a, (crown > 0 ? 0.02 : 0.05) * (1 - t), crown * (0.75 + 0.25 * t));
    const double high = crown + (s.high - crown * 0.5) * (0.42 + 0.58 * pow(t, 0.8)) * (0.92 + 0.14 * b.rng());
    const V3 at = polar(a, s.wide * (1 - 0.75 * t) * (0.85 + 0.25 * b.rng()), high);
    addPetiole(b, from, at, s.stalk * (0.85 + 0.25 * (1 - t)),
               b.varied(b.base.lerp(b.accent, f == "taro" ? 0.45 : 0.25)),
               {.bow = 0.1 * (1 - t), .rows = 7, .cols = 6, .sheath = 0.7});
    const double pitch = s.outer_pitch + (s.inner_pitch - s.outer_pitch) * t + 0.12 * b.random();
    const V3 dir = polar(a + 0.25 * b.random(), 1, pitch).normalized();
    (s.lobes ? addCutLeaf : addWholeLeaf)(b, s, at, dir, size, b.varied(b.base, 0.3), vein);
  }
  if (is_anthurium) addSpathes(b);
}

// --- Banana -------------------------------------------------------------------

// The long paddle blades tear along their side veins, and every strip hangs a little differently.
void addTornLeaf(Brush& b, const V3& from, int i, int count) {
  constexpr int strips = 11;
  const double t = (i + 0.4) / count, a = b.phase + i * golden;
  const double length = 0.6 * (1 - 0.2 * abs(t - 0.45)) * (0.9 + 0.18 * b.rng()), pitch = 0.42 + 2.6 * pow(t, 1.5);
  const V3 at = from + polar(a, 1, pitch + 0.9).normalized() * (0.15 * (1 - 0.3 * t));
  addPetiole(b, from, at, 0.015, b.base.lerp(b.accent, 0.55),
             {.bow = 0.05, .taper = 0.7, .cols = 6, .sheath = 0.5});
  std::array<std::array<double, strips + 1>, 2> torn;  // how far each slit leaves the margin whole
  for (auto& half : torn)
    for (double& reach : half) reach = b.rng() < 0.62 - 0.3 * t ? 0.12 + 0.5 * b.rng() : 1;
  std::array<double, strips * 2 + 2> hang;
  for (double& amount : hang) amount = b.rng();
  const Colour dry("#b39a55");
  addLamina(b, at, polar(a, 1, pitch).normalized(), length, b.varied(b.base.lerp(b.accent, 0.05 + 0.25 * t), 0.3),
            {.outline = [](double y, double, double) -> Rim {
               return {y + 0.035 * (1 - y), 0.158 * pow(min(1.0, y * 9 + 0.12), 0.6) * sqrt(max(0.0, 1 - pow(y, 9)))};
             },
             .rows = strips * 4, .cols = b.close ? 12 : 8, .droop = 0.55 - 0.3 * t, .fold = 0.55, .quilt = 0,
             // Four rows for each strip: the bottom of a slit, then the near edge, middle and far edge of the strip.
             .row = [](int j) {
               constexpr double edges[] = {0, 0.04, 0.5, 0.96};
               return min(1.0, (j / 4 + edges[j % 4]) / strips);
             },
             .reach = [&](double j, double s, double) {
               return std::fmod(j, 4) != 0 ? 1 : torn[s > 0][size_t(j / 4)];
             },
             .lift = [&](double j, double s, double q, double y) {
               return -0.1 * q * q * hang[size_t(floor((j - 0.5) / 4) * 2 + (s > 0) + 2)] * (0.4 + y) -
                      0.22 * q * q * 0.16;
             },
             .paint = [&](double, double x, const Colour& c, int j) {
               if (abs(x) > 0.95 && torn[x > 0][size_t(j / 4)] < 1) return c.lerp(dry, 0.4);
               return j % 2 ? c : c * 1.05;
             },
             .vein = b.base.lerp(Colour("#dfe3a0"), 0.5)});
}

// A tall stem of wrapped leaf sheaths.
void banana(Brush& b) {
  const Colour dry("#6d4c30");
  const auto trunk = [&](double t) { return polar(b.phase, 0.03 * t * t, 0.66 * t); };
  b.sweep(trunk, [](double t) { return 0.05 * (1 - 0.42 * t) * (1 + 0.18 * pow(1 - t, 6)); },
          b.base.lerp(Colour("#a9a45a"), 0.55),
          {.rows = 14, .cols = 14, .paint = [&](double t, double a, const Colour& c, const V3&) {
             return (c * (0.95 + 0.12 * cos(2 * a + 5 * t)))
                 .lerp(dry, clamp(0.75 * cos(3 * a + 7 * t) - 0.15 - 0.5 * t));
           }});
  const int leaves = b.count - 2;
  for (int i = 0; i < leaves; i++) addTornLeaf(b, trunk(0.84 + 0.16 * (i + 0.4) / leaves), i, leaves);
  // A rolled young leaf stands in the centre.
  b.sweep([&](double t) { return trunk(1) + upward * (0.34 * t) + polar(b.phase, 0.03 * t); },
          [](double t) { return 0.011 * (1.1 - t); }, b.base.lerp(b.accent, 0.6), {.rows = 5, .cols = 6, .tile = 3});
  // The fruit stalk bends over and carries hands of fruit above the purple bud.
  const double a = b.phase + 0.75;
  const auto stalk = [&](double t) {
    return trunk(0.98) + polar(a, 0.2 * sin(min(1.0, t * 1.25) * PI * 0.5) + 0.015 * t) +
           upward * (0.17 * sin(t * 2.4) - 0.36 * pow(t, 1.6));
  };
  b.sweep(stalk, [](double t) { return 0.011 * (1 - 0.35 * t); }, b.base.lerp(Colour("#8d8f4a"), 0.4),
          {.rows = 12, .cols = 6, .tile = 3});
  for (int h = 0; h < 5; h++) {
    const V3 at = stalk(0.5 + h * 0.075);
    for (int k = 0; k < 9; k++) {
      const V3 out = polar(a + k * tau / 9 + h * 0.35, 1, 0.2).normalized();
      addPulp(b, at + out * 0.008, out, 0.075 - 0.006 * h, 0.0105, 0.0105,
              b.varied(Colour(h < 2 ? "#c9c04a" : "#9fb345")),
              {.shape = [](double t) { return min(1.0, 0.45 + 3 * t) * sqrt(max(0.0, 1 - pow(t, 8))); },
               .neck = 0.5, .bend = 0.38, .keel = 0, .rows = 5, .cols = 5});
    }
  }
  b.bead(stalk(1) + upward * -0.045, 0.026, 0.06, Colour("#6e2a45"),
         {.axis = {0, -1, 0}, .rows = 7, .cols = 10, .shape = [](double z, double) { return 1 - 0.35 * z; }});
}

// --- Bromeliads ---------------------------------------------------------------

// A star of glossy bracts around pale tubes.
void addStar(Brush& b, double top) {
  struct Tier {
    int count;
    double length, pitch, height;
  };
  constexpr Tier tiers[] = {{9, 0.3, 0.2, 0}, {8, 0.25, 0.62, 0.035}, {6, 0.17, 1.5, 0.06}};
  const Colour glow = Colour("#ff7a3c");
  for (int l = 0; l < 3; l++) {
    const auto& [count, length, pitch, height] = tiers[l];
    for (int i = 0; i < count; i++) {
      const double a = b.phase + i * tau / count + l * 0.4 + 0.1 * b.random(), size = length * (0.92 + 0.16 * b.rng());
      addRay(b, {0, top + height - 0.01, 0}, a, size, pitch, 0.036 - 0.005 * l, b.accent,
             {.rows = 10, .cols = 6, .tile = 3, .arch = size * 0.12, .fold = 0.55, .power = 0.62, .flare = -0.35,
              .paint = [&](double u, double x, const Colour&) {
                return b.accent.lerp(glow, 0.22 * (1 - u)) * (0.95 + 0.14 * u - 0.06 * abs(x));
              }});
    }
  }
  for (int i = 0; i < 9; i++) {
    const double a = i * golden;
    addPulp(b, polar(a, 0.03 * sqrt(i / 9.0), top + 0.03), polar(a, 0.22, 1).normalized(), 0.125 - 0.02 * (i / 9.0),
            0.011, 0.011, Colour("#f3a934").lerp(Colour("#fff6d8"), b.rng() * 0.7),
            {.face = polar(a), .neck = 0.8, .keel = 0, .rows = 4, .cols = 6});
  }
}

// Narrow, toothed pink bracts radiate from a dense cone with violet flowers.
void addPyramid(Brush& b, double top) {
  const Colour pale = b.accent.lerp(Colour("#ffd2e4"), 0.4);
  for (int i = 0; i < 84; i++) {
    const double t = i / 84.0, length = 0.205 * (1 - 0.42 * t);
    addRay(b, {0, top + 0.13 * t, 0}, i * golden, length, -0.35 + 2.6 * pow(t, 1.3), 0.018,
           b.accent.lerp(pale, b.rng() * 0.8),
           {.rows = 5, .cols = 4, .tile = 3, .arch = length * 0.1, .fold = 0.7, .power = 0.5, .flare = -0.9,
            .paint = [](double u, double, const Colour& c) { return c * (0.86 + 0.24 * u); }});
  }
  for (int i = 0; i < 11; i++) {
    const V3 dir = polar(b.phase + i * golden, 1, 0.35 + 0.14 * i).normalized();
    addTrumpet(b, V3{0, top + 0.045 + 0.007 * i, 0} + dir * 0.075, dir, 0.055, 0.0085, Colour("#6d5bd0"),
               {.flare = 1.3, .lobes = 3, .rows = 3, .cols = 6, .tip = Colour("#a78be8")});
  }
}

// A star or a pyramid above a funnel of strap leaves.
void vase(Brush& b) {
  const bool is_silver = b.form == "vase";
  const Colour powder("#e4ece6");
  for (int i = 0; i < b.count; i++) {
    const double t = (i + 0.4) / b.count, a = b.phase + i * golden;
    const double length = (is_silver ? 0.66 : 0.8) * (1 - 0.28 * t) * (0.92 + 0.16 * b.rng());
    const double pitch = is_silver ? 0.35 + 1.75 * t : 0.18 + 1.35 * t, reach = length / sqrt(1 + pitch * pitch);
    LeafStyle leaf{.rows = is_silver ? 20 : 14, .cols = is_silver ? 8 : 6, .fold = is_silver ? 0.75 : 0.5,
                   .power = 0.3, .flare = is_silver ? 0.1 : -0.3};
    leaf.arch = length * (is_silver ? 0.14 : 0.24) * (1 - 0.35 * t);
    leaf.twist = 0.16 * b.random();
    leaf.curve = 0.06 * b.random();
    leaf.paint = [&](double u, double x, const Colour& c) {
      if (!is_silver) return c * (1.06 + 0.1 * u);
      // Powdery silver crossbands with uneven edges.
      return (c * 0.86).lerp(powder, 0.72 * clamp(1.5 * cos(u * 31.42 + 0.7 * sin(3 * x + i)) + 0.2));
    };
    b.blade(polar(a, 0.025), a, reach, reach * pitch - length * (is_silver ? 0.14 : 0.3) * (1 - 0.5 * t),
            is_silver ? 0.062 : 0.036, b.base, leaf);
  }
  const double top = is_silver ? 0.46 : 0.36;
  b.stem({}, upward * top, 0.016, 0.014, is_silver ? b.accent.lerp(white, 0.3) : b.base.lerp(b.accent, 0.5));
  (is_silver ? addPyramid : addStar)(b, top);
}

// --- Flowers on stalks --------------------------------------------------------

// A level beak, green with a red upper edge. Orange sepals and blue petals rise out of it.
void addCraneFlower(Brush& b, const V3& at, double a) {
  const V3 out = polar(a, 1, 0.16).normalized(), side = polar(a + PI / 2);
  const Colour green = b.base.lerp(Colour("#6d7f86"), 0.35), red("#b5443f");
  b.patch(9, 10, 3, [&](double u, double t) -> Brush::Dot {
    const double q = u * tau, r = 0.021 * sqrt(max(0.0, 1 - t)) * (0.75 + 1.1 * t * (1 - t));
    return {at + out * (0.2 * t - 0.012) + side * (r * 0.62 * cos(q)) + upward * (r * (sin(q) + 0.25)),
            (green * (0.95 + 0.12 * sin(q))).lerp(red, clamp(sin(q) * 1.6 - 0.5 + 0.4 * t))};
  }, true);
  for (int k = 0; k < 6; k++)
    addRay(b, at + out * (0.03 + 0.012 * k), a + 0.3 * (k % 2 ? 1 : -1), 0.17 + 0.012 * (k % 2), 5 - k * 0.72, 0.017,
           b.varied(b.accent),
           {.rows = 7, .cols = 4, .tile = 3, .arch = 0.012, .fold = 0.7, .power = 0.62, .flare = -0.2,
            .paint = [&](double u, double, const Colour&) { return b.accent * (0.92 + 0.2 * u); }});
  for (int k = 0; k < 2; k++)
    b.blade(at + out * (0.045 + 0.03 * k), a, 0.105, 0.085, 0.0125, Colour("#2f43c4"),
            {.rows = 6, .cols = 4, .tile = 3, .arch = 0, .fold = 1, .power = 0.4, .flare = 0.9,
             .paint = [](double, double, const Colour& c) { return c * 1.15; }});
}

// Stiff paddles on strong stalks.
void paradise(Brush& b) {
  for (int i = 0; i < b.count; i++) {
    const double t = (i + 0.4) / b.count, a = b.phase + i * golden, high = 0.42 + 0.28 * t * (0.9 + 0.2 * b.rng());
    const V3 at = polar(a, 0.3 * (1 - 0.7 * t), high);
    addPetiole(b, polar(a, 0.075 * sqrt(1 - t)), at, 0.0125, b.varied(b.base.lerp(b.accent, 0.03)),
               {.bow = 0.05, .taper = 0.7, .cols = 6, .sheath = 0.4});
    const V3 dir = polar(a + 0.12 * b.random(), 1, 1.6 + 1.5 * t).normalized();
    const double length = 0.35 * (0.88 + 0.2 * b.rng());
    addLamina(b, at + upward * -0.014, dir, length, b.varied(b.base.lerp(Colour("#86a593"), 0.3)),
              {.outline = [](double y, double, double) -> Rim {
                 return {y + 0.05 * (1 - y), 0.2 * pow(sin(PI * pow(min(1.0, 0.06 + 0.94 * y), 0.72)), 0.72)};
               },
               .rows = 12, .cols = 8, .droop = 0.16, .fold = 0.42, .quilt = 0.006, .wave = 0.05,
               .vein = Colour("#c9cf9a")});
  }
  for (int i = 0; i < 5; i++) {
    const double a = b.phase + 0.7 + i * golden;
    const V3 at = polar(a, 0.16 + 0.03 * i, 0.93 - 0.055 * i + 0.04 * b.random());
    addPetiole(b, polar(a, 0.02), at, 0.0105, b.base, {.bow = 0.05, .taper = 0.85});
    addCraneFlower(b, at, a);
  }
}

// Low peace lily. Glossy lance leaves arch out below hooded white spathes.
void peace(Brush& b) {
  const int leaves = b.count + 3;
  for (int i = 0; i < leaves; i++) {
    const double t = (i + 0.4) / leaves, a = b.phase + i * golden;
    const V3 at = polar(a, 0.26 * (1 - 0.65 * t), 0.24 + 0.3 * t + 0.05 * b.random());
    addPetiole(b, polar(a, 0.03), at, 0.0065, b.base, {.cols = 5, .sheath = 0.6});
    const V3 dir = polar(a + 0.2 * b.random(), 1, -0.15 + 1.1 * t).normalized();
    const double length = 0.42 * (0.88 + 0.22 * b.rng());
    addLamina(b, at, dir, length, b.varied(b.base, 0.4),
              {.outline = [](double y, double, double) -> Rim {
                 return {y + 0.07 * (1 - y) * min(1.0, 4 * y), 0.2 * pow(sin(PI * pow(y, 0.72)), 0.85)};
               },
               .rows = 14, .cols = 6, .droop = 0.5, .fold = 0.34, .quilt = 0.01, .wave = 0.1,
               .vein = b.base.lerp(Colour("#a9c27a"), 0.5)});
  }
  const Colour ivory = b.accent.lerp(white, 0.5), green("#a9c97f");
  for (int i = 0; i < 6; i++) {
    const double a = b.phase + 0.5 + i * golden;
    const V3 at = polar(a, 0.1 + 0.045 * i, 0.93 - 0.045 * i + 0.04 * b.random());
    addPetiole(b, polar(a, 0.02), at, 0.005, b.base.lerp(Colour("#9fbc78"), 0.5),
               {.bow = 0.05, .taper = 0.8, .cols = 5});
    // The hood stands behind the spike and curls forward at its point.
    const V3 face = polar(a, 1, 0.25).normalized();
    addLamina(b, at, polar(a, 0.14, 1).normalized(), 0.24 * (0.92 + 0.14 * b.rng()), ivory,
              {.outline = [](double y, double, double) -> Rim {
                 return {y + 0.02,
                         0.4 * pow(sin(PI * pow(min(1.0, 0.05 + 0.95 * y), 0.68)), 0.7) * (1 - 0.25 * y)};
               },
               .rows = 12, .cols = 8, .face = face, .droop = -0.12, .fold = 0.5, .quilt = 0,
               .paint = [&](double y, double x, const Colour&, int) {
                 return (ivory * 1.3).lerp(green, 0.55 * clamp(1 - 6 * y) + (abs(x) < 0.03 ? 0.18 : 0));
               },
               .tile = 3});
    const V3 root = at + face * 0.022;
    b.stem(at, root + upward * 0.012, 0.004, 0.004, ivory);
    b.bead(root + upward * 0.062, 0.0115, 0.056, Colour("#efe7b4"),
           {.axis = polar(a, 0.12, 1).normalized(), .rows = 10, .cols = 9,
            .paint = [](double t, double q, const Colour& c, const V3&) {
              return c * (0.92 + 0.2 * (0.5 + 0.5 * cos(5 * q + rounded(t * 10) * PI)));
            }});
  }
}

// --- Coloured leaves ----------------------------------------------------------

// Croton. A dense bush whose stiff leaves age from green and gold to red.
void croton(Brush& b) {
  const Colour gold("#f2c233"), red("#b8202c"), bark("#85745a"), green = b.base.lerp(gold, 0.12);
  for (int i = 0; i < 8; i++) {
    const double a = b.phase + i * golden, u = sqrt(i / 8.0), top = 0.86 - 0.32 * u * u + 0.07 * b.random();
    const auto path = [&](double t) { return polar(a, 0.045 * u + 0.4 * u * pow(t, 1.3), top * t); };
    b.sweep(path, [](double t) { return 0.0135 * (1 - 0.5 * t); }, bark, {.rows = 7, .cols = 6, .tile = 3});
    for (int j = 0; j < 19; j++) {
      const double t = j / 18.0, young = pow(t, 1.5);
      const double length = 0.27 * (1 - 0.38 * young) * (0.88 + 0.24 * b.rng());
      const double pitch = -0.15 + 1.75 * young + 0.2 * b.random(), old = clamp(1 - young + 0.35 * b.random());
      const Colour tint = green.lerp(red, old * (0.35 + 0.55 * b.rng()));
      const Colour rib = gold.lerp(b.accent.lerp(red, b.rng() * 0.5), old);
      addRay(b, path(0.3 + 0.7 * t), j * golden + a, length, pitch, 0.041, tint,
             {.rows = 9, .cols = 6, .arch = length * 0.12, .fold = 0.4, .twist = 0.25 * b.random(), .power = 0.62,
              .paint = [&](double y, double x, const Colour& c) {
                const double q = abs(x);
                const double vein = 0.75 * square(max(0.0, cos((y - 0.16 * q) * 9 * PI))) * (1 - 0.5 * q);
                return (c * 1.05).lerp(rib, clamp(q < 0.05 ? 0.95 : q > 0.9 ? 0.55 : vein));
              }});
    }
  }
}

// Maranta. Oval leaves lie almost flat on short, spreading stems.
void prayer(Brush& b) {
  const Colour red("#d8404a"), dark = (b.base * 0.5).lerp(Colour("#0b4a22"), 0.6),
               pale = b.base.lerp(Colour("#7fd06a"), 0.45);
  const int leaves = b.count + 1;
  for (int i = 0; i < leaves; i++) {
    const double t = (i + 0.3) / leaves, a = b.phase + i * golden;
    const double reach = 0.86 * sqrt(1 - t) * (0.88 + 0.2 * b.rng());
    const V3 at = polar(a, reach, 0.24 + 0.5 * t + 0.12 * b.random());
    addPetiole(b, polar(a + 0.3, 0.38 * sqrt(1 - t)), at, 0.016, (b.base * 1.2).lerp(Colour("#a0555a"), 0.15),
               {.cols = 5, .sheath = 0.4});
    const V3 dir = polar(a + 0.35 * b.random(), 1, -0.06 + 0.55 * t).normalized();
    const double length = 0.78 * (0.85 + 0.25 * b.rng());
    addLamina(b, at, dir, length, b.varied(b.base.lerp(b.accent, 0.2)),
              {.outline = [](double y, double, double) -> Rim {
                 return {y + 0.02 * (1 - y), 0.31 * pow(sin(PI * pow(y, 0.85)), 0.55)};
               },
               .rows = 21, .cols = 8, .droop = 0.14, .fold = 0.18, .quilt = 0.008,
               // Veins sweep forward from the midrib. Rows close up around each one.
               .row = [](int j) { return (j % 3 == 1 ? j - 0.72 : j % 3 == 2 ? j + 0.72 : j) / 21; },
               .axis_row = [](double y) { return y - 0.15 * pow(sin(PI * y), 0.8); },
               .paint = [&](double, double x, const Colour& c, int j) {
                 const double q = abs(x);
                 if (q < 0.03) return pale.lerp(red, 0.3);
                 if (j % 3 == 0 && q < 0.95) return red;
                 // Dark velvet between the pale centre and the lighter margin.
                 return q < 0.25 ? pale : q < 0.75 ? dark : c.lerp(dark, 0.35);
               }});
  }
}

// --- Torch ginger and screw pine ----------------------------------------------

// Two whorls of broad reflexed bracts, then tight scales on a waxy cone.
void addTorch(Brush& b, const V3& at, double a) {
  const Colour pink("#ffd9d8"), throat = b.accent * 0.72;
  const V3 axis = polar(a, 0.12, 1).normalized(), side = polar(a + PI / 2), front = side.cross(axis);
  addCorolla(b, at, 0.118, b.accent,
             {.axis = axis, .petals = 7, .cup = -0.12, .width = 0.36, .throat = throat, .curl = 0.5});
  addCorolla(b, at + axis * 0.012, 0.094, b.accent,
             {.axis = axis, .petals = 8, .cup = 0.22, .width = 0.32, .throat = throat, .curl = 0.5, .spin = 1});
  b.bead(at + axis * 0.032, 0.037, 0.056, b.accent * 0.7, {.axis = axis, .rows = 6, .cols = 10});
  for (int k = 0; k < 48; k++) {
    const double t = (k + 0.5) / 48, q = k * golden, r = 0.043 * sqrt(max(0.0, 1 - pow(0.96 * t, 2.4)));
    const V3 out = front * cos(q) + side * sin(q);
    const V3 dir = (out * (0.55 * (1 - t) + 0.12) + axis * (0.8 - 0.35 * t) + out * (-0.7 * t * t)).normalized();
    b.blade(at + axis * (0.012 + 0.074 * t) + out * (r * 0.86), dir, 0.036 * (1 - 0.4 * t), 0,
            0.0125 * (1 - 0.25 * t), b.accent,
            {.rows = 3, .cols = 4, .tile = 3, .arch = 0.003, .fold = 0.2, .power = 0.4, .flare = 0.3,
             .paint = [&](double y, double x, const Colour& c) {
               return c.lerp(pink, 0.35 * pow(abs(x), 6)) * (1.02 + 0.08 * y);
             },
             .axis = out});
  }
}

// Leafy canes with leaves in two rows stand beside the bare stalks of the flowers.
void ginger(Brush& b) {
  for (int i = 0; i < 7; i++) {
    const double a = b.phase + i * golden, h = 0.98 - 0.22 * b.rng() * (i ? 1 : 0), lean = 0.1 + 0.2 * sqrt(i / 7.0);
    const V3 foot = polar(a, 0.17 * sqrt((i + 0.4) / 7));
    const auto path = [&](double t) { return foot + polar(a, lean * pow(t, 1.8), h * t); };
    b.sweep(path, [](double t) { return 0.0125 * (1 - 0.6 * t); }, b.base.lerp(Colour("#8d8a4d"), 0.3),
            {.rows = 9, .cols = 6, .tile = 3});
    const double rank = a + PI / 2 + 0.5 * b.random();
    for (int j = 0; j < 11; j++) {
      const double t = 0.3 + 0.7 * j / 10.5, length = 0.27 * (0.75 + 0.5 * sin(PI * (j + 1) / 13));
      const double angle = rank + j % 2 * PI + 0.12 * b.random();
      const Colour tint = b.varied(b.base);
      b.blade(path(t), angle, length * 0.86, length * (0.3 + 0.75 * t * t), 0.029, tint,
              {.rows = 8, .cols = 4, .arch = length * 0.2, .fold = 0.4, .twist = 0.2 * b.random(), .power = 0.6,
               .paint = [](double, double x, const Colour& c) { return abs(x) < 0.05 ? c * 1.3 : c; }});
    }
  }
  for (int i = 0; i < 4; i++) {
    const double a = b.phase + 1 + i * 1.62;
    const V3 at = polar(a, 0.3 + 0.03 * i, 0.52 + 0.075 * i);
    addPetiole(b, polar(a, 0.14), at, 0.0105, b.base.lerp(b.accent, 0.18), {.bow = 0.03, .taper = 0.9});
    addTorch(b, at, a);
  }
}

// Screw pine. The trunk forks, every branch ends in a spiral tuft of stiff toothed straps, and stilt roots run down
// into the soil.
void pandanus(Brush& b) {
  const Colour bark("#9a8567"), root("#7a6248"), thorn("#c8b277");
  const auto ring = [](double t, double a, const Colour& c, const V3&) {
    return c * (0.93 + 0.11 * cos(70 * t) + 0.05 * cos(4 * a));
  };
  const auto trunk = [&](double t) { return polar(b.phase, 0.05 * sin(2.4 * t), 0.44 * t); };
  b.sweep(trunk, [](double t) { return 0.036 * (1 - 0.15 * t); }, bark,
          {.rows = 18, .cols = 11, .tile = 3, .paint = ring});
  for (int j = 0; j < 13; j++) {
    const double from = trunk(0.2 + 0.36 * b.rng()).y, reach = 0.09 + 0.6 * from * (0.8 + 0.4 * b.rng());
    b.sweep([&](double t) {
      return polar(j * golden, 0.02 + reach * pow(sin(t * PI * 0.5), 0.9), from * (1 - pow(t, 1.35)));
    }, [](double t) { return 0.0125 * (1 - 0.1 * t); }, bark.lerp(root, b.rng() * 0.6),
            {.rows = 7, .cols = 6, .tile = 3, .paint = ring});
  }
  for (int k = 0; k < 5; k++) {
    const double a = b.phase + k * golden, reach = k ? 0.26 + 0.05 * b.random() : 0.05;
    const V3 from = trunk(k ? 0.8 + 0.05 * k : 1), top = polar(a, reach, k ? 0.66 + 0.06 * b.random() : 0.8);
    const auto path = [&](double t) { return from.lerp(top, t) + polar(a) * (0.05 * sin(PI * t)); };
    b.sweep(path, [](double t) { return 0.025 - 0.004 * t; }, bark, {.rows = 9, .cols = 9, .tile = 3, .paint = ring});
    const int straps = b.close ? 48 : 38;
    for (int i = 0; i < straps; i++) {
      const double t = double(i) / straps, length = 0.36 * (1 - 0.35 * t) * (0.92 + 0.14 * b.rng());
      const double pitch = -0.35 + 3 * pow(t, 1.35), along = length / sqrt(1 + pitch * pitch);
      b.blade(path(1) + upward * (-0.035 * (1 - t)), i * 2.02 + k, along, along * pitch - length * 0.2 * (1 - t),
              0.0155, b.varied(b.base.lerp(b.accent, 0.25 * t)),
              {.rows = 9, .cols = 4, .arch = length * 0.16, .fold = 0.85, .power = 0.3, .flare = -1.25,
               .edge = [](double u, double x) {
                 return abs(x) > 0.9 && int(rounded(u * 9)) % 2 ? 1.1 : 1;
               },
               .paint = [&](double, double x, const Colour& c) { return abs(x) > 0.9 ? c.lerp(thorn, 0.35) : c; }});
    }
  }
}

}  // namespace

Form tropicForm(const Row& nature) {
  if (!nature.is("kind", "tropical")) return nullptr;
  const std::string_view f = nature.text("form");
  if (std::ranges::find(aroids, f, &Aroid::form) != std::end(aroids)) return aroid;
  if (f == "banana") return banana;
  if (f == "bromeliad" || f == "vase") return vase;
  if (f == "paradise") return paradise;
  if (f == "peace") return peace;
  if (f == "croton") return croton;
  if (f == "prayer") return prayer;
  if (f == "ginger") return ginger;
  return f == "pandanus" ? pandanus : nullptr;
}

}  // namespace treegen
