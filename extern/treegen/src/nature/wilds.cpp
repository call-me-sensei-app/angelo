// Wild plants of shores and mountains, sugarcane and the polka dot plant. Ported from nature/wilds.js.
#include "nature/forms.hpp"
#include "nature/parts.hpp"

namespace treegen {

using std::abs, std::cos, std::floor, std::max, std::min, std::pow, std::sin, std::sqrt;

namespace {

const Colour white;

void vellozia(Brush& b) {
  constexpr int rings = 11;
  const Colour bark("#7a6a58"), violet = b.accent.lerp(Colour("#cdb8ff"), 0.25);
  const Colour green = b.base.lerp(Colour("#86a046"), 0.25), filament("#e6a51e"), anther("#f7cf3b"), style("#e8cf4a");
  for (int i = 0; i < b.count; i++) {
    const double a = b.phase + i * golden, h = 0.2 + 0.26 * b.rng(), r = 0.16 * sqrt(double(i) / b.count);
    const auto path = [&](double t) { return polar(a, r + 0.13 * t * t * (0.4 + r * 5), h * t); };
    // Broken leaf bases ring the stem like overlapping scales.
    b.sweep(path, [](double t) { return 0.026 * (0.92 + 0.3 * std::fmod(t * rings, 1)) * (1 - 0.15 * t); }, bark,
            {.rows = rings * 2, .cols = 8, .paint = [](double t, double x, const Colour& c, const V3&) {
               return c * (0.62 + 0.5 * std::fmod(t * rings, 1) + 0.12 * cos(5 * x + floor(t * rings) * 2));
             }});
    const V3 top = path(1);
    for (int j = 0; j < 30; j++) {
      const double q = j / 30.0, length = (0.4 - 0.1 * q) * (0.85 + 0.25 * b.rng());
      addSheet(b, top + upward * (0.02 * q), a + j * golden, length, b.width * 0.62, b.varied(green, 0.3),
               {.from = 1.35 - 1.15 * q, .to = 2.35 - 1.7 * q, .widest = 0.2, .narrow = 0.9, .tip = 1, .cup = 0,
                .fold = 0.42, .cols = 2, .rows = 7});
    }
    for (int k = 0; k < (i % 3 ? 1 : 2); k++) {
      const double d = a + 2.1 * k + b.random();
      const V3 end = top + polar(d, 0.075, 0.3 + 0.05 * k), axis = polar(d, 0.75, 0.75).normalized();
      b.sweep([&](double t) { return top.lerp(end, t) + polar(d) * (-0.015 * sin(PI * t)); }, 0.0055, b.base,
              {.rows = 4, .cols = 5});
      addFlower(b, end, 0.15, violet, {{3, 0.7, 1.55, 1, 0.15}, {3, 0.6, 1.4, 0.95, 0.165}},
                {.axis = axis, .tip = 0.95, .cup = 0.25, .stalk = 0.13, .petal = [](SheetStyle& o) {
                   o.narrow = 0.35, o.widest = 0.5, o.rows = 8;
                   o.paint = [](double t, double x, const Colour& c) {
                     return c.lerp(white, max(0.0, 0.45 - t) + 0.15 * (abs(x) < 0.2 ? 1 : 0));
                   };
                 }});
      addStamens(b, end, axis, 18, 0.026, 0.045, filament, {.anther = anther, .width = 0.0032});
      addHair(b, [&](double t) { return end + axis * (0.062 * t); }, 0.005, style, {.rows = 1, .taper = 0});
    }
  }
}

// Flowering spikes packed in pale wool. Dry bracts fold back from it and dark blue-green flowers look out between them.
void puya(Brush& b) {
  const bool is_narrow = b.form == "hamata";
  const Colour dry("#94765a"), wool = b.accent.lerp(Colour("#cfc5b2"), is_narrow ? 0.72 : 0.78);
  const Colour teal(is_narrow ? "#28506b" : "#2f7391"), thorn("#c9a57a"), pollen("#e08a2c");
  const Colour green = b.base.lerp(Colour("#7c9a4a"), is_narrow ? 0.12 : 0.3);
  for (int i = 0; i < b.count; i++) {
    const double t = (i + 0.5) / b.count, length = (is_narrow ? 0.29 : 0.38) * (0.84 + 0.2 * b.rng());
    const double from = 1.72 - 1.45 * t + 0.05 * b.random();
    addSheet(b, polar(b.phase, 0.004, 0.05) + upward * (0.03 * t), b.phase + golden * i, length, b.width * 0.95,
             t < 0.16 ? dry : green,
             {.from = min(from, 1.62), .to = from + 0.28, .widest = 0.08, .narrow = 1, .tip = 1.05, .cup = 0.1,
              .fold = 0.4, .tooth = 0.26, .rows = b.close ? 22 : 15,
              .paint = [&](double, double x, const Colour& c) { return abs(x) == 1 ? c.lerp(thorn, 0.45) : c; }});
  }
  const double from = is_narrow ? 0.4 : 0.48, r = is_narrow ? 0.034 : 0.058;
  const auto axis = [&](double t) { return polar(b.phase, 0.004 + 0.02 * t, 0.05 + 0.95 * t); };
  b.sweep([&](double t) { return axis(t * (from + 0.1)); },
          [&](double t) { return (is_narrow ? 0.014 : 0.021) - 0.006 * t; }, dry.lerp(wool, 0.3),
          {.rows = 9, .cols = 8});
  // The stalk below the head carries clasping bracts too.
  for (int i = 0; i < 22; i++) {
    const double a = b.phase + i * golden;
    addSheet(b, axis(0.1 + (from - 0.1) * i / 22) + polar(a) * 0.012, a, 0.085, 0.011, dry,
             {.from = 0.12, .to = 0.55, .widest = 0.1, .narrow = 1, .tip = 1, .cup = 0.5, .cols = 2, .rows = 4});
  }
  const auto spike = [&](double t) { return axis(from + (1 - from) * t); };
  const auto body = [&](double t) {
    const double end = max(0.0, (t - (is_narrow ? 0.72 : 0.84)) / (is_narrow ? 0.281 : 0.161));
    return r * (is_narrow ? 0.92 - 0.35 * t : 0.8 + 0.3 * t) * sqrt(max(0.0, 1 - end * end)) * min(1.0, 0.55 + 4 * t);
  };
  b.sweep(spike, [&](double t) { return body(t) * (1 + 0.07 * sin(60 * t)); }, wool,
          {.rows = 20, .cols = 12, .tile = 2, .paint = [](double t, double x, const Colour& c, const V3&) {
             return c * (0.8 + 0.2 * square(cos(9 * x + 47 * t)));
           }});
  const int n = is_narrow ? 170 : 165;
  const double size = r * (is_narrow ? 0.9 : 0.62);
  for (int i = 0; i < n; i++) {
    const double t = 0.02 + 0.95 * (i + 0.5) / n, a = b.phase + i * golden;
    const V3 root = spike(t) + polar(a) * (body(t) * 0.9);
    addSheet(b, root + upward * (-0.2 * size), a, size, size * 0.3, dry.lerp(wool, 0.35 * b.rng()),
             {.from = 0.6, .to = 1.9, .widest = 0.2, .narrow = 0.9, .tip = 1, .cup = 0.35, .cols = 2, .rows = 3});
    // Loose woolly hairs blur the edge of the spike.
    for (int k = 0; k < 4; k++) {
      const double turn = 0.6 * b.random(), rise = 0.7 * b.random(), across = b.random(), up = b.random();
      const V3 d = polar(a + turn, 1, rise), along = polar(a + PI / 2, across, up);
      addHair(b, [&](double s) { return root + d * (size * 0.75 * s) + along * (size * 0.45 * s * s); }, size * 0.2,
              wool, {.rows = 1, .tilt = b.rng() * PI, .taper = 0.85, .tile = 2});
    }
    if (i % 3 == 0 || t > 0.93) continue;
    const V3 out = polar(a, 0.92, 0.42).normalized(), mouth = root + out * (size * 0.12);
    for (int k = 0; k < 3; k++) {
      const double q = k * tau / 3 + i;
      addSheet(b, mouth, awayFrom(out, polar(a + PI / 2, cos(q), sin(q))), size * 0.72, size * 0.24, teal,
               {.axis = out, .from = 0.12, .to = 0.95, .widest = 0.5, .narrow = 0.8, .tip = 0.55, .cup = 0.7,
                .tile = 2, .cols = 2, .rows = 3, .light = {0.65, 1.15}});
    }
    addHair(b, [&](double s) { return mouth + out * (size * 0.8 * s); }, size * 0.13, pollen,
            {.rows = 1, .taper = -0.4});
  }
}

// A hard cushion of small rosettes.
void plantago(Brush& b) {
  const Mound surface =
      addMound(b, 1.05, 0.3, b.base.lerp(Colour("#3d3a22"), 0.12), {.bumps = 0.035, .rows = 9, .cols = 30});
  const int n = int(rounded(b.count * 3.1));
  const Cover spread(n, 1.05, 0.3);
  for (int i = 0; i < n; i++) {
    const double a = b.phase + i * golden, q = spread(i) * 0.99;
    const V3 at = surface(a, q), axis = polar(a, 1.1 * pow(q, 4) + 0.05 * b.random(), 1).normalized();
    const double size = 0.112 * (0.86 + 0.25 * b.rng());
    const Colour tint = b.varied(b.base.lerp(b.accent, 0.1 + 0.25 * b.rng()), 0.35);
    for (int k = 0; k < 17; k++) {
      const double s = k / 17.0, length = size * (1 - 0.45 * s);
      const V3 dir = (awayFrom(axis, polar(i + k * golden)) + axis * (0.12 + 1.5 * s * s)).normalized();
      const V3 root = at + axis * (0.012 + 0.016 * s);
      addHair(b, [&](double t) { return root + dir * (length * t); }, size * 0.25, tint.lerp(b.accent, 0.5 * s),
              {.tilt = 0.25 * b.random(), .taper = 0.8, .tile = 1});
    }
  }
}

// Long rooting runners, notched goat-foot leaves held up on stalks and flowers singly along the stem instead of piled
// on the crown.
void beachGlory(Brush& b) {
  const Colour lush = b.base.lerp(Colour("#8fae3c"), 0.3), stalk = b.base.lerp(Colour("#a56a50"), 0.4);
  const Colour throat("#a02f8c"), star = b.accent.lerp(Colour("#a8328f"), 0.55);
  for (int i = 0; i < b.count; i++) {
    const double a = b.phase + i * golden, reach = 1.35 + 0.65 * b.rng();
    const auto path = [&](double t) {
      return polar(a + 0.4 * sin(2.2 * t + i), 0.04 + reach * t, 0.022 + 0.02 * square(sin(9 * t + i)));
    };
    b.sweep(path, [](double t) { return 0.0135 - 0.006 * t; }, b.base.lerp(Colour("#9a5a48"), 0.5),
            {.rows = 12, .cols = 5});
    for (int k = 0; k < 9; k++) {
      const V3 at = path((k + 0.6) / 9.1);
      const double d = a + (k % 2 ? 1 : -1) * (0.95 + 0.4 * b.rng());
      const V3 end = at + polar(d, 0.09, 0.13 + 0.13 * b.rng());
      addHair(b, [&](double t) { return at.lerp(end, t) + polar(d) * (0.02 * sin(PI * t)); }, 0.012, stalk,
              {.taper = 0.2});
      const double size = 0.155 * (1 - 0.3 * pow(k / 9.0, 3)) * (0.85 + 0.25 * b.rng());
      const Colour tint = b.varied(lush, 0.35);
      addFan(b, end, d, size, tint,
             {.lobes = 2, .depth = 0.24, .teeth = 1, .tooth = 0, .span = 2.95, .tilt = 1.15 + 0.35 * b.random(),
              .droop = -0.12, .pleat = 0.02, .rows = 3, .basal = 0.72, .round = 0.55, .seg = 8});
      if ((k + 2 * i) % 7 != 3) continue;
      const V3 top = at + polar(d + 2.4, 0.06, 0.25 + 0.1 * b.rng()), axis = polar(d + 2.1, 0.8, 0.85).normalized();
      addHairBetween(b, at, top, 0.011, b.base, {.tilt = 0.7, .taper = 0.1});
      for (int s = 0; s < 5; s++)
        addSheet(b, top, s * tau / 5, 0.035, 0.013, b.base,
                 {.axis = axis, .from = 0.75, .to = 0.25, .tip = 0.8, .cols = 2, .rows = 2});
      addFunnel(b, top, axis, 0.2, 0.135, b.accent.lerp(white, 0.12), {.throat = throat, .star = star});
    }
  }
}

// Trailing red stems with spaced pairs of plump leaves. Starry flowers face the sky from the leaf axils.
void purslane(Brush& b) {
  const Colour red("#b4483f"), green = b.base.lerp(Colour("#8fae4a"), 0.25);
  const Colour petal = b.accent.lerp(Colour("#ffc4dd"), 0.3), filament = b.accent.lerp(Colour("#8c2f6b"), 0.35);
  const auto addLeaves = [&](const Brush::Path& path, int n, double scale) {
    for (int k = 0; k < n; k++) {
      const double t = (k + 0.9) / n;
      const V3 at = path(min(1.0, t)), heading = path(min(1.0, t + 0.03)) - path(max(0.0, t - 0.03));
      const double a = std::atan2(heading.z, heading.x);
      for (const int s : {-1, 1}) {
        const double turn = a + s * (1.15 - 0.45 * t) + (k % 2 ? 0.25 * s : 0);
        const V3 d = polar(turn, 0.8, 0.45 + 0.5 * b.rng() + 0.5 * pow(t, 4)).normalized();
        const double length = 0.17 * scale * (0.85 + 0.3 * b.rng()) * (1 - 0.35 * pow(t, 5));
        b.bead(at + d * (length * 0.52), length * 0.135, length * 0.52, b.varied(green, 0.4),
               {.axis = d, .rows = 6, .cols = 6, .depth = 0.6, .tile = 2,
                .shape = [](double z, double) { return 1 + 0.42 * z; },
                .paint = [&](double y, double, const Colour& c, const V3&) {
                  return (c * (0.85 + 0.25 * y)).lerp(red, 0.35 * pow(y, 7));
                }});
      }
      if ((k + 1) % 4 || t > 0.95) continue;
      const V3 axis = polar(a + b.random(), 0.22, 1).normalized(), top = at + axis * 0.13;
      addHairBetween(b, at, top, 0.012, b.base, {.rows = 1, .taper = 0.1});
      addFlower(b, top, 0.092, petal, {{5, 0.85, 1.45, 1, 0.3}},
                {.axis = axis, .tip = 0.95, .cup = 0.25, .stalk = 0.22, .petal = [](SheetStyle& o) {
                   o.rows = 5, o.cols = 2, o.narrow = 0.65, o.widest = 0.4;
                 }});
      addStamens(b, top, axis, 16, 0.036, 0.034, filament, {.width = 0.0045, .inner = 0.35});
    }
  };
  for (int i = 0; i < b.count; i++) {
    const double a = b.phase + i * golden, reach = 0.9 + 0.55 * b.rng();
    const auto path = [&](double t) {
      return polar(a + 0.42 * sin(2.6 * t + i), 0.03 + reach * t,
                   0.022 + 0.022 * square(sin(8 * t + i)) + 0.13 * pow(t, 5));
    };
    b.sweep(path, [](double t) { return 0.017 - 0.008 * t; }, red, {.rows = 11, .cols = 6});
    addLeaves(path, 9, 1);
    for (int k = 0; k < 2; k++) {
      const V3 root = path(0.3 + 0.27 * k);
      const double d = a + (k ? -0.8 : 0.85), length = 0.38 + 0.15 * b.rng();
      const auto side = [&](double t) {
        return root + polar(d) * (length * t * (1 - 0.15 * t)) + upward * (0.2 * t * t);
      };
      b.sweep(side, [](double t) { return 0.0125 - 0.005 * t; }, red, {.rows = 5, .cols = 5});
      addLeaves(side, 4, 0.92);
    }
  }
}

// Small fine-textured domes rest on a ruff of stiff silvery spines.
void seaHolly(Brush& b) {
  const Colour silver = b.base.lerp(Colour("#dfe8e4"), 0.5), steel = b.accent.lerp(Colour("#9fb6da"), 0.3);
  const auto addSpiny = [&](const V3& at, double d, double length, double from, const Colour& colour, int rows) {
    addSheet(b, at, d, length, length * 0.42, colour,
             {.from = from, .to = from + 0.5, .narrow = 0.35, .tip = 0.75, .cup = 0.08, .fold = 0.2, .wave = 0.16,
              .tooth = 0.55, .bite = 1.6, .rows = rows, .rib = 0.34,
              .paint = [&](double, double x, const Colour& c) { return c.lerp(silver, 0.55 * pow(abs(x), 4)); }});
  };
  for (int i = 0; i < b.count; i++) {
    const double a = b.phase + i * golden, h = 0.66 + 0.14 * b.rng(), r = 0.3 * sqrt((i + 0.3) / b.count);
    // Stems sprawl from the crown, then turn up towards the light.
    const auto path = [&](double t) {
      return polar(a + 0.3 * sin(3 * t + i), 0.03 + r * sin(1.5 * t), h * t * (0.72 + 0.28 * t));
    };
    b.sweep(path, [](double t) { return 0.0135 - 0.006 * t; }, b.base.lerp(steel, 0.12), {.rows = 7, .cols = 6});
    for (int j = 0; j < 6; j++) {
      const double d = a + j * golden;
      const V3 at = path(0.04 + 0.11 * j), end = at + polar(d, 0.07, 0.05);
      addHairBetween(b, at, end, 0.011, b.base, {.rows = 1, .taper = 0.1});
      addSpiny(end, d, 0.21 - 0.012 * j, 0.95 + 0.25 * b.random(), b.base.lerp(silver, 0.35), 11);
    }
    for (int j = 0; j < 4; j++) {
      const double d = a + 0.7 + j * golden, size = j ? 1.12 : 1.4;
      const V3 root = path(j ? 0.6 + 0.11 * j : 1);
      const V3 top = root + (j ? polar(d, 0.17, 0.1 + 0.13 * b.rng()) : polar(d, 0.02, 0.11));
      b.sweep([&](double t) { return root.lerp(top, t) + polar(d) * (0.02 * sin(PI * t)); }, 0.0062,
              b.base.lerp(steel, 0.4), {.rows = 3, .cols = 5});
      for (int k = 0; k < 6; k++)
        addSpiny(top, d + k * tau / 6, 0.098 * size, 1.15 + 0.2 * b.random(), silver.lerp(steel, 0.3), 7);
      const V3 head = top + upward * (0.03 * size);
      b.bead(head, 0.027 * size, 0.034 * size, steel * 0.75, {.rows = 5, .cols = 8});
      for (int k = 0; k < 64; k++) {
        const double y = 1 - 1.72 * (k + 0.5) / 64, out = sqrt(1 - y * y);
        const V3 e = polar(k * golden, out, y), from = head + polar(k * golden, 0.026 * out, 0.033 * y) * size;
        addHair(b, [&](double t) { return from + e * (0.0145 * size * t); }, 0.0085 * size,
                steel.lerp(white, 0.35 * b.rng()), {.rows = 1, .tilt = double(k), .taper = 0.7, .tile = 2});
      }
    }
  }
}

// Soft oval leaves in pairs. The pink splashes come from noise fixed to each blade, so no two match and none reaches
// the green veins.
void polkaDot(Brush& b) {
  const Colour pink = b.accent.lerp(Colour("#ffc2d6"), 0.35), green = b.base.lerp(Colour("#4f8a45"), 0.35);
  const auto addSpotted = [&](const V3& at, double d, double length, double from, bool is_young) {
    const double s1 = b.rng() * 20, s2 = b.rng() * 20;
    addSheet(b, at, d, length, length * 0.33, green,
             {.from = from, .to = from + 0.75, .widest = 0.42, .narrow = 0.4, .tip = 0.8, .cup = 0.1, .fold = 0.12,
              .cols = 10, .rows = 15, .light = {0.92, 1.05}, .rib = 0,
              .paint = [&](double t, double x, const Colour& c) {
                // Three crossed waves give round freckles. The slow ones vary their size.
                const double p = 33 * (t + 0.03 * sin(9 * x + s2)), w = 10 * (x + 0.08 * sin(11 * t + s1));
                const double spot = sin(p + s1) + sin(w - p / 2 + s2) + sin(-w - p / 2 + s1 + s2) +
                                    0.7 * sin(7 * t + 3 * x + s2);
                const bool is_vein = abs(x) < 0.1 || abs(sin(16 * t - 5.5 * abs(x))) < 0.17;
                return c.lerp(pink, is_vein ? 0.05 : spot > (is_young ? -0.1 : 0.25) ? 0.92 : 0.1);
              }});
  };
  const int stems = b.count + 3;
  for (int i = 0; i < stems; i++) {
    const double a = b.phase + i * golden, q = sqrt(double(i) / stems), h = 0.92 - 0.38 * q * q - 0.1 * b.rng();
    const auto path = [&](double t) { return polar(a, 0.04 + 0.34 * q * pow(t, 1.3), h * t); };
    b.sweep(path, [](double t) { return 0.0125 - 0.006 * t; }, b.base.lerp(Colour("#8d5a63"), 0.35),
            {.rows = 6, .cols = 5});
    for (int j = 0; j < 6; j++) {
      const V3 at = path(min(1.0, 0.24 + 0.15 * j));
      const bool is_last = j == 5;
      for (const double s : {0.0, PI}) {
        const double d = a + s + j * PI / 2 + 0.25 * b.random();
        const V3 end = at + polar(d, 0.035, 0.022);
        addHairBetween(b, at, end, 0.007, b.base, {.rows = 1, .taper = 0.1});
        const double length = (is_last ? 0.13 : 0.19) * (0.85 + 0.25 * b.rng());
        addSpotted(end, d, length, is_last ? 0.55 : 0.95 + 0.25 * b.random(), j > 3);
      }
    }
  }
}

void sugarcane(Brush& b) {
  constexpr int joints = 11;
  const Colour straw = b.accent.lerp(Colour("#b59a66"), 0.5), green = b.base.lerp(Colour("#4f8a35"), 0.45);
  const Colour wax("#a58d8a"), violet("#7b4a52"), band("#ddd6c8");
  for (int i = 0; i < b.count; i++) {
    const double a = b.phase + i * golden, h = i ? 0.56 + 0.16 * b.rng() : 0.72, r = 0.17 * sqrt(double(i) / b.count);
    const auto path = [&](double t) { return polar(a, r + 0.12 * (0.3 + r * 4) * t * t, h * t); };
    const Colour waxy = b.base.lerp(wax, 0.45 + 0.3 * b.rng()), tint = waxy.lerp(violet, 0.2 * b.rng());
    // Each joint is a dark ring under a pale waxy band.
    b.sweep(path, [&](double t) {
      return b.width * (1 - 0.35 * t) * (1 + 0.12 * pow(abs(cos(PI * t * joints)), 14));
    }, tint, {.rows = joints * 4, .cols = 8, .tile = 1, .paint = [&](double t, double, const Colour& c, const V3&) {
                const double s = std::fmod(t * joints, 1);
                return s < 0.12 || s > 0.97 ? c * 0.6 : c.lerp(band, s > 0.72 ? 0.5 : 0.08);
              }});
    for (int k = 0; k < 15; k++) {
      const bool is_dead = k < 3;
      const double d = a + k * PI + 0.5 * b.random();
      const double length = (is_dead ? 0.3 : 0.42 + 0.1 * b.rng()) * (k > 12 ? 0.8 : 1);
      const Colour leaf = is_dead ? straw : b.varied(green, 0.35);
      const double from = is_dead ? 1.2 : 0.72 - 0.55 * (k / 14.0), to = is_dead ? 3 : from + 1.15 + 0.75 * b.rng();
      const double curve = 0.12 * b.random(), twist = 0.7 * b.random();
      addSheet(b, path(0.5 + 0.5 * k / 14), d, length, 0.0155, leaf,
               {.from = from, .to = to, .widest = 0.3, .narrow = 0.75, .tip = 1.1, .cup = 0, .fold = 0.32,
                .twist = twist, .curve = curve, .rows = 10, .rib = 0.5});
    }
  }
}

// Arum with a banana-like false stem of clasping green sheaths, long stalks and great upright arrowheads.
void typhonodorum(Brush& b) {
  const Colour sheath = b.base.lerp(Colour("#a8b96a"), 0.5), dry("#8f7350");
  const Colour green = b.base.lerp(Colour("#5f9a3a"), 0.35), rib = b.accent.lerp(Colour("#dfe6a8"), 0.4);
  const auto trunk = [&](double t) { return polar(b.phase, 0.012 * sin(3 * t), 0.34 * t); };
  // Slanting sheath edges wind up the stem. Dead ones brown the base.
  b.sweep(trunk, [](double t) { return 0.074 - 0.03 * t + 0.012 * pow(1 - t, 6); }, sheath,
          {.rows = 12, .cols = 14, .tile = 1,
           .sculpt = [](const V3& place, const V3& centre, double t, double a) {
             return centre + (place - centre) * (1 + 0.12 * pow(max(0.0, sin(a + 14 * t)), 5));
           },
           .paint = [&](double t, double x, const Colour& c, const V3&) {
             return c.lerp(dry, max(0.0, 0.85 - 3.4 * t)) * (0.86 + 0.16 * sin(x + 14 * t));
           }});
  for (int k = 0; k < 7; k++) {
    const double a = b.phase + k * golden;
    addSheet(b, polar(a, 0.055, 0.05 + 0.02 * k), a, 0.15, 0.03, dry,
             {.from = 0.5, .to = 2.7, .widest = 0.2, .narrow = 1, .tip = 0.9, .cup = 0.4, .wave = 0.15, .rows = 6});
  }
  for (int i = 0; i < b.count; i++) {
    const double q = (i + 0.5) / b.count, a = b.phase + i * golden, open = 1.05 - 0.92 * q;
    const double length = 0.2 + 0.1 * q + 0.04 * b.rng();
    const V3 root = trunk(0.62 + 0.36 * q) + polar(a, 0.02);
    const auto path = [&](double t) {
      return root + polar(a) * (length * sin(open) * t * (0.55 + 0.6 * t)) + upward * (length * cos(open * 0.75) * t);
    };
    b.sweep(path, [](double t) { return 0.021 - 0.011 * t; }, sheath, {.rows = 7, .cols = 7, .tile = 1});
    const double direction = a + 0.15 * b.random(), size = 0.36 + 0.06 * b.rng();
    addSheet(b, path(1), direction, size, 0.155, b.varied(green, 0.3),
             {.from = open + 0.02, .to = open + 0.55 + 0.35 * (1 - q), .widest = 0.14, .narrow = 0.97, .tip = 0.95,
              .cup = 0.1, .fold = 0.16, .back = 0.5, .corner = 1.1, .wave = 0.045, .waves = 5, .cols = 10,
              .rows = 14, .rib = 0.1, .paint = [&](double t, double x, const Colour& c) {
                return abs(x) < 0.09 ? c.lerp(rib, 0.75) : c * (1 + 0.07 * cos(40 * t - 14 * abs(x)));
              }});
  }
  // One white spathe wraps its spadix among the inner stalks.
  const double d = b.phase + 1.2;
  const V3 foot = trunk(0.95), top = foot + polar(d, 0.09, 0.13);
  b.sweep([&](double t) { return foot.lerp(top, t); }, 0.013, sheath, {.rows = 4, .cols = 6});
  b.sweep([&](double t) { return top + upward * (0.17 * t); }, [](double t) { return 0.009 * (1 - 0.7 * t * t); },
          Colour("#e9cf8e"), {.rows = 5, .cols = 6, .tile = 2});
  addSheet(b, top + polar(d + PI) * 0.012, d + PI, 0.25, 0.05, Colour("#fbf8ea"),
           {.from = 0.3, .to = -0.25, .widest = 0.35, .narrow = 0.7, .tip = 0.95, .cup = 0.75, .tile = 2, .cols = 6,
            .rows = 10, .light = {0.9, 1.04}});
}

// Leafless stems branch into flat arching sprays. Papery funnels line the upper side of every twig above a rosette of
// long spoon-shaped leaves.
void limonium(Brush& b) {
  constexpr int leaves = 22;
  for (int i = 0; i < leaves; i++) {
    const double a = b.phase + i * golden, q = (i + 0.5) / leaves;
    const Colour tint = b.varied(b.base, 0.3);
    addSheet(b, polar(a, 0.02, 0.01), a, 0.42 - 0.12 * q, 0.056, tint,
             {.from = 0.35 + 0.6 * (1 - q), .to = 1.5 + 0.25 * b.random(), .widest = 0.68, .narrow = 0.12,
              .cup = 0.12, .fold = 0.14, .wave = 0.06, .rows = 8, .rib = 0.3});
  }
  const Colour green = b.base.lerp(Colour("#8a8a5a"), 0.3), bract = b.base.lerp(Colour("#a8596a"), 0.6);
  const Colour heart = b.accent.lerp(white, 0.55);
  for (int i = 0; i < b.count; i++) {
    const double a = b.phase + 0.6 + i * golden, h = 0.78 + 0.22 * b.rng(), r = 0.36 * sqrt((i + 0.2) / b.count);
    const auto path = [&](double t) { return polar(a + 0.12 * sin(5 * t + i), 0.02 + r * pow(t, 1.3), h * t); };
    b.sweep(path, [](double t) { return 0.0085 * (1 - 0.65 * t); }, green, {.rows = 8, .cols = 5});
    for (int j = 0; j < 8; j++) {
      const double t = 0.42 + 0.083 * j, d = a + j * golden, reach = 0.27 * (1.2 - 0.75 * t);
      const V3 root = path(t);
      const auto arm = [&](double s) {
        return root + polar(d) * (reach * s) + upward * (0.17 * s * (1 - 0.35 * s));
      };
      addHair(b, arm, 0.007, green, {.rows = 3, .taper = 0.4});
      for (int k = 0; k < 4; k++) {
        const V3 from = arm(k ? 0.35 + 0.2 * k : 0.98);
        const double e = d + (k ? (k % 2 ? 0.75 : -0.75) : 0) + 0.2 * b.random(), length = 0.1 + 0.035 * b.rng();
        const auto twig = [&](double s) {
          return from + polar(e) * (length * s) + upward * (length * (0.75 * s - 0.4 * s * s));
        };
        addHair(b, twig, 0.0045, green, {.rows = 3, .taper = 0.3});
        for (int n = 0; n < 8; n++) {
          const V3 at = twig(0.12 + 0.125 * n), axis = polar(e + (n % 2 ? 0.9 : -0.9), 0.55, 1).normalized();
          const V3 mouth = at + axis * 0.015;
          addHair(b, [&](double s) { return at.lerp(mouth, s * 1.05); }, 0.008, bract,
                  {.rows = 1, .taper = -0.4, .tile = 2});
          const double size = 0.0115 + 0.003 * b.rng();
          addSpeck(b, mouth, axis, size, b.varied(b.accent.lerp(white, 0.28 * b.rng()), 0.4),
                   {.angle = double(n), .heart = heart});
        }
      }
    }
  }
}

}  // namespace

Form wildForm(const Row& nature) {
  const std::string_view f = nature.text("form");
  return f == "limonium"                    ? limonium
         : f == "vellozia"                  ? vellozia
         : isOneOf(f, {"hercules", "hamata"}) ? puya
         : f == "rigidaMat"                 ? plantago
         : f == "pesCaprae"                 ? beachGlory
         : f == "purslane"                  ? purslane
         : f == "eryngium"                  ? seaHolly
         : f == "hypoestes"                 ? polkaDot
         : f == "cane"                      ? sugarcane
         : f == "typhonodorum"              ? typhonodorum
                                            : nullptr;
}

}  // namespace treegen
