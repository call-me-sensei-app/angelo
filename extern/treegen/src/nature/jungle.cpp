// Plants of the rain forest floor: heliconias, aroids, begonias and large bromeliads. Ported from nature/jungle.js.
#include "nature/forms.hpp"
#include "nature/organs.hpp"

namespace treegen {

using std::abs, std::cos, std::max, std::min, std::pow, std::sin, std::sqrt;

namespace {

Outline oval(double width, double waist = 0.8, double blunt = 0.62) {
  return [=](double y, double, double) -> Rim {
    return {y + 0.06 * (1 - y) * min(1.0, 5 * y), width * pow(sin(PI * pow(y, waist)), blunt)};
  };
}
double signOf(double x) { return x > 0 ? 1 : x < 0 ? -1 : 0; }

// --- Heliconias ---------------------------------------------------------------

// Bracts of a head, their length, depth and thickness, the length of the spike and whether it hangs.
struct Spike {
  std::string_view form;
  bool hangs;
  int bracts;
  double length, deep, span;
  int heads;
  std::string_view tip;
  double edge;
};
constexpr Spike spikes[] = {
    {"rostrata", true, 14, 0.185, 0.05, 0.52, 3, "#ffd21f", 0.5},
    {"chartacea", true, 9, 0.2, 0.034, 0.56, 3, "#b9c79a", 0.6},
    {"hirsuta", false, 6, 0.13, 0.013, 0.2, 3, "#ffc52c", 0.4},
    {"stricta", false, 7, 0.215, 0.034, 0.27, 4, "#7d9a35", 0.4},
};

// Paddle leaves alternate in two ranks and clear the flowering side.
void addPaddles(Brush& b, const Spike& s, const Brush::Path& cane, double a, bool bears) {
  const bool hangs = s.hangs, is_stricta = b.form == "stricta";
  const double rank = a + PI / 2 + 0.3 * b.random();
  const int leaves = hangs ? (bears ? 2 : 3) : bears ? 3 : 4;
  for (int k = 0; k < leaves; k++) {
    const double t = 0.52 + 0.48 * k / (leaves - 1), q = rank + k * PI + 0.2 * b.random();
    // The hanging species hold a few large upright blades on long stalks.
    const double pitch = hangs ? 1.15 + 2.1 * (double(k) / leaves) + 0.25 * b.random()
                               : 0.75 + 1.1 * t * (double(k) / leaves);
    const V3 from = cane(t), at = from + polar(q, 1, pitch + 0.8).normalized() * (hangs ? 0.15 : 0.085);
    addPetiole(b, from, at, 0.007, b.base, {.bow = 0.04, .rows = 3, .cols = 5});
    const double length = (is_stricta ? 0.36 : hangs ? 0.52 : 0.4) * (0.88 + 0.22 * b.rng());
    addLamina(b, at, polar(q, 1, pitch).normalized(), length, b.varied(b.base, 0.4),
              {.outline = oval(b.form == "hirsuta" ? 0.13 : hangs ? 0.195 : 0.2, 0.86, 0.5),
               .rows = is_stricta ? 11 : 9, .cols = is_stricta || hangs ? 6 : 4, .droop = hangs ? 0.42 : 0.5,
               .fold = hangs ? 0.22 : 0.4, .quilt = 0.004, .wave = 0.05,
               .vein = b.base.lerp(Colour("#b4c97a"), hangs ? 0.32 : 0.6)});
  }
}

// The spike continues the shoot, over an arching stalk when it hangs.
void addBracts(Brush& b, const Spike& s, const V3& top, double a) {
  const bool hangs = s.hangs, is_chartacea = b.form == "chartacea", is_rostrata = b.form == "rostrata";
  const Colour edge(s.tip), thorn("#e9e08a");
  const V3 out = polar(a), flat = polar(a + PI / 2);
  const int n = s.bracts;
  const auto zig = [&](double t) { return 0.007 * (abs(std::fmod(t * n, 2) - 1) * 2 - 1); };
  const auto path = [&](double t) {
    if (!hangs)
      return top + upward * ((0.1 + s.span) * t) + out * (0.03 * t) + flat * (t > 0.25 ? zig((t - 0.25) / 0.75) : 0);
    const double w = clamp(t / 0.24), y = t < 0.24 ? 0.13 * sin(w * 2.35) : 0.0925 - s.span * ((t - 0.24) / 0.76);
    return top + out * (0.17 * (1 - cos(min(1.0, w) * PI * 0.5)) + 0.02 * t) + upward * y +
           flat * (t > 0.24 ? zig((t - 0.24) / 0.76) : 0);
  };
  const double from = hangs ? 0.24 : 0.25;
  b.sweep(path, [](double t) { return 0.0085 * (1 - 0.45 * t); }, b.accent,
          {.rows = 14 + n, .cols = 6, .tile = 3, .paint = [&](double t, double, const Colour& c, const V3&) {
             return b.base.lerp(c, clamp(t * 6 - 0.6));
           }});
  for (int k = 0; k < n; k++) {
    const double t = double(k) / (n - 1), twist = is_chartacea ? k * 0.2 : hangs ? k * 0.11 : 0;
    const V3 at = path(from + (1 - from) * t);
    const int sign = k % 2 ? 1 : -1;
    const V3 across = flat * (sign * cos(twist)) + out * (sign * sin(twist));
    const double lift = !hangs         ? 0.55 + 0.9 * t
                        : t > 0.9      ? -1.4
                        : is_chartacea ? 0.12 - 0.35 * t
                                       : -0.12 - 0.4 * t;
    const V3 dir = (across + upward * lift).normalized();
    const double size = s.length * (1 - 0.45 * t), above = signOf(dir.cross(out).dot(upward));
    // Shaped like a boat: thin across, deep at the base and hooked at the point.
    addPulp(b, at + dir * -0.012, dir, size, s.deep * (1 - 0.3 * t), s.deep * 0.62, b.accent,
            {.face = out,
             .shape = [](double y) { return (0.62 + 0.5 * sin(PI * min(1.0, y * 1.5))) * pow(1 - y, 0.75); },
             .neck = 0.5, .keel = 0, .rows = hangs ? 5 : 7, .cols = hangs ? 6 : 8,
             .arc = hangs && t < 0.9 ? 0.2 * above : 0,
             .paint = [&](double y, double x, const Colour&, double) {
               const double point = is_rostrata ? clamp((y - 0.62) * 4) : clamp((y - 0.88) * 7) * 0.7;
               return (b.accent * (0.95 + 0.12 * y))
                   .lerp(edge, clamp((x * above - 0.55) * 2.4) * s.edge * 1.6 + point);
             }});
    if (k % 2 == 0 && t < 0.8)
      addNeedle(b, at + dir * (size * 0.35) + upward * (s.deep * 0.5), (dir + upward * 0.5).normalized(), size * 0.26,
                0.007, thorn, out);
  }
}

void heliconia(Brush& b) {
  const Spike& s = *std::ranges::find(spikes, b.form, &Spike::form);
  const int canes = s.hangs ? 8 : max(9, b.count);
  for (int i = 0; i < canes; i++) {
    const double a = b.phase + i * golden, r = sqrt((i + 0.3) / canes), lean = 0.05 + 0.14 * r;
    const bool bears = i < s.heads;
    const V3 foot = polar(a, 0.13 * r);
    const double high = bears ? (s.hangs ? 0.8 : 0.62) - 0.05 * i : 0.6 + 0.14 * b.rng();
    const Brush::Path cane = [&](double t) { return foot + polar(a, lean * pow(t, 1.6), high * t); };
    b.sweep(cane, [](double t) { return 0.0125 * (1 - 0.45 * t); }, b.varied(b.base.lerp(Colour("#7f9a4c"), 0.35)),
            {.rows = 7, .cols = 6, .tile = 3});
    addPaddles(b, s, cane, a, bears);
    if (bears) addBracts(b, s, cane(1), a);
  }
}

// --- Aroids -------------------------------------------------------------------

// Tall bare canes carry one tuft of arrow-shaped leaves each.
void arrowhead(Brush& b) {
  const Colour wood = b.base.lerp(Colour("#8d8a63"), 0.55);
  for (int i = 0; i < b.count; i++) {
    const double a = b.phase + i * golden, high = i ? 0.62 + 0.24 * b.rng() : 0.84;
    const V3 foot = polar(a, 0.2 * sqrt(double(i) / b.count));
    const auto path = [&](double t) { return foot + polar(a, 0.09 * t * t * (i ? 1 : 0.2), high * t); };
    b.sweep(path, [](double t) { return 0.0125 * (1.25 - 0.55 * t); }, wood,
            {.rows = 16, .cols = 8, .tile = 3, .paint = [](double t, double, const Colour& c, const V3&) {
               return c * (0.93 + 0.1 * cos(95 * t));
             }});
    for (int j = 0; j < 7; j++) {
      const double t = (j + 0.4) / 7, q = a + j * golden + 0.2 * b.random();
      const V3 from = path(0.86 + 0.14 * t);
      const V3 at = from + polar(q, 1, 0.45 + 1.7 * t).normalized() * (0.17 * (0.85 + 0.25 * b.rng()));
      addPetiole(b, from, at, 0.0072, b.base.lerp(b.accent, 0.25),
                 {.bow = 0.08, .rows = 5, .cols = 5, .sheath = 0.6});
      const double length = 0.225 * (0.88 + 0.24 * b.rng());
      // Two long pointed lobes reach back on both sides of the stalk.
      addLamina(b, at, polar(q, 1, -0.75 + 1.1 * t).normalized(), length, b.varied(b.base, 0.4),
                {.outline = heartOutline({.lobe = 0.72, .width = 0.5, .sharp = 0.95, .gap = 0.1, .shoulder = 0.06}),
                 .rows = 18, .cols = 6, .droop = 0.22, .fold = 0.28, .quilt = 0.01, .wave = 0.03,
                 .axis_row = heartAxis, .vein = b.base.lerp(b.accent, 0.6)});
    }
  }
}

// Dieffenbachia. Broad leaves on clasping stalks crown a thick, ringed cane.
void dumbcane(Brush& b) {
  const auto path = [&](double t) { return polar(b.phase, 0.08 * t * t, 0.5 * t); };
  b.sweep(path, [](double t) { return 0.028 * (1 - 0.22 * t); }, b.base.lerp(Colour("#7f9b57"), 0.55),
          {.rows = 18, .cols = 10, .tile = 3, .paint = [](double t, double, const Colour& c, const V3&) {
             return c * (0.92 + 0.14 * cos(56 * t));
           }});
  for (int i = 0; i < b.count; i++) {
    const double t = (i + 0.3) / b.count, a = b.phase + i * golden + 0.15 * b.random();
    const V3 from = path(0.62 + 0.38 * t);
    const V3 at = from + polar(a, 1, 0.55 + 2.3 * t * t).normalized() * (0.2 * (1 - 0.15 * t));
    addPetiole(b, from, at, 0.012, b.base.lerp(Colour("#86a95c"), 0.45),
               {.bow = 0.08, .rows = 5, .cols = 6, .sheath = 0.9});
    const double length = 0.42 * (1 - 0.18 * t) * (0.9 + 0.18 * b.rng());
    addLamina(b, at, polar(a, 1, -0.2 + 1.7 * t).normalized(), length, b.varied(b.base, 0.3),
              {.outline = oval(0.25, 0.86, 0.6), .rows = 24, .cols = 10, .droop = 0.34, .fold = 0.22, .quilt = 0.006,
               .wave = 0.05, .paint = [&](double, double x, const Colour& c, int j) {
                 // Cream flecks run out from the midrib between the side veins.
                 const double q = abs(x), fleck = sin(j * 2.6 + 3 * x) * cos(j * 1.3 + 9 * q) + 0.35;
                 if (q < 0.03) return c.lerp(b.accent, 0.75);
                 return q < 0.75 ? c.lerp(b.accent, clamp(fleck * 1.3) * 0.8 * (1 - 0.85 * q)) : c;
               }});
  }
}

// Velvet heart leaves with bright veins on bristly, reddish stalks.
void velvetLeaf(Brush& b) {
  const auto path = [&](double t) { return polar(b.phase + 2 * t, 0.05 * t, 0.5 * t); };
  b.sweep(path, 0.012, b.base.lerp(Colour("#7d6a4a"), 0.5), {.rows = 10, .cols = 7, .tile = 3});
  const Colour hair("#b0573f"), vein = b.accent.lerp(Colour("#cfe58a"), 0.4), velvet("#3f8a48");
  for (int i = 0; i < b.count; i++) {
    const double t = (i + 0.4) / b.count, a = b.phase + i * golden;
    const V3 from = path(0.15 + 0.85 * t);
    const V3 at = from + polar(a, 1, 0.55 + 1.5 * t).normalized() * (0.31 * (1 - 0.3 * t));
    const auto stalk = addPetiole(b, from, at, 0.0075, hair.lerp(b.base, 0.3), {.rows = 5, .cols = 5});
    for (int k = 0; k < 26; k++) {
      const V3 out = polar(k * golden, 1, 0.5 * b.random()).normalized();
      addNeedle(b, stalk((k + 1) / 27.0), out, 0.019, 0.0035, b.varied(hair));
    }
    const V3 dir = polar(a + 0.2 * b.random(), 1, -1.15 + 1.2 * t).normalized();
    const double length = 0.42 * (0.85 + 0.25 * b.rng());
    addLamina(b, at, dir, length, b.varied(b.base, 0.3),
              {.outline = heartOutline({.lobe = 0.34, .width = 0.46, .sharp = 0.62, .gap = 0.01}), .rows = 24,
               .cols = 10, .droop = 0.14, .fold = 0.16, .quilt = 0.012, .wave = 0.12, .waves = 3,
               .axis_row = heartAxis, .paint = [&](double, double x, const Colour& c, int j) {
                 const double q = abs(x);
                 if (q < 0.03) return c.lerp(vein, 0.92);
                 const Colour body = c.lerp(velvet, 0.35);
                 return j % 4 == 0 ? body.lerp(vein, 0.85 * (1 - 0.45 * q)) : body;
               }});
  }
}

// Ground philodendrons. Broad heart leaves nod on long stalks from the soil.
void heartLeaf(Brush& b) {
  const bool is_silver = b.form == "mamei";
  for (int i = 0; i < b.count; i++) {
    const double t = (i + 0.4) / b.count, a = b.phase + i * golden;
    const double reach = 0.5 * (1 - 0.68 * t) * (0.88 + 0.2 * b.rng());
    const V3 at = polar(a, reach, 0.36 + 0.5 * t + 0.06 * b.random());
    addPetiole(b, polar(a, 0.06 * (1 - t)), at, 0.0125, b.base.lerp(b.accent, 0.25),
               {.bow = 0.1, .rows = 7, .cols = 6, .sheath = 0.5});
    const V3 dir = polar(a + 0.2 * b.random(), 1, -0.95 + 1.1 * t).normalized();
    const double length = 0.58 * (0.86 + 0.24 * b.rng());
    addLamina(b, at, dir, length, b.varied(b.base, 0.3),
              {.outline = heartOutline({.lobe = 0.36, .width = 0.42, .sharp = 0.72, .gap = 0.02}), .rows = 24,
               .cols = 10, .droop = 0.16, .fold = 0.18, .quilt = 0.013, .wave = 0.06, .axis_row = heartAxis,
               .paint = [&](double, double x, const Colour& c, int j) {
                 const double q = abs(x);
                 // Silver patches fill the spaces between the green side veins.
                 if (is_silver)
                   return j % 4 && q > 0.12 && q < 0.88
                              ? c.lerp(b.accent, 0.62 * (0.6 + 0.4 * sin(j * 2.3 + 6 * x)))
                              : c;
                 return j % 4 == 0 ? c.lerp(b.accent, 0.42 * (1 - q)) : c;
               },
               .vein = b.base.lerp(b.accent, 0.7)});
  }
}

// Fittonia. Short rooting stems with small paired leaves form a low mat.
void nerve(Brush& b) {
  const Colour green = b.base.lerp(Colour("#3f7a3f"), 0.4);
  for (int i = 0; i < 16; i++) {
    const double a = b.phase + i * golden, u = sqrt((i + 0.2) / 16);
    const auto path = [&](double t) {
      return polar(a + 0.4 * t, u * 1.05 * (0.35 + 0.65 * t),
                   0.05 + (0.42 - 0.2 * u) * t * t + 0.08 * sin(PI * t));
    };
    b.sweep(path, 0.014, green.lerp(Colour("#9a8a6a"), 0.3), {.rows = 5, .cols = 5, .tile = 3});
    for (int j = 0; j < 3; j++)
      for (const double s : {0.0, PI}) {
        const double q = a + s + j * PI / 2 + 0.25 * b.random();
        const double length = 0.4 * (1 - 0.16 * j) * (0.88 + 0.24 * b.rng());
        addLamina(b, path(0.4 + 0.3 * j) + polar(q, 0.03), polar(q, 1, 0.12 + 0.22 * j).normalized(), length,
                  b.varied(green, 0.4),
                  {.outline = oval(0.32, 0.88, 0.52), .rows = 15, .cols = 8, .fold = 0.14, .quilt = 0,
                   // Side veins sweep forward, and rows close up to keep them thin.
                   .row = [](int k) { return (k % 3 == 1 ? k - 0.74 : k % 3 == 2 ? k + 0.74 : k) / 15; },
                   .axis_row = [](double y) { return y - 0.16 * pow(sin(PI * y), 0.8); },
                   .paint = [&](double, double x, const Colour& c, int k) {
                     if (abs(x) < 0.03) return c.lerp(b.accent, 0.6);
                     return k % 3 == 0 && abs(x) < 0.95 ? b.accent : c;
                   },
                   .tile = 3});
      }
  }
}

// --- Gingers, gloxinias and begonias ------------------------------------------

// Costus. Leaves spiral up leaning canes that end in a smooth red cone.
void spiralFlag(Brush& b) {
  const Colour gold("#ffb43a");
  for (int j = 0; j < b.count; j++) {
    const double a = j * golden + b.phase, h = 0.8 + 0.08 * b.random();
    const auto path = [&](double t) { return polar(a + 2.2 * t, 0.06 + t * 0.2, t * h); };
    b.sweep(path, [](double t) { return 0.0135 * (1 - 0.25 * t); }, b.base.lerp(Colour("#94a052"), 0.35),
            {.rows = 14, .cols = 7, .tile = 3});
    for (int i = 0; i < 15; i++) {
      const double t = 0.22 + 0.052 * i;
      addRay(b, path(t), a + i * 1.136, 0.25 * (0.85 + 0.3 * sin(t * 3)), 0.2 + 0.35 * t, 0.044, b.varied(b.base),
             {.rows = 9, .cols = 6, .arch = 0.045, .fold = 0.3, .curve = 0.025, .power = 0.6,
              .paint = [](double, double x, const Colour& c) { return abs(x) < 0.04 ? c * 1.35 : c; }});
    }
    const V3 top = path(1), axis = polar(a + 2.2, 0.12, 1).normalized();
    const double length = 0.17;
    const auto radius = [](double t) {
      return 0.031 * min(1.0, 0.72 + 1.6 * t) * sqrt(max(0.0004, 1 - pow(t, 3.4)));
    };
    // Spiral rows of pressed scales, drawn as raised diamonds on one cone.
    b.sweep([&](double t) { return top + axis * (-0.012 + length * t); }, radius, b.accent,
            {.rows = 20, .cols = 16, .tile = 3,
             .sculpt = [](const V3& place, const V3& centre, double t, double q) {
               const double n = (cos(4 * q + 22 * t) + 1) * 0.5, k = (cos(4 * q - 22 * t) + 1) * 0.5;
               return centre.lerp(place, 1 + 0.14 * sqrt(n * k));
             },
             .paint = [&](double t, double q, const Colour& c, const V3&) {
               const double n = (cos(4 * q + 22 * t) + 1) * (cos(4 * q - 22 * t) + 1) * 0.25;
               return (c * (0.58 + 0.55 * n)).lerp(gold, n > 0.85 ? 0.3 : 0);
             }});
    for (int i = 0; i < 2; i++) {
      const double q = a + 1 + i * 2.4, t = 0.6 + 0.16 * i;
      addTrumpet(b, top + axis * (length * t) + polar(q, radius(t) * 0.9), polar(q, 0.75, 1).normalized(), 0.062,
                 0.0085, Colour("#ff7a2e"),
                 {.flare = 1.1, .lobes = 3, .rows = 4, .cols = 6, .tip = Colour("#ffc04a")});
    }
  }
}

// A nodding, closed bell that rolls back into five lobes.
void addBell(Brush& b, const V3& at, const V3& dir, const V3& side) {
  const V3 other = side.cross(dir).normalized();
  const Colour throat("#6d1247"), pale = b.accent.lerp(Colour("#ffe3f2"), 0.55);
  for (const bool is_inner : {false, true})
    b.patch(is_inner ? 5 : 9, 20, 2, [&](double u, double t) -> Brush::Dot {
      const double q = u * tau, lobe = pow(0.5 + 0.5 * cos(5 * q), 0.45);
      // It starts closed and swells first.
      const double s = is_inner ? 0.05 + 0.62 * t : t, open = clamp((s - 0.62) / 0.38);
      const double r = (0.046 * pow(sin(min(1.0, s * 1.8) * PI * 0.5), 0.7) +
                        0.075 * pow(open, 1.5) * (0.6 + 0.4 * lobe)) * (is_inner ? 0.94 : 1);
      const double y = 0.16 * min(1.0, s / 0.72) + 0.03 * open * (1 - open) * 2 - 0.02 * open * open * lobe;
      return {at + dir * y + side * (cos(q) * r) + other * (sin(q) * r),
              is_inner ? throat.lerp(pale, clamp(t * 1.5 - 0.5))
                       : pale.lerp(b.accent, clamp(open * 2.6 + 0.15)) * (0.95 + 0.12 * open)};
    }, true);
  for (int k = 0; k < 5; k++) {
    const double q = k * tau / 5;
    const V3 out = side * cos(q) + other * sin(q);
    b.blade(at + dir * -0.004, (out + dir * 0.7).normalized(), 0.052, 0, 0.014, b.base.lerp(Colour("#8bab5c"), 0.5),
            {.rows = 4, .cols = 2, .arch = -0.01, .axis = dir});
  }
}

// Sinningia. Quilted velvet leaves lie flat under the bells.
void gloxinia(Brush& b) {
  const int leaves = b.count + 2;
  for (int i = 0; i < leaves; i++) {
    const double t = double(i) / leaves, a = b.phase + i * golden;
    const double length = 0.5 * (1 - 0.35 * t) * (0.92 + 0.14 * b.rng());
    addLamina(b, polar(a, 0.05 * (1 - t), 0.06 + 0.1 * t), polar(a, 1, 0.1 + 0.5 * t).normalized(), length,
              b.varied(b.base.lerp(Colour("#5d8a4e"), 0.35), 0.3),
              {.outline = [margin = oval(0.34, 0.9, 0.5)](double y, double s, double j) -> Rim {
                 const auto [forward, sideways] = margin(y, s, j);
                 return {forward, sideways * (1 + 0.035 * cos(44 * y))};
               },
               .rows = 15, .cols = 8, .droop = 0.2, .fold = 0.18, .quilt = 0.016,
               .paint = [](double, double, const Colour& c, int j) { return j % 2 ? c : c * 1.16; },
               .vein = b.base.lerp(Colour("#b9cf95"), 0.5)});
  }
  for (int j = 0; j < 7; j++) {
    const double a = b.phase + 0.6 + j * golden;
    const V3 at = polar(a, 0.07 + 0.045 * sqrt(j), 0.52 - 0.022 * j + 0.03 * b.random());
    addPetiole(b, polar(a, 0.02, 0.05), at, 0.008, b.base.lerp(Colour("#9c6a5a"), 0.35), {.bow = 0.06, .cols = 6});
    addBell(b, at, polar(a, 1, 0.26 + 0.3 * b.random()).normalized(), polar(a + PI / 2));
  }
}

// Crisp silver dots that lie on a leaf.
void addDots(Brush& b, const std::function<V3(double, double)>& surface, double size) {
  const Colour silver("#eef2ec");
  for (int k = 0; k < 20; k++) {
    const double y = 0.14 + 0.74 * std::fmod(k * 0.7549, 1), x = (std::fmod(k * 0.5698 + 0.3, 1) * 2 - 1) * 0.84,
                 r = size * (0.011 + 0.012 * b.rng());
    const V3 at = surface(x, y), across = (surface(x + 0.03, y) - at).normalized() * r,
             along = (surface(x, y + 0.02) - at).normalized() * (r * 1.5);
    V3 normal = across.cross(along).normalized() * (size * 0.006);
    if (normal.y < 0) normal = -normal;
    b.patch(2, 2, 3, [&](double u, double t) -> Brush::Dot {
      const double e = 2 * u - 1, f = 2 * t - 1, corner = e != 0 && f != 0 ? 0.72 : 1;
      return {at + normal + across * (e * corner) + along * (f * corner), silver};
    });
  }
}

// Angel-wing begonia. The silver dots sit on lopsided leaves with red backs.
void wingBegonia(Brush& b) {
  const Colour petal = b.accent.lerp(Colour("#fff6f4"), 0.7), red("#a8434b"), eye("#f2c445");
  for (int i = 0; i < b.count + 1; i++) {
    const double a = b.phase + i * golden, h = i ? 0.55 + 0.35 * b.rng() : 0.95;
    const V3 foot = polar(a, 0.05 + 0.03 * i);
    const auto path = [&](double t) { return foot + polar(a, 0.05 * t + 0.13 * t * t, h * t); };
    b.sweep(path, [](double t) { return 0.0105 * (1 - 0.45 * t); }, (b.base * 0.8).lerp(Colour("#7c6a4c"), 0.4),
            {.rows = 14, .cols = 7, .tile = 3, .paint = [](double t, double, const Colour& c, const V3&) {
               return c * (0.93 + 0.12 * cos(50 * t));
             }});
    for (int j = 0; j < 8; j++) {
      const double t = 0.24 + j * 0.108;
      const int hand = j % 2 ? 1 : -1;
      const V3 node = path(t);
      const double d = a + hand * 1.15 + 0.3 * b.random();
      const V3 at = node + polar(d, 1, 0.45).normalized() * 0.075;
      b.stem(node, at, 0.0045, 0.0035, Colour("#a5574f"));
      const double size = 0.29 * (0.85 + 0.25 * b.rng()) * (1 - 0.25 * t * t);
      const V3 dir = polar(d, 1, -0.62 + 0.25 * b.random()).normalized();
      const auto surface = addLamina(b, at, dir, size, b.varied(b.base, 0.3),
          {// One half is far wider and forms a rounded basal ear.
           .outline = [=](double y, double s, double) -> Rim {
             const bool is_big = s == hand;
             const double wide = is_big ? 0.42 : 0.2, ear = is_big ? 0.3 : 0.05;
             return {(1 + ear) * pow(y, 0.92) - ear * (1 - y) * min(1.0, 6 * y),
                     wide * pow(sin(PI * pow(y, 0.62)), 0.66)};
           },
           .rows = 13, .cols = 8, .droop = 0.26, .fold = 0.2, .quilt = 0.004, .wave = 0.05,
           .axis_row = [](double y) { return pow(y, 1.15); },
           .paint = [&](double, double x, const Colour& c, int) { return abs(x) > 0.95 ? c.lerp(red, 0.5) : c; }});
      addDots(b, surface, size);
      if (j != 4 && j != 7) continue;
      // Loose clusters hang from a slender forked stalk.
      const V3 hub = node + polar(d - 1.2, 0.09, -0.015);
      b.stem(node, hub, 0.003, 0.0025, b.accent);
      for (int k = 0; k < 9; k++) {
        const double q = golden * k;
        const V3 end = hub + polar(q, 0.05 * sqrt((k + 1) / 9.0), -0.045 - 0.05 * b.rng());
        b.stem(hub, end, 0.0016, 0.0014, b.accent, {.cols = 3});
        if (k % 3 == 2) b.bead(end, 0.009, 0.014, petal, {.rows = 4, .cols = 6, .depth = 0.6});
        else
          addCorolla(b, end, 0.029, petal,
                     {.axis = polar(q, 0.7, -0.7).normalized(), .petals = 4, .cup = 0.35, .width = 0.4, .round = 4,
                      .throat = b.accent, .rows = 4, .cols = 2, .eye = eye});
      }
    }
  }
}

// --- Bromeliads ---------------------------------------------------------------

// Large bromeliads. A wide rosette of waxy straps bears a branched panicle.
void panicleBromeliad(Brush& b) {
  const bool is_giant = b.form == "imperialis";
  const Colour gold("#f7c92f"), wine("#93354a"), flame("#d9632a"), cream = gold.lerp(Colour("#fff4c0"), 0.45);
  for (int i = 0; i < b.count; i++) {
    const double t = double(i) / b.count, a = i * golden + b.phase;
    const double length = (is_giant ? 0.5 : 0.56) * (1 - 0.35 * t) * (0.94 + 0.12 * b.rng());
    const Colour tint = b.varied(
        is_giant ? b.base.lerp(Colour("#5f8b46"), 0.55).lerp(Colour("#8e3446"), 0.18 + 0.4 * t)
                 : b.base.lerp(Colour("#a8b23c"), 0.45 - 0.3 * t), 0.3);
    addRay(b, polar(a, 0.05 * (1 - t), 0.02 + 0.06 * t), a, length, (is_giant ? 0.18 : 0.3) + 1.7 * t,
           is_giant ? 0.066 : 0.034, tint,
           {.rows = 14, .cols = 6, .arch = length * (is_giant ? 0.1 : 0.16), .fold = is_giant ? 0.35 : 0.55,
            .twist = 0.12 * b.random(), .power = 0.3, .flare = is_giant ? 0.05 : -0.3,
            .paint = [&](double s, double x, const Colour& c) {
              return is_giant ? (c * 1.05).lerp(wine, 0.55 * clamp(s * 2.2 - 1.25) + (abs(x) > 0.9 ? 0.25 : 0))
                              : (c * 1.08).lerp(flame, 0.35 * s * t);
            }});
  }
  const Colour skin = is_giant ? b.accent.lerp(b.base, 0.25) : b.accent;
  b.sweep([](double t) { return V3{0.012 * sin(4 * t), t, 0}; },
          [&](double t) { return (is_giant ? 0.017 : 0.0085) * (1 - 0.7 * t); }, skin,
          {.rows = 14, .cols = 7, .tile = 3});
  const int arms = is_giant ? 26 : 13;
  for (int i = 0; i < arms; i++) {
    const double t = double(i) / (arms - 1), d = b.phase + i * golden;
    const V3 foot = upward * (is_giant ? 0.44 + 0.54 * t : 0.56 + 0.42 * t);
    const double reach = (is_giant ? 0.2 : 0.21) * (1 - 0.72 * t) + 0.035, rise = is_giant ? 0.32 : 0.85 + 0.5 * t;
    const auto path = [&](double s) { return foot + polar(d, reach * s, reach * rise * pow(s, 1.3)); };
    b.sweep(path, [&](double s) { return (is_giant ? 0.006 : 0.0034) * (1 - 0.5 * s); }, skin,
            {.rows = 4, .cols = 5, .tile = 3});
    addRay(b, foot, d, is_giant ? 0.085 * (1 - 0.6 * t) : 0.06, 0.7, is_giant ? 0.026 * (1 - 0.5 * t) : 0.011,
           is_giant ? b.base.lerp(b.accent, 0.4 + 0.5 * t) : b.accent, {.rows = 5, .cols = 4, .tile = 3, .fold = 0.6});
    const int n = int(max(5.0, rounded((is_giant ? 9 : 14) * (1 - 0.45 * t))));
    for (int j = 0; j < n; j++) {
      const double s = 0.14 + 0.86 * j / (n - 1), q = d + (j % 2 ? 1 : -1) * (is_giant ? 0.95 : 0.62);
      const V3 node = path(s);
      if (is_giant) {
        addRay(b, node, q, 0.042, 0.65, 0.0115, skin, {.rows = 3, .cols = 4, .tile = 3, .fold = 0.7});
        for (int k = 0; j % 2 == i % 2 && k < 3; k++)
          addRay(b, node, q + (k - 1) * 0.55, 0.075, 0.95 - 0.35 * abs(k - 1), 0.0055, cream,
                 {.rows = 4, .cols = 1, .tile = 2, .arch = 0.012, .fold = 0.2});
      } else {
        // Boat-shaped bracts overlap in two flat ranks on every branch.
        addRay(b, node, q, 0.05 * (1 - 0.3 * s), 0.75, 0.0125,
               b.accent.lerp(gold, clamp(0.12 + 0.95 * s + 0.35 * b.random())),
               {.rows = 5, .cols = 4, .tile = 3, .arch = -0.004, .fold = 0.95, .power = 0.6, .flare = -0.5,
                .paint = [&](double u, double, const Colour& c) {
                  return c.lerp(gold, 0.75 * clamp(u * 1.8 - 0.8));
                }});
      }
    }
  }
}

// Neoglaziovia. Banded whips around a loose spike.
void whipBromeliad(Brush& b) {
  const Colour white("#e9ece2");
  for (int i = 0; i < 13; i++) {
    const double a = b.phase + i * golden, u = sqrt((i + 0.2) / 13), length = 0.95 * (0.78 + 0.26 * b.rng());
    b.sweep([&](double t) {
      return polar(a, 0.03 + u * (0.34 * t + 0.2 * t * t), length * (t - 0.2 * u * t * t));
    }, [](double t) { return 0.0115 * (1 - 0.93 * pow(t, 2.2)); }, b.varied(b.base),
            {.rows = 26, .cols = 5, .tile = 3, .paint = [&](double t, double, const Colour& c, const V3&) {
               return int(rounded(t * 26)) % 4 < 2 ? c * 0.85 : c.lerp(white, 0.85);
             }});
  }
  const auto top = [](double t) { return V3{0.05 * t * t, 0.98 * t, 0.02 * t}; };
  b.sweep(top, [](double t) { return 0.0075 * (1 - 0.45 * t); }, b.accent, {.rows = 9, .cols = 6, .tile = 3});
  for (int i = 0; i < 30; i++) {
    const double t = i / 30.0;
    const V3 at = top(0.52 + 0.46 * t), dir = polar(i * golden, 1, 0.35 + 0.7 * t).normalized(), tip = at + dir * 0.032;
    b.stem(at, tip, 0.0035, 0.0045, b.accent, {.cols = 4});
    addPulp(b, tip, dir, 0.034, 0.0085, 0.0085, b.accent, {.neck = 0.6, .keel = 0, .rows = 4, .cols = 5});
    if (t > 0.25)
      addTrumpet(b, tip + dir * 0.028, dir, 0.035 * (1 - 0.4 * t), 0.006, Colour("#8c1f6e"),
                 {.flare = 1.1, .lobes = 3, .rows = 3, .cols = 5, .cut = 0.2});
  }
}

// Bromelia. Straps with hooked spines around a mealy spike.
void hookedBromeliad(Brush& b) {
  const Colour red("#c23a36"), spine("#6d3524"), meal("#e2dccb");
  for (int i = 0; i < b.count; i++) {
    const double t = double(i) / b.count, a = b.phase + i * golden, pitch = 0.18 + 1.5 * t;
    const double length = 0.92 * (1 - 0.35 * t) * (0.9 + 0.18 * b.rng()), reach = length / sqrt(1 + pitch * pitch);
    const double w = 0.0175, arch = 0.09 * length;
    const Colour tint = b.base.lerp(Colour("#7f9445"), 0.4).lerp(red, clamp((t - 0.35) * 1.7));
    b.blade({}, a, reach, reach * pitch, w, b.varied(tint, 0.3),
            {.rows = 9, .cols = 2, .arch = arch, .fold = 0.6, .power = 0.28, .flare = -0.9,
             .paint = [&](double u, double x, const Colour& c) {
               return (c * 1.08).lerp(red, abs(x) > 0.9 ? 0.4 : 0.15 * u);
             }});
    // Hooked brown spines line both margins.
    const V3 out = polar(a), side = out.cross(upward);
    for (int k = 1; k < 9; k++)
      for (const int s : {-1, 1}) {
        const double u = k / 9.5, half = w * (0.012 + pow(sin(PI * u), 0.28) * (1 - 0.9 * (u - 0.5)));
        const V3 at = polar(a, reach * u, reach * pitch * u + arch * 4 * u * (1 - u) + 0.6 * half) +
                      side * (s * half * 0.94);
        addNeedle(b, at, (side * s + out * ((k + (s > 0)) % 2 ? 0.8 : -0.5)).normalized(), 0.017, 0.01, spine, out);
      }
  }
  // The spike is mealy white, with bracts and small violet flowers.
  const auto top = [](double t) { return upward * (0.92 * t); };
  b.sweep(top, [](double t) { return 0.023 * (1 - 0.35 * t); }, meal.lerp(red, 0.2),
          {.rows = 8, .cols = 8, .tile = 3});
  for (int i = 0; i < 56; i++) {
    const double t = i / 56.0, a = i * golden, size = 0.05 * (1 - 0.45 * t);
    const V3 at = top(0.46 + 0.54 * t), dir = polar(a, 1, 0.45 + 1.4 * t * t).normalized();
    if (i % 9 == 0 && t < 0.7)
      addRay(b, at, a, 0.13 * (1 - 0.6 * t), 0.35, 0.013, red.lerp(meal, 0.35), {.rows = 5, .cols = 3, .fold = 0.5});
    addPulp(b, at + dir * 0.006, dir, size, 0.012, 0.011, b.varied(meal, 0.2),
            {.neck = 0.7, .keel = 0, .rows = 4, .cols = 5});
    if (i % 2)
      b.bead(at + dir * (size * 1.02), 0.0052, 0.009, Colour("#7a53a8"), {.axis = dir, .rows = 3, .cols = 5});
  }
}

}  // namespace

Form jungleForm(const Row& nature) {
  const std::string_view f = nature.text("form");
  if (std::ranges::find(spikes, f, &Spike::form) != std::end(spikes)) return heliconia;
  if (f == "montrichardia") return arrowhead;
  if (f == "seguine") return dumbcane;
  if (f == "verrucosum") return velvetLeaf;
  if (f == "mamei" || f == "pastazanum") return heartLeaf;
  if (f == "albivenis") return nerve;
  if (f == "scaber") return spiralFlag;
  if (f == "sinningia") return gloxinia;
  if (f == "maculata") return wingBegonia;
  if (f == "imperialis" || f == "blanchetiana") return panicleBromeliad;
  if (f == "variegata") return whipBromeliad;
  return f == "laciniosa" ? hookedBromeliad : nullptr;
}

}  // namespace treegen
