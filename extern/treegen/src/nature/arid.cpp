// Cacti and succulents. Ported from nature/arid.js.
#include "nature/forms.hpp"
#include "nature/organs.hpp"

namespace treegen {

using std::abs, std::cos, std::max, std::min, std::pow, std::sin, std::sqrt;

namespace {

using Path = Brush::Path;

// --- Cacti ------------------------------------------------------------------

// A flat joint of a prickly pear, and those that grow from its rim.
void addPad(Brush& b, const V3& at, double a, double tilt, double size, int depth) {
  const bool is_woody = b.form == "galapageia", has_flowers = b.form == "beavertail", is_ears = b.form == "ears";
  const V3 axis = polar(a, sin(tilt), cos(tilt)), side = polar(a, cos(tilt), -sin(tilt)), face = polar(a + PI / 2);
  const double radius = b.width * size, h = (has_flowers ? 0.29 : 0.245) * size;
  const Colour c = b.varied(b.base);
  const V3 centre = at + axis * (h * 0.82);
  const auto surface = [&](double t, double u) {
    const double z = sin(t), r = radius * cos(t) * (1 + 0.17 * z);
    return centre + axis * (h * z) + side * (r * cos(u)) + face * (r * 0.235 * sin(u));
  };
  b.patch(b.close ? 20 : 12, b.close ? 28 : 16, 3, [&](double u, double t) -> Brush::Dot {
    return {surface((t - 0.5) * 3.135, u * tau), c * (0.74 + 0.42 * t)};
  }, true);
  if (is_ears) {
    // Tight diagonal rows of soft golden glochid tufts.
    const Colour gold("#f0cf62");
    for (int j = -6; j <= 6; j++)
      for (int k = 0; k < 18; k++) {
        const double theta = (k + 0.5 * (j & 1)) * tau / 18;
        const V3 tuft = surface(j * 0.2, theta);
        const V3 out = (face * (sin(theta) < 0 ? -1 : 1) + side * (0.5 * cos(theta))).normalized();
        for (int i = 0; i < (b.close ? 5 : 3); i++) {
          const double q = i * 2.1 + k + j;
          const V3 dir = (out + side * (0.75 * cos(q)) + axis * (0.75 * sin(q))).normalized();
          addNeedle(b, tuft + dir * (-radius * 0.012), dir, radius * 0.12, radius * 0.085, b.varied(gold));
        }
      }
  } else {
    for (int j = -3; j <= 3; j++)
      for (int k = 0; k < 10; k++)
        b.bead(surface(j * 0.318, (k + 0.5 * (j & 1)) * tau / 10), radius * 0.028, radius * 0.038, Colour("#eed499"),
               {.rows = 3, .cols = 4});
  }
  if (depth) {
    for (const int sign : {-1, 1}) {
      if (depth == 1 && b.rng() < 0.3) continue;
      const V3 foot = surface(0.91 + b.rng() * 0.2, sign == 1 ? 0 : PI);
      const double facing = a + b.random() * 0.58, lean = tilt * 0.49 + sign * (0.36 + 0.34 * b.rng());
      addPad(b, foot, facing, lean, size * 0.79, depth - 1);
    }
  } else if (is_woody) {
    if (b.rng() < 0.38)
      b.bloom(surface(1.49, 0), radius * 0.384, b.accent, 9, 1, 0.617, {.axis = axis, .is_small = true});
  } else if (has_flowers) {
    b.bloom(surface(1.48, 0), radius * 0.7, b.accent, 10, 2, 0.53, {.axis = axis});
  } else if (!is_ears && b.rng() > 0.33) {
    b.bead(surface(1.48, 0), radius * 0.26, radius * 0.43, b.accent, {.axis = axis});
  }
}

void pricklyPear(Brush& b) {
  if (b.form != "galapageia") {
    const bool is_ears = b.form == "ears";
    for (int i = 0; i < (is_ears ? 1 : 3); i++)
      addPad(b, {}, b.phase + i * golden, i ? 0.76 : 0.05, 1 - i * 0.11, b.form == "beavertail" ? 1 : 2);
    return;
  }
  const Colour bark("#76513b");
  const auto trunk = [&](double t) { return polar(b.phase, 0.051 * sin(4 * t), 1.26 * t); };
  b.sweep(trunk, [](double t) { return 0.162 - 0.067 * t; }, bark,
          {.rows = 17, .cols = 23, .paint = [](double t, double a, const Colour& c, const V3&) {
             return c * (0.764 + 0.216 * sin(19 * a + 1.75 * sin(t * 9)) + 0.183 * cos(31 * t + 3 * a));
           }});
  for (int i = 0; i < b.count; i++) {
    const double a = b.phase + i * golden, t = (i + 0.5) / b.count;
    const V3 at = trunk(0.631 + 0.369 * t), tip = at + polar(a, 0.353 * (1 - t), 0.194);
    b.stem(at, tip, 0.081, 0.059, bark);
    addPad(b, tip, a, 0.946 - 0.874 * t, 0.963, 2);
  }
}

// A felted white cylinder, crossed by dense red-brown bristles.
void addCephalium(Brush& b) {
  constexpr double top = 0.95, h = 0.3;
  const double w = b.width;
  b.sweep([](double t) { return V3{0, top + h * (t < 0.7 ? t / 0.7 : 1), 0}; },
          [=](double t) { return w * 0.42 * (t < 0.7 ? 1 : sqrt(max(0.0004, 1 - square((t - 0.7) / 0.3)))); },
          Colour("#efe3d2"),
          {.rows = 10, .cols = 20, .tile = 3, .paint = [&](double t, double a, const Colour& c, const V3&) {
             return c.lerp(b.accent, 0.18 + 0.2 * (0.5 + 0.5 * sin(9 * a + 23 * t))) * (0.74 + 0.3 * t);
           }});
  for (int i = 0; i < 420; i++) {
    const double t = i / 420.0, a = i * golden, q = sqrt(max(0.0, (t - 0.62) / 0.38));
    const bool is_side = t < 0.62;
    const V3 at = is_side ? polar(a, w * 0.415, top + h * (t / 0.62)) : polar(a, w * 0.41 * q, top + h);
    const V3 dir = (is_side ? polar(a, 0.9, 0.55) : polar(a, 0.5 * q, 1)).normalized();
    const double length = w * (0.075 + 0.04 * b.rng());
    const Colour tint = b.accent.lerp(Colour("#8e3a26"), b.rng() * 0.6);
    addNeedle(b, at, dir, length, w * 0.02, b.varied(tint));
  }
  for (int i = 0; i < 9; i++) {
    const double a = b.phase + i * golden;
    addTrumpet(b, polar(a, w * 0.3 * sqrt((i + 0.5) / 9), top + h * 0.98), polar(a, 0.25, 1).normalized(), w * 0.17,
               w * 0.035, Colour("#e85a94"), {.rows = 4, .cols = 6});
  }
}

// A long, hairy tube rises from the side of the ball and flares at the end.
void addLilyFlower(Brush& b, int i) {
  const double w = b.width, a = i * 2.2 + b.phase;
  const V3 from = polar(a, 0.66 * w, 0.52), lean = polar(a);
  const auto tube = [&](double t) {
    return from + lean * (w * (0.62 * t + 0.1 * sin(t * PI))) + upward * ((0.44 - i * 0.05) * pow(t, 1.25));
  };
  const V3 end = tube(1), axis = (end - tube(0.9)).normalized();
  b.sweep(tube, [=](double t) { return w * (0.062 + 0.07 * pow(t, 2.2)); }, Colour("#7d8257").lerp(b.accent, 0.12),
          {.rows = 8, .cols = 8, .tile = 3, .paint = [&](double t, double, const Colour& c, const V3&) {
             return c.lerp(b.accent, 0.6 * pow(t, 3)) * (0.86 + 0.2 * t);
           }});
  for (int k = 0; k < 26; k++) {
    const double t = 0.08 + 0.84 * k / 26;
    const V3 out = polar(k * golden, 1, 0.35).normalized();
    addNeedle(b, tube(t) + out * (w * (0.055 + 0.07 * pow(t, 2.2))), (out + axis * 0.8).normalized(), w * 0.09,
              w * 0.03, b.varied(Colour("#a89a7c")));
  }
  addCorolla(b, end + axis * (-0.03 * w), w * 0.5, b.accent,
             {.axis = axis, .petals = 12, .layers = 2, .cup = 0.42, .width = 0.2, .round = 2.2,
              .throat = Colour("#fff1ee"), .curl = 0.3, .inner = 0.78});
  for (int k = 0; k < 12; k++)
    addNeedle(b, end, (axis + polar(k * golden) * 0.24).normalized(), w * 0.2, w * 0.022, Colour("#f4e07a"));
}

// Barrel cacti. Sharp ribs carry overlapping spines on their crests.
void barrelCactus(Brush& b) {
  const bool is_golden = b.form == "barrel", is_hooked = b.form == "fishhook", is_lily = b.form == "globose";
  const double w = b.width, body = is_lily ? 0.72 : 1;
  const Colour spine(is_golden ? "#f6cd4b" : is_hooked ? "#b5533a" : is_lily ? "#a5825a" : "#c9a273");
  const Colour pale(is_golden ? "#ffe9a0" : is_hooked ? "#d9b08c" : "#e8dcc0");
  const auto lines = addPleated(
      b, [=](double t) { return V3{0, body * (0.5 - 0.5 * cos(t * PI)), 0}; },
      [=](double t) { return w * pow(max(0.02, sin(PI * t)), 0.66); }, b.varied(b.base),
      {.ribs = b.count, .depth = is_golden ? 0.17 : is_lily ? 0.13 : 0.2, .rows = is_golden ? 22 : 24,
       .ridge = b.base.lerp(pale, is_golden ? 0.75 : 0.35), .tint = 0.7,
       .tone = [](double t, const Colour& c) { return c * (0.78 + 0.34 * t); }});
  const double width = w * (is_golden ? 0.022 : 0.017);
  visitAreoles(lines, is_golden ? 16 : is_hooked ? 13 : 11, [&](const Areole& a) {
    const double spin = a.j;
    if (is_golden) {
      const double length = w * (0.2 + 0.06 * a.t);
      addSpines(b, a, b.close ? 11 : 8, length, width, spine, {.lean = 0.55, .spin = spin});
      addNeedle(b, a.place, (a.out + a.along * -0.45).normalized(), length * 1.15, width * 1.4, pale, a.side);
    } else if (is_hooked) {
      addSpines(b, a, b.close ? 10 : 6, w * 0.17, width * 0.8, pale, {.lean = 0.35, .spin = spin});
      // The heavy central spine turns back on itself at the tip.
      const double reach = w * (0.24 + 0.05 * b.random());
      addStrand(b, [&](double t) {
        return a.place + a.out * (reach * sin(t * 2.3)) + a.along * (reach * (0.38 * t - 0.62 * pow(t, 4)));
      }, w * 0.034, b.varied(spine), {.rows = 4, .side = a.side});
    } else {
      addSpines(b, a, b.close ? 9 : is_lily ? 5 : 6, w * (is_lily ? 0.09 : 0.2), width * (is_lily ? 0.8 : 1.25), spine,
                {.lean = 0.6, .spin = spin});
    }
  }, 0.1, is_lily ? 0.92 : 0.955);
  if (b.form == "melocactus") return addCephalium(b);
  if (is_lily) {
    for (int i = 0; i < 3; i++) addLilyFlower(b, i);
    return;
  }
  // Young areoles form a felted crown.
  const Colour felt = is_golden ? pale : Colour("#e3c79f");
  for (int i = 0; i < 90; i++) {
    const double r = sqrt(i / 90.0), a = i * golden;
    addNeedle(b, polar(a, w * 0.24 * r, 1 - 0.012 * r), polar(a, 0.75 * r, 1).normalized(), w * 0.1, w * 0.045,
              b.varied(felt));
  }
  for (int i = 0; is_hooked && i < 7; i++) {
    const double a = i * golden + b.phase;
    addCorolla(b, polar(a, w * 0.3, 0.965), w * 0.2, b.accent,
               {.axis = polar(a, 0.35, 1).normalized(), .petals = 11, .layers = 2, .cup = 0.9, .width = 0.24,
                .round = 2.4, .throat = Colour("#a3301c"), .inner = 0.75});
  }
}

// Mammillaria. Radiating combs of pale spines on a cushion of fingers.
void fingerCactus(Brush& b) {
  constexpr int ribs = 9;
  const double w = b.width;
  for (int i = 0; i < b.count; i++) {
    const double a = i * golden + b.phase, reach = sqrt(double(i) / b.count);
    const double h = i ? 0.99 - reach * 0.53 + b.random() * 0.188 : 1, r = w * (1 + 0.17 * b.random());
    const Colour c = b.varied(b.base);
    const auto path = [&](double t) {
      return polar(a, reach * (w * sqrt(double(b.count)) * 0.91 + t * 0.32) + 0.026 * t * t, h * t);
    };
    const auto radius = [&](double t) {
      return r * (0.91 + 0.09 * sin(PI * t)) * sqrt(max(0.0003, 1 - square(clamp((t - 0.903) / 0.097))));
    };
    // Pack several rings onto the rounded crown rather than forming a cone.
    const auto packed = [](double t) { return t < 0.8 ? t * 0.903 / 0.8 : 0.903 + 0.097 * sin((t - 0.8) * PI * 2.5); };
    SweepStyle skin{.rows = b.close ? 46 : 29, .cols = ribs * (b.close ? 4 : 3)};
    skin.sculpt = [](const V3& at, const V3& centre, double, double angle) {
      return centre.lerp(at, 0.938 + 0.073 * cos(ribs * angle));
    };
    skin.paint = [](double t, double angle, const Colour& tone, const V3&) {
      return tone * (0.81 + 0.24 * t + 0.15 * cos(ribs * angle));
    };
    b.sweep([&](double t) { return path(packed(t)); }, [&](double t) { return radius(packed(t)); }, c, skin);
    for (int j = 1; j < 16; j++)
      for (int k = 0; k < ribs; k++) {
        const double t = (j + 0.4 * (k % 2)) / 16, facing = tau * k / ribs;
        const V3 out = polar(facing), side = polar(facing + PI / 2), at = path(t) + out * radius(t);
        const double length = r * (0.35 + 0.11 * b.rng());
        for (int z = 0; z < (b.close ? 12 : 7); z++) {
          const double q = z * golden + j;
          const V3 dir = polar(facing + PI / 2, cos(q), sin(q)) + out * 0.36;
          const V3 normal = side * -sin(q) + upward * cos(q);
          b.patch(1, 1, 0, [&](double x, double y) -> Brush::Dot {
            return {at + dir * (y * length) + normal * ((x - 0.5) * length * (0.21 - 0.2 * y)),
                    b.accent * (0.78 + y * 0.86)};
          });
        }
      }
  }
}

// What the ribbed column of a tall cactus looks like.
struct Coat {
  std::string_view form;
  int ribs;
  double depth;
  int tiers, spines;  // areoles on each rib, spines in each star
  double reach;       // the length of the spines as a share of the radius
  std::string_view spine, ridge;
};
constexpr Coat coats[] = {
    {"saguaro", 15, 0.2, 17, 4, 0.34, "#b9a07c", "#b7ae83"},
    {"pipe", 13, 0.2, 13, 2, 0.42, "#4a3a2c", "#8f8a62"},
    {"cereus", 8, 0.32, 13, 3, 0.5, "#6e5a48", "#a4ad8c"},
    {"wool", 16, 0.12, 15, 0, 0, "#ece8df", "#cfd0c2"},
    {"torch", 18, 0.1, 17, 4, 0.8, "#fbfaf2", "#e3e5da"},
    {"mandacaru", 6, 0.42, 16, 5, 0.75, "#a3854f", "#9aa06c"},
    {"pachycladus", 9, 0.28, 16, 5, 0.55, "#e2b04a", "#d9d0a0"},
    {"thouarsii", 14, 0.2, 13, 3, 0.4, "#5d4a34", "#a9a878"},
    {"nesioticus", 14, 0.16, 16, 5, 0.62, "#e6c574", "#c9a457"},
};

// Long hair hangs down the stem and thickens towards the crown.
void addMane(Brush& b, const Areole& a, double r, const Colour& white) {
  for (int i = 0; i < (a.t > 0.45 ? 7 : 5); i++) {
    const double length = r * (0.85 + 0.85 * a.t) * (0.7 + 0.6 * b.rng()), lean = 0.9 * b.random(), curl = b.random();
    const Colour tint = white.lerp(Colour("#b9b2a2"), 0.35 * b.rng() * (1.1 - a.t));
    addStrand(b, [&](double t) {
      return a.place + a.out * (r * (0.16 + 0.2 * i * 0.3) * sin(min(1.0, t * 1.6) * PI * 0.6)) +
             a.side * (length * (lean * t * 0.45 + 0.1 * curl * sin(5 * t))) +
             upward * (length * ((a.t > 0.9 ? 0.36 : 0.18) * sin(min(1.0, 2.2 * t) * PI * 0.5) - t * 0.98));
    }, r * 0.06, b.varied(tint, 0.15), {.rows = 3, .side = a.side});
  }
}

// Buds and open flowers crowd the crown of the main stem.
void addSaguaroCrown(Brush& b) {
  const double w = b.width;
  for (int i = 0; i < 9; i++) {
    const double a = i * golden;
    const V3 at = polar(a, w * (0.42 + 0.3 * (i % 2)), 0.985 - 0.01 * (i % 2)), axis = polar(a, 0.7, 1).normalized();
    const V3 tip = at + axis * (w * 0.42);
    b.stem(at, tip, w * 0.1, w * 0.14, b.base.lerp(b.accent, 0.25), {.cols = 6});
    if (i % 3) b.bead(tip, w * 0.15, w * 0.2, b.base.lerp(b.accent, 0.35), {.axis = axis, .rows = 4, .cols = 6});
    else
      addCorolla(b, tip, w * 0.46, b.accent,
                 {.axis = axis, .petals = 9, .cup = 0.35, .width = 0.36, .round = 4, .throat = Colour("#f0d37a"),
                  .rows = 4, .eye = Colour("#efc75c")});
  }
}

// The ribbed column that all tall cacti are made of. The size is that of a side arm as a share of the main stem.
void addColumn(Brush& b, const Path& path, double r, bool is_main, double size = 1) {
  const std::string_view f = b.form;
  const Coat& coat = *std::ranges::find(coats, f, &Coat::form);
  const bool is_lava = f == "nesioticus", is_jointed = f == "thouarsii", is_wool = f == "wool",
             is_torch = f == "torch", is_apple = f == "cereus",
             is_mandacaru = f == "mandacaru", is_blue = f == "pachycladus",
             is_saguaro = f == "saguaro";
  const Colour spine(coat.spine);
  Colour c = b.varied(b.base, 0.2);
  if (is_lava) c = c.lerp(Colour("#8a6b3f"), is_main ? 0.25 : 0.6);
  if (is_wool || is_torch) c = c.lerp(Colour("#c4c8bb"), 0.6);
  const auto radius = [&](double t) {
    return r * (is_jointed ? 0.907 - 0.172 * cos(8 * PI * t) : 0.9 + 0.1 * sin(PI * t)) *
           sqrt(max(0.0009, 1 - square(clamp((t - 0.93) / 0.07))));
  };
  // Pack several rings onto the rounded crown rather than forming a cone.
  const auto packed = [](double t) { return t < 0.8 ? t * 0.93 / 0.8 : 0.93 + 0.07 * sin((t - 0.8) * PI * 2.5); };
  const int rows = is_saguaro ? (is_main ? 24 : 17) : is_lava ? 14 : is_apple || is_mandacaru ? 15 : 20;
  const auto lines = addPleated(
      b, [&](double t) { return path(packed(t)); }, [&](double t) { return radius(packed(t)); }, c,
      {.ribs = coat.ribs, .depth = coat.depth, .rows = int(rounded(rows * (size < 0.7 ? 0.7 : 1))),
       .ridge = Colour(coat.ridge), .tint = is_wool || is_torch ? 0.8 : 0.55,
       .tone = [&](double t, const Colour& tone) {
         const Colour tint = is_blue        ? tone.lerp(Colour("#79b7c4"), 0.3 * t)
                             : is_mandacaru ? Colour("#7b7358").lerp(tone, clamp(t * 4 + (is_main ? 0 : 0.6)))
                                            : tone;
         return tint * (0.84 + 0.22 * t);
       }});
  visitAreoles(lines, int(rounded(coat.tiers * (b.close ? 1.5 : size))), [&](const Areole& a) {
    if (is_wool) return addMane(b, a, r, spine);
    addSpines(b, a, b.close ? coat.spines + 3 : coat.spines, r * coat.reach * (is_torch ? 0.75 + 0.5 * a.t : 1),
              r * (is_torch ? 0.05 : 0.055), spine, {.lean = is_torch ? 0.75 : 0.7, .spin = a.j * 1.3});
    // White wool sits below the golden spines near the crown.
    if (is_blue && a.t > 0.6) addNeedle(b, a.place, a.out, r * 0.2, r * 0.2, Colour("#f4efe0"), a.side);
  }, 0.02, is_wool || is_torch || is_lava ? 0.99 : 0.94);
  for (int i = 0; is_torch && i < 4; i++) {
    const double a = b.phase + i * golden + r * 700, t = 0.7 + b.rng() * 0.22;
    const V3 dir = polar(a, 1, 0.12 + 0.2 * b.random()).normalized();
    addTrumpet(b, path(t) + polar(a) * (r * 0.6), dir, r * 1.9, r * 0.24, b.accent.lerp(Colour("#8d1f3f"), 0.45),
               {.flare = 1.15, .rows = 5, .cols = 6, .cut = 0.15});
  }
  // The shortest arms carry no fruit.
  for (int i = 0; is_apple && size > 0.5 && i < 2; i++) {
    const double a = b.phase + i * golden + r * 900;
    const V3 at = path(0.62 + b.rng() * 0.26) + polar(a) * (r * 1.35);
    b.bead(at, 0.6 * r, 0.72 * r, b.varied(b.accent),
           {.axis = polar(a, 0.9, 0.3).normalized(), .rows = 6, .cols = 9});
  }
  if (is_saguaro && is_main) addSaguaroCrown(b);
}

void lavaCactus(Brush& b) {
  for (int i = 0; i < b.count; i++) {
    const double a = b.phase + i * golden, u = double(i) / b.count, reach = 0.089 + 0.608 * u;
    const double rise = (1 - 0.778 * u) * (0.83 + 0.144 * b.random());
    addColumn(b, [&](double t) { return polar(a, reach * (0.27 + 0.73 * t), rise * pow(t, 1.36)); },
              b.width * (1 + 0.169 * b.random()), u < 0.418, 1 - 0.45 * u);
  }
}

// A trunk whose arms leave it sideways and turn upwards, some of them with an arm of their own.
void jointedCactus(Brush& b) {
  const double w = b.width;
  const auto main = [&](double t) { return polar(b.phase, 0.024 * sin(4 * t), t); };
  addColumn(b, main, w, true);
  for (int i = 0; i < b.count; i++) {
    const double a = b.phase + golden * i, t = 0.183 + 0.444 * i / b.count, h = (0.98 - t) * (0.651 + 0.214 * b.rng());
    const auto arm = [&](double s) { return main(t) + polar(a, 0.194 * (1 - pow(1 - s, 2.74)), h * s); };
    addColumn(b, arm, w * 0.712, false, 0.8);
    if (i % 2) continue;
    const V3 joint = arm(0.484);
    addColumn(b, [&](double s) { return joint + polar(a + 1.19, 0.099 * (1 - pow(1 - s, 3)), h * s * 0.446); },
              w * 0.544, false, 0.5);
    b.bead(arm(0.814) + polar(a, w * 0.701), w * 0.272, w * 0.48, b.accent);
  }
}

// The same for others that carry large fruit or flowers.
void branchedCactus(Brush& b) {
  const bool is_blue = b.form == "pachycladus", is_apple = b.form == "cereus";
  const double w = b.width;
  const auto main = [](double t) { return V3{0.018 * sin(4 * t), t, 0}; };
  addColumn(b, main, w * (b.form == "mandacaru" ? 1.15 : 1), true);
  for (int i = 0; i < b.count; i++) {
    const double a = i * golden + b.phase;
    const double start = (is_apple ? 0.1 : 0.13) + (is_apple ? 0.36 : 0.49) * (double(i) / b.count);
    const double reach = (is_blue ? 0.25 : is_apple ? 0.27 : 0.21) * (0.72 + 0.42 * b.rng());
    const double rise = (0.98 - start) * (0.58 + 0.4 * b.rng());
    // Arms leave the trunk at a joint, then turn up parallel to it.
    const auto arm = [&](double t) {
      return main(start) + polar(a, reach * (1 - pow(1 - t, 3.4)) + 0.03 * t, rise * pow(t, 1.3));
    };
    addColumn(b, arm, w * 0.78, false, 0.85);
    if (i % 2 == 0) {
      const V3 joint = arm(0.44);
      addColumn(b, [&](double t) { return joint + polar(a + 0.96, 0.13 * (1 - pow(1 - t, 3)), rise * t * 0.45); },
                w * 0.6, false, 0.5);
    }
    if (i % 3 || is_apple) continue;
    if (is_blue) {
      b.bead(arm(0.894) + polar(a, w * 0.71), w * 0.421, w * 0.61, b.accent);
      continue;
    }
    const V3 axis = polar(a, 0.85, 0.52), at = arm(0.9) + polar(a, w * 0.5);
    addTrumpet(b, at, axis, w * 2, w * 0.24, b.base.lerp(b.accent, 0.25), {.flare = 1.3, .cut = 0});
    addCorolla(b, at + axis * (w * 1.85), w * 1.25, b.accent,
               {.axis = axis, .petals = 12, .layers = 2, .cup = 0.4, .width = 0.22, .round = 2.4,
                .throat = Colour("#f4efc4"), .inner = 0.8});
  }
}

void saguaro(Brush& b) {
  addColumn(b, [](double t) { return V3{0.013 * sin(5 * t), t, 0}; }, b.width * 1.12, true);
  for (int i = 0; i < b.count; i++) {
    const double a = i * golden + b.phase, height = 0.26 + i * 0.105 + 0.04 * b.random(),
                 span = 0.176 + 0.069 * b.rng();
    const double length = (0.87 - height) * (0.69 + 0.35 * b.rng());
    addColumn(b, [&](double t) {
      return polar(a, span * (1 - pow(1 - t, 5)) + 0.013 * sin(5 * t) + 0.034 * t, height + length * pow(t, 1.7));
    }, b.width * (0.62 + 0.2 * b.rng()), false, 0.75);
  }
}

void cactus(Brush& b) {
  const std::string_view f = b.form;
  if (isOneOf(f, {"pear", "ears", "beavertail", "galapageia"})) return pricklyPear(b);
  if (isOneOf(f, {"barrel", "fishhook", "globose", "melocactus"})) return barrelCactus(b);
  if (f == "finger") return fingerCactus(b);
  if (f == "nesioticus") return lavaCactus(b);
  if (f == "thouarsii") return jointedCactus(b);
  if (isOneOf(f, {"mandacaru", "pachycladus", "cereus"})) return branchedCactus(b);
  if (f == "saguaro") return saguaro(b);
  // Organ pipes, old men and silver torches: a clump of single stems.
  const bool is_pipe = f == "pipe";
  const double crowd = b.width * sqrt(double(b.count));
  for (int i = 0; i < b.count; i++) {
    const double a = i * golden + b.phase, r = sqrt(double(i) / b.count);
    const double h = i ? 0.99 - r * (is_pipe ? 0.3 : 0.24) + b.random() * 0.188 : 1;
    addColumn(b, [&](double t) {
      return is_pipe ? polar(a, r * (crowd * 0.62 + 0.27 * (1 - pow(1 - t, 3.2))) + 0.02 * t, h * pow(t, 1.18))
                     : polar(a, r * (crowd * 0.91 + t * 0.1) + 0.02 * t * t, h * t);
    }, b.width * (1 + 0.17 * b.random()), !i);
  }
}

// --- Succulents -------------------------------------------------------------

// Euphorbia caducifolia. Stems fork outwards at a joint and turn back towards the vertical.
void addThorArm(Brush& b, const V3& at, double a, double height, double reach, double w, int forks) {
  const V3 side = polar(a + PI / 2);
  const double bend = b.random() * 0.039;
  const auto path = [&](double t) {
    return at + polar(a, reach * (1 - pow(1 - t, 3)), height * t) + side * (bend * sin(5 * t) * t);
  };
  const int length = 4 + int(rounded(13 * height));
  const Colour tone = b.varied(b.base.lerp(b.accent, 0.08 + 0.25 * b.rng()));
  SweepStyle skin{.rows = b.close ? length * 3 : length, .cols = b.close ? 20 : 10};
  skin.sculpt = [](const V3& point, const V3& centre, double, double angle) {
    return point.lerp(centre, -0.16 * cos(5 * angle));
  };
  skin.paint = [&](double t, double angle, const Colour& c, const V3&) {
    return c.lerp(b.accent, pow(t, 5) * 0.47) * (0.79 + 0.22 * t + 0.19 * cos(5 * angle));
  };
  b.sweep(path, [&](double t) { return w * (1 - 0.19 * t) * (1 - 0.11 * cos(t * PI * length)); }, tone, skin);
  b.bead(path(1), w * 0.84, w * 0.81, tone.lerp(b.accent, 0.47), {.rows = 4, .cols = 10, .tile = 0});
  for (int k = 1; b.close && k < length; k++) {  // pairs of short spines
    const V3 ray = polar(a + k * tau / 5), joint = path(double(k) / length) + ray * (w * 0.73);
    for (const int sign : {-1, 1})
      b.stem(joint, joint + ray * (w * 0.62) + upward * (sign * w * 0.28), w * 0.068, w * 0.004, b.accent, {.cols = 3});
  }
  for (int j = 0; j < forks; j++) {
    const double t = 0.26 + 0.41 * (j + b.rng()) / forks;
    const double dir = a + (j % 2 ? -1 : 1) * (0.87 + b.rng()), h = height * (1 - t) * (0.62 + b.rng() * 0.43);
    addThorArm(b, path(t), dir, h, 0.074 + b.rng() * 0.095, w * 0.79, 0);
  }
}

void thor(Brush& b) {
  for (int i = 0; i < b.count; i++) {
    const double a = b.phase + golden * i + b.random() * 0.18, u = sqrt(double(i) / b.count);
    const double height = 0.99 - 0.35 * u * u + b.random() * 0.13, reach = u * (0.21 + 0.18 * b.rng());
    addThorArm(b, polar(a, u * 0.24), a, height, reach, b.width * (0.94 + 0.17 * b.random()), 2 + i % 2);
  }
}

// Stems that hang over the rim of a pot, crowded with blunt leaves.
void burrosTail(Brush& b) {
  for (int i = 0; i < b.count; i++) {
    const double a = b.phase + i * golden, l = i ? 0.54 + 0.46 * b.rng() : 1, leaves = l * 61;
    const auto path = [&](double t) {
      return polar(a, 0.045 + 0.22 * sqrt(t) + 0.06 * sin(t * 6 + i) * t, 1 - l * t + 0.066 * sin(2 * PI * t));
    };
    b.sweep(path, 0.006, b.base, {.rows = 14, .cols = 5});
    for (int k = 0; k < leaves; k++) {
      const V3 dir = polar(k * golden, 0.8, -0.6);
      const Colour tint = b.base.lerp(b.accent, b.rng() * 0.44);
      b.bead(path(k / leaves) + dir * (b.width * 0.79), b.width * 0.83, b.width * 1.68, b.varied(tint),
             {.axis = dir, .rows = b.close ? 6 : 4, .cols = b.close ? 9 : 5});
    }
  }
}

// Threads of round, closely set beads. Each bead keeps a small tip.
void pearls(Brush& b) {
  for (int i = 0; i < b.count + 2; i++) {
    const double a = b.phase + i * golden, l = i ? 0.5 + 0.5 * b.rng() : 1;
    const auto path = [&](double t) {
      return polar(a + 0.3 * sin(5 * t + i), 0.03 + 0.17 * sqrt(t) * sqrt((i + 1.0) / b.count),
                   1 - l * t + 0.05 * sin(2 * PI * t));
    };
    b.sweep(path, 0.0028, b.base, {.rows = 12, .cols = 3});
    const double n = rounded(l * 17);
    for (int k = 0; k < n; k++) {
      const V3 dir = polar(k * golden, 0.9, -0.45).normalized();
      const double r = b.width * (0.72 + 0.2 * b.rng());
      const Colour tint = b.base.lerp(b.accent, b.rng() * 0.4);
      b.bead(path((k + 0.3) / n) + dir * (r * 0.95), r, r * 1.05, b.varied(tint),
             {.axis = dir, .rows = b.close ? 8 : 5, .cols = b.close ? 11 : 8,
              .paint = [&](double t, double x, const Colour& c, const V3&) {
                return (cos(x) > 0.9 ? c.lerp(b.accent, 0.4) : c) * (0.94 + 0.1 * t);
              }});
    }
  }
}

// Paired fleshy leaves stand nearly level with the soil. A narrow fissure parts two flat, marbled faces above smooth
// sides.
void livingStones(Brush& b) {
  const double w = b.width;
  for (int i = 0; i < b.count; i++) {
    const double size = w * (0.82 + 0.3 * b.rng());
    const V3 at = polar(b.phase + i * golden, sqrt(double(i)) * 0.6, 0.02 * b.rng());
    // Bodies in a clump split along roughly the same line.
    const double a = 0.75 * (2 * b.rng() - 1) + (i % 2) * PI;
    const Colour clay = b.base.lerp(Colour("#bd6238"), 0.85).lerp(Colour("#d59a72"), 0.4 * b.rng());
    const Colour face = b.varied(clay), skin = face.lerp(Colour("#8f7a60"), 0.55), dark("#47190f");
    for (const int s : {-1, 1}) {
      const V3 forward = polar(a, s), across = polar(a + PI / 2, s);
      const double d = s > 0 ? 1 : 0.88;
      b.patch(b.close ? 20 : 13, b.close ? 40 : 26, 2, [&](double u, double t) -> Brush::Dot {
        const double x = cos(tau * u), z = sin(tau * u);
        // Sides fill the first part of the rows. The rest cross the flat top.
        const double bend = t < 0.45 ? t * 1.55 : 0.6975 + (t - 0.45) * 1.588, top = clamp((t - 0.45) / 0.55);
        const double rim = pow(max(0.0, cos(bend)), 0.62) * (0.88 + 0.1 * sin(min(1.0, t * 2.2) * PI * 0.5));
        const double h = 0.4 * pow(sin(bend), 0.62);
        const double y = 0.032 + d * (0.36 * (1 - rim) + 0.88 * pow(max(0.0, x), 0.8) * rim);
        const double net = sin(9 * x * rim + 4 * sin(5 * z * rim + i)) * sin(11 * z * rim + 3 * sin(4 * x + i * 2));
        Colour c = skin.lerp(face, clamp((t - 0.42) * 6));
        if (t > 0.5 && top < 0.95) c = c.lerp(dark, 0.78 * clamp(net * 2.4 - 0.1));
        // The walls of the fissure are dark, so the two halves stay readable.
        if (x < -0.5 && t < 0.55) c *= 0.45;
        return {at + upward * (h * w * 1.5) + forward * (y * size) + across * (z * rim * size * 0.95),
                c * (t < 0.45 ? 0.85 + 0.7 * t : 1.32)};
      }, true);
    }
    if (i != 0 && i != 3) continue;
    const V3 top = at + upward * (0.71 * w);
    b.stem(at + upward * (0.3 * w), top, size * 0.13, size * 0.1, b.accent.lerp(Colour("#f3e6b0"), 0.7), {.cols = 7});
    addCorolla(b, top, size * 0.95, b.accent,
               {.petals = 26, .layers = 2, .cup = 0.3, .width = 0.09, .round = 3, .throat = Colour("#fff3b0"),
                .rows = 4, .cols = 2, .inner = 0.72, .eye = Colour("#f3c22e")});
  }
}

// A stubby, soft-wooded trunk forks low. Opposite pairs of glossy leaves crowd the last part of every shoot, each pair
// at right angles to the next.
void addJadeBranch(Brush& b, const V3& at, const V3& dir, double length, double r, int depth) {
  const double w = b.width;
  const V3 bend = polar(b.phase + r * 900, 0.12 * length);
  const auto path = [&](double t) { return at + dir * (length * t) + bend * sin(PI * t); };
  const Colour woody = Colour("#8d8168").lerp(Colour("#6f8a4e"), depth == 0 ? 0.6 : depth == 1 ? 0.25 : 0);
  b.sweep(path, [=](double t) {
    return r * (1 - 0.3 * t) * (1 + 0.45 * (depth == 3 ? pow(1 - t, 4) : 0)) * (1 + 0.05 * cos(t * 16));
  }, woody, {.rows = depth > 1 ? 8 : 4, .cols = depth > 1 ? 10 : 6, .tile = 3,
             .paint = [](double t, double a, const Colour& c, const V3&) {
               return c * (0.92 + 0.08 * cos(30 * t + a) + 0.06 * sin(3 * a));
             }});
  if (depth) {
    const bool is_trunk = depth == 3;
    const int n = is_trunk ? 4 : 3;
    const double spin = b.rng() * tau;
    for (int j = 0; j < n; j++) {
      V3 out = dir + polar(spin + j * tau / n + 0.3 * b.random(), is_trunk ? 0.85 : 0.75);
      if (is_trunk) out.y *= 0.9;
      out.y = max(out.y, 0.28);
      addJadeBranch(b, path(j ? 0.94 - 0.14 * (j % 3) : 1), out.normalized(), length * (0.7 + 0.22 * b.rng()),
                    r * (is_trunk ? 0.62 : 0.6), depth - 1);
    }
    return;
  }
  const V3 side = dir.cross(polar(1.1, 1, 0.2)).normalized(), other = dir.cross(side);
  const int pairs = b.close ? 5 : 4;
  for (int k = 0; k < pairs; k++)
    for (const int s : {-1, 1}) {
      const double t = (k + 1.0) / pairs;
      const V3 out = ((k % 2 ? side : other) * s + dir * (0.28 + 0.75 * t)).normalized();
      const Colour red = b.base.lerp(b.accent, 0.03 + 0.05 * b.rng());
      addPulp(b, path(0.45 + 0.58 * t), out, w * 1.95 * (1.05 - 0.4 * pow(t, 3)), w * 0.72 * (1.05 - 0.3 * t), w * 0.3,
              b.varied(red),
              {.face = dir, .bend = 0.12, .keel = 0.1, .rows = b.close ? 10 : 6, .cols = b.close ? 10 : 7,
               .paint = [&](double y, double x, const Colour& c, double) {
                 return abs(x) > 0.9 && y > 0.3 ? c.lerp(b.accent, 0.22) : c;
               }});
    }
}

// Bare, leaf-scarred stems fork from a short trunk. Each ends in a flat rosette of many tightly overlapping
// spoon-shaped leaves.
void aeonium(Brush& b) {
  const Colour skin("#8b7a66");
  const auto trunk = [&](double t) { return polar(b.phase, 0.05 * sin(3 * t), 0.3 * t); };
  const auto scars = [](double t, double a, const Colour& c, const V3&) {
    return c * (0.93 + 0.12 * cos(64 * t) + 0.1 * cos(5 * a + 32 * t));
  };
  b.sweep(trunk, [](double t) { return 0.036 * (1 - 0.15 * t) * (1 + 0.5 * pow(1 - t, 5)); }, skin,
          {.rows = 10, .cols = 10, .tile = 3, .paint = scars});
  for (int j = 0; j < 6; j++) {
    const double a = b.phase + j * golden, size = (j ? 0.27 : 0.33) * (0.9 + 0.16 * b.rng());
    const double reach = j ? 0.27 + 0.05 * j * 0.9 : 0.03, height = 0.9 - 0.075 * j;
    const V3 from = trunk(j ? 0.5 + 0.09 * j : 1);
    const auto path = [&](double t) {
      return polar(a, from.x * cos(a) * (1 - t) + reach * (1 - pow(1 - t, 2.2)),
                   from.y + (height - from.y) * pow(t, 1.25));
    };
    b.sweep(path, [](double t) { return 0.024 - 0.006 * t; }, skin,
            {.rows = 10, .cols = 8, .tile = 3, .paint = scars});
    const V3 at = path(1), axis = polar(a, 0.28 * (j ? 1 : 0.2), 1).normalized(), side = polar(a + PI / 2);
    const V3 front = side.cross(axis).normalized();
    const double n = rounded(b.count * 1.2);
    for (int i = 0; i < n; i++) {
      const double t = i / n, q = i * golden + j;
      const V3 flat = front * cos(q) + side * sin(q);
      const V3 dir = (flat * (1 - 0.55 * t * t) + axis * (-0.12 + 1.15 * pow(t, 2.2))).normalized();
      const double length = size * (1 - 0.78 * pow(t, 1.25)) * (1 + 0.05 * b.random());
      addPulp(b, at + axis * (0.03 * t), dir, length, size * b.width * 2.3 * (1 - 0.45 * t), size * 0.03,
              b.base.lerp(b.accent, 0.72 * pow(clamp((t - 0.66) * 3), 1.4)),
              {.face = axis,
               .shape = [](double y) { return (0.24 + 0.78 * pow(y, 1.4)) * sqrt(max(0.0, 1 - pow(y, 9))); },
               .neck = 0.2, .bend = 0.12, .keel = 0.25, .rows = b.close ? 9 : 5, .cols = b.close ? 10 : 6,
               .paint = [](double y, double, const Colour& c, double) { return c * (0.86 + 0.3 * y); }});
    }
  }
}

// The white bud imprints on the leaves of the Queen Victoria agave. A column of vertices is steered along each of them:
// sampling the stripe on a fixed grid breaks it into isolated dots.
struct Imprint {
  double angle, stripe;
};
Imprint findImprint(double x, double u, int columns) {
  const double section = std::floor(x * 4), offset = x * 4 - section;
  const bool is_odd = std::fmod(section, 2) != 0;
  const double rank = is_odd ? 1 - offset : offset, line = 1.31 - 1.04 * clamp((u - 0.41) * 1.97);
  const double spread = max(0.0, (abs(rank - 0.5) - 4.0 / columns) / (0.5 - 4.0 / columns));
  const double side = rank < 0.5 ? -1 : rank > 0.5 ? 1 : 0;
  const double angle = line + side * ((rank < 0.5 ? line : PI / 2 - line) * spread + 0.049 * (1 - spread));
  return {(section + is_odd) * PI / 2 + (is_odd ? -angle : angle),
          abs(rank - 0.5) < 0.001 ? 0.88 * clamp((u - 0.37) * 10) : 0};
}

// Agaves, aloes, houseleeks and the like: thick leaves in rosettes.
void addRosette(Brush& b, int j, const V3& at, double size) {
  const std::string_view f = b.form;
  const bool is_victoria = f == "victoriaAgave", is_century = f == "agave", is_vera = f == "aloe",
             is_zebra = f == "zebra", is_snowball = f == "echeveria", is_wide = f == "chicks";
  const bool is_long = is_century || is_vera || f == "blueAgave", has_spines = is_century || is_vera;
  const int columns = is_victoria ? (b.close ? 32 : 24) : b.close ? 18 : 12;
  const int rows = is_zebra ? 24 : is_vera ? (b.close ? 20 : 12) : b.close ? 24 : is_snowball ? 12 : 16;
  const int cols = is_zebra || is_vera ? (b.close ? 12 : 8) : is_snowball ? (b.close ? 16 : 10) : columns;
  const double bow = is_century ? 0.035 : is_vera ? -0.05 : is_zebra ? -0.16 : is_long ? 0.147 : -0.066;
  const double w = b.width;
  // Half of the width of a leaf, from its foot to its tip.
  const auto width = [&](double u) {
    const double shape =
        is_victoria   ? 2.28 * (0.57 + 0.51 * sin(u * PI)) * sqrt(1 - pow(u, 8))
        : is_snowball ? 0.95 * (0.3 + 0.7 * pow(sin(PI * min(1.0, u * 0.78)), 0.8)) * sqrt(1 - pow(u, 7))
        : is_wide     ? pow(max(0.0, sin(PI * u)), 0.54) * (0.65 + u)
        : is_century  ? (0.86 + 0.72 * pow(max(0.0, sin(PI * min(1.0, u * 1.05))), 1.3)) * pow(1 - u, 0.62)
                      : (0.7 + 0.48 * sin(u * PI)) * pow(1 - u, 0.52);
    return size * w * (0.012 + shape);
  };
  for (int i = 0; i < b.count; i++) {
    const double t = double(i) / b.count, a = b.phase + i * golden + j;
    const double l = size * (1 - 0.48 * t * t * t) * (0.94 + b.rng() * 0.12);
    double h, r;
    if (is_victoria) {
      h = (0.23 + 0.87 * sin(t * 1.55)) * (1 - 0.16 * pow(t, 5)) + 0.025 * b.random();
      r = (0.96 - 0.9 * pow(t, 1.45)) * (0.98 + b.random() * 0.04);
    } else {
      h = l * (is_zebra  ? 0.42 + 0.95 * t
               : is_vera ? 0.34 + 1.1 * t
                         : (is_century ? 0.16 : 0.09) + 1.23 * t + 0.055 * b.random());
      r = l * (1 - t * 0.87) * (is_vera ? 0.72 : is_zebra ? 0.62 : 1);
    }
    const Colour c = b.varied(is_century ? b.base.lerp(Colour("#a9bdb4"), 0.5) : b.base);
    const V3 out = polar(a), side = polar(a + PI / 2);
    const auto mid = [&](double u) {
      return at + out * (r * (u + 0.06 * sin(u * PI))) + upward * (h * u + bow * l * sin(PI * u));
    };
    b.patch(rows, cols, 3, [&](double x, double u) -> Brush::Dot {
      const Imprint imprint = is_victoria ? findImprint(x, u, columns) : Imprint{x * tau, 0};
      const double q = cos(imprint.angle), y = sin(imprint.angle), half = width(u);
      const V3 point = mid(u) + side * (half * q) +
                       upward * (half * ((has_spines ? 0.42 : 0.27) * q * q +
                                         (is_vera || is_zebra ? 0.42 : is_snowball ? 0.34 : 0.27) * y)) +
                       out * (-half * 0.27 * y * t);
      if (is_century && u > 0.95) return {point, Colour("#3a2a20")};
      if (is_victoria && u > 0.98) return {point, Colour("#402f26")};
      // White tubercle bands sit on the rounded back of each leaf of the zebra haworthia.
      const double amount = is_zebra      ? (y < 0.3 && u > 0.06 && std::fmod(rounded(u * 24), 3) == 1 ? 0.95 : 0)
                            : is_snowball ? 0.5 * pow(u, 10)
                            : has_spines  ? 0.1 * u + (abs(q) > 0.9 ? 0.25 : 0)
                            : is_victoria ? max(pow(q, 56), imprint.stripe)
                            : is_wide     ? clamp(pow(u, 5) + 0.39 * pow(q, 8))
                                          : 0.25 * u;
      return {point, c.lerp(b.accent, amount) * (0.62 + 0.49 * u + 0.12 * y)};
    }, true);
    if (!is_long || !(b.close || (is_vera ? i < 16 : i % 2 == 0))) continue;
    const Colour spine(is_century ? "#5d3c26" : "#ece2b4");
    for (int k = 1; k < 11; k++)
      for (const int sign : {-1, 1}) {
        const double u = k / 12.0;
        const V3 foot = mid(u) + side * (width(u) * sign) + upward * (width(u) * (has_spines ? 0.42 : 0.27));
        addNeedle(b, foot + side * (-sign * w * 0.03), (side * sign + out * 0.5).normalized(),
                  w * (is_century ? 0.24 : 0.2), w * (is_century ? 0.15 : 0.12), spine, out);
      }
  }
}

// A slender stalk with loose, nodding tubes that open from the base up.
void addAloeFlowers(Brush& b) {
  const V3 top{0.03, 1.72, 0};
  b.stem({}, top, 0.015, 0.007, b.base.lerp(Colour("#8f8a63"), 0.4));
  const Colour yellow = b.accent.lerp(Colour("#f4cf45"), 0.72);
  for (int k = 0; k < 44; k++) {
    const double t = k / 44.0;
    addTrumpet(b, V3{}.lerp(top, 0.64 + 0.355 * t), polar(k * golden, 1, -1.5 + 2.6 * pow(t, 1.4)).normalized(),
               0.088 * (1 - 0.55 * t), 0.0125, b.varied(yellow.lerp(b.accent, 0.45 * t)),
               {.flare = 1.05, .sag = 0.2, .rows = 3, .cols = 5, .cut = 0.2});
  }
}

void succulent(Brush& b) {
  const std::string_view f = b.form;
  if (f == "thor") return thor(b);
  if (f == "pearls") return pearls(b);
  if (f == "sedum") return burrosTail(b);
  if (f == "lithops") return livingStones(b);
  if (f == "jade") return addJadeBranch(b, {}, V3{0.05, 1, 0}.normalized(), 0.22, 0.062, 3);
  if (f == "aeonium") return aeonium(b);
  for (int j = 0; j < (f == "chicks" ? 6 : 1); j++)
    addRosette(b, j, polar(j * golden, j ? 0.72 + 0.08 * b.rng() : 0), j ? 0.45 : 1);
  if (f == "aloe") addAloeFlowers(b);
}

}  // namespace

Form aridForm(const Row& nature) {
  return nature.is("kind", "cactus") ? cactus : nature.is("kind", "succulent") ? succulent : nullptr;
}

}  // namespace treegen
