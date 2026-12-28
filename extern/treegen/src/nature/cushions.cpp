// Mosses, liverworts and lichens that cover the ground. Ported from nature/cushions.js.
#include "nature/forms.hpp"
#include "nature/parts.hpp"

namespace treegen {

using std::abs, std::cos, std::max, std::min, std::pow, std::sin, std::sqrt;

namespace {

// The axis of a shoot on the carpet: upright in the middle, splayed at the rim.
V3 splay(Brush& b, double a, double q, double k) {
  const double angle = a + 0.6 * b.random(), out = k * pow(q, 3) + 0.14 * b.random();
  return polar(angle, out, 1).normalized();
}

// --- Mosses -----------------------------------------------------------------

// Starry heads crowd into a level carpet. Threadlike branches radiate from every head, paler and more upright at its
// centre.
void sphagnum(Brush& b) {
  const Mound surface = addMound(b, 1.3, 0.4, b.base.lerp(b.accent, 0.18), {.bumps = 0.05, .rows = 9, .cols = 30});
  const int heads = b.count * 15;
  const Colour young = b.accent.lerp(Colour("#e7c85c"), 0.45);
  for (int i = 0; i < heads; i++) {
    const double a = b.phase + i * golden, q = sqrt((i + 0.4) / heads) * 0.99;
    const V3 at = surface(a, q), axis = splay(b, a, q, 1.3);
    const double size = 0.112 * (0.8 + 0.4 * b.rng()), ripe = square(b.rng());
    const Colour tint = b.varied(b.base.lerp(b.accent, 0.25 + 0.4 * ripe), 0.4);
    for (int k = 0; k < 17; k++) {
      const bool is_inner = k > 10;
      const double lift = is_inner ? 1.15 : 0.28 + 0.2 * b.rng();
      const V3 ray = polar(i + k * golden), flat = (ray + axis * -ray.dot(axis)).normalized();
      const V3 dir = (flat + axis * lift).normalized(), root = at + axis * (is_inner ? 0.05 : 0.036);
      const double length = size * (is_inner ? 0.62 : 1.05);
      addHair(b, [&](double t) { return root + dir * (length * t) + axis * (is_inner ? 0 : -0.35 * length * t * t); },
              is_inner ? 0.031 : 0.036, is_inner ? tint.lerp(young, 0.35 + 0.4 * ripe) : tint,
              {.rows = 2, .tilt = 0.4 * b.random(), .taper = 0.72, .tile = 2});
    }
  }
}

// Smooth catkin-like shoots pack into a silver cushion.
void bryum(Brush& b) {
  const Mound surface = addMound(b, 1.5, 0.5, b.base.lerp(b.accent, 0.22), {.bumps = 0.07, .rows = 9, .cols = 28});
  const int shoots = int(rounded(b.count * 12.5));
  const Cover cover(shoots, 1.5, 0.5);
  for (int i = 0; i < shoots; i++) {
    const double a = b.phase + i * golden, q = cover(i) * 0.995;
    const V3 at = surface(a, q), axis = splay(b, a, q, 1.2);
    const double h = 0.085 + 0.035 * b.rng();
    b.bead(at + axis * (h * 0.75), 0.05, h, b.base.lerp(b.accent, 0.35 + 0.4 * b.rng()),
           {.axis = axis, .rows = 4, .cols = 6, .tile = 1, .shape = [](double z, double) { return 1 - 0.28 * z; },
            // Overlapping leaf tips lose their green, so shoots pale upwards.
            .paint = [&](double t, double, const Colour& c, const V3&) {
              return (c * (0.72 + 0.35 * t)).lerp(b.accent, 0.75 * t * t);
            }});
  }
  for (int i = 0; i < 9; i++) {
    const double a = b.phase + 1.3 + i * golden, h = 0.36 + 0.14 * b.rng();
    const V3 at = surface(a, 0.75 * sqrt(i / 9.0));
    // The red stalk hooks over and the capsule nods.
    const auto path = [&](double t) {
      return at + upward * (h * sin(min(1.18, t * 1.2) * 1.62)) + polar(a) * (0.09 * pow(max(0.0, t - 0.55), 1.2) * 4);
    };
    b.sweep(path, 0.0095, Colour("#a4502f"), {.rows = 8, .cols = 4});
    const V3 nod = polar(a, 0.25, -1);
    b.bead(path(1) + nod * 0.05, 0.03, 0.06, b.accent.lerp(Colour("#8d8a3e"), 0.5 + 0.2 * b.random()),
           {.axis = nod.normalized(), .rows = 4, .cols = 6, .shape = [](double z, double) { return 1 + 0.15 * z; }});
  }
}

// Leucobryum: low domes covered in fine pale needles.
void cushion(Brush& b) {
  const Colour pale = b.accent.lerp(Colour("#dfe8cf"), 0.5), deep = b.base.lerp(b.accent, 0.35);
  struct Spot {
    V3 middle;
    double radius, height;
  };
  std::vector<Spot> spots{{{}, 1, 1}};
  for (int i = 0; i < 6; i++) {
    const double a = b.phase + i * tau / 6 + 0.35 * b.random();
    const double x = cos(a) * (1.05 + 0.2 * b.rng()), z = sin(a) * (1.05 + 0.2 * b.rng());
    const double r = 0.58 + 0.24 * b.rng(), h = 0.6 + 0.22 * b.rng();
    spots.push_back({{x, 0, z}, r, h});
  }
  for (const auto& [middle, r, h] : spots) {
    const auto surface = [&](double a, double q) {
      return polar(a, r * q * (1 + 0.05 * sin(3 * a + middle.x * 5)), h * 0.86 * sqrt(max(0.0, 1 - pow(q, 2.3)))) +
             middle;
    };
    // The first row closes the underside, which shows when the moss grows on a branch.
    b.patch(10, 20, 3, [&](double u, double t, int j, int) -> Brush::Dot {
      return {j ? surface(u * tau, 1 - (j - 1) / 9.0) : middle, deep.lerp(pale, 0.3) * (0.55 + 0.45 * t)};
    }, true);
    const int n = int(rounded(b.count * 105 * r * r));
    for (int i = 0; i < n; i++) {
      const double a = i * golden, q = sqrt((i + 0.4) / n) * 0.985;
      const V3 at = surface(a, q), axis = polar(a, 1.25 * pow(q, 2.2), 1.02 - 0.75 * pow(q, 4)).normalized();
      const V3 dir = (axis + polar(b.rng() * tau) * 0.42).normalized();
      const double length = 0.1 + 0.055 * b.rng();
      const Colour tint = deep.lerp(pale, 0.3 + 0.7 * b.rng());
      addHair(b, [&](double t) { return at + dir * (length * (t - 0.12)); }, 0.03, tint,
              {.rows = 1, .tilt = b.rng() * PI, .taper = 0.88, .tile = 2});
      if (i % 2)
        addHair(b, [&](double t) { return at + dir * (length * 0.8 * t) + polar(i) * (0.05 * t); }, 0.028, tint * 0.88,
                {.rows = 1, .tilt = b.rng() * PI, .taper = 0.88, .tile = 2});
    }
  }
}

// Polytrichum stands as separate wiry stems. Narrow leaves spread from each like the needles of a pine seedling,
// tightest at the starry top.
void haircap(Brush& b) {
  const int stems = b.count * 13;
  for (int i = 0; i < stems; i++) {
    const double a = b.phase + i * golden, q = sqrt((i + 0.4) / stems);
    const double h = (0.42 + 0.22 * b.rng()) * (1 - 0.3 * pow(q, 3));
    const V3 foot = polar(a, 0.94 * q), lean = polar(a, 0.12 * q * q + 0.05 * b.random());
    const auto path = [&](double t) { return foot + upward * (h * t) + lean * (t * t); };
    addHair(b, path, 0.014, b.base.lerp(Colour("#7a4b2c"), 0.6), {.rows = 2, .tilt = double(i), .taper = 0.4});
    const Colour green = b.base.lerp(b.accent, 0.15 + 0.35 * b.rng()), tint = b.varied(green, 0.5);
    for (int k = 0; k < 22; k++) {
      const double t = 0.2 + 0.8 * pow(k / 21.0, 0.72);
      const V3 at = path(t), out = polar(i + k * golden);
      const double length = 0.125 * (1 - 0.35 * pow(t, 8)), rise = 0.25 + 0.75 * pow(t, 5);
      addHair(b, [&](double s) {
        return at + out * (length * s) + upward * (length * (rise * s - 0.42 * s * s * (1 - pow(t, 6))));
      }, 0.0165, tint.lerp(b.accent, 0.45 * pow(t, 3)), {.rows = 2, .taper = 0.9, .tile = 1});
    }
    if (i % 6) continue;
    const double facing = b.rng() * tau;
    const V3 top = path(1), tip = top + polar(facing, 0.05, 0.34 + 0.16 * b.rng());
    addHair(b, [&](double t) { return top.lerp(tip, t); }, 0.0095, Colour("#a4502c"),
            {.rows = 1, .tilt = 1, .taper = 0.2});
    b.bead(tip + upward * 0.02, 0.019, 0.042, Colour("#c79245"),
           {.axis = polar(a, 0.4, 1).normalized(), .rows = 4, .cols = 5,
            .shape = [](double z, double) { return 1 - 0.25 * z; }});
  }
}

// --- Liverworts and leafy lichens -------------------------------------------

struct ThallusStyle {
  double lift, droop, cup, wave;
  int rows;
  std::function<double(double)> lobes{};
  std::function<Colour(double, double, const Colour&)> paint{};
};

// Flat ribbons fork again and again. Each piece overlaps the last, so the thallus stays one continuous sheet with blunt
// notched ends.
void addThallus(Brush& b, const V3& at, double a, double length, double w, int depth, const Colour& tint,
                const ThallusStyle& style) {
  const bool is_last = !depth;
  const double from = PI / 2 - (style.lift + 0.1 * b.random()), bend = 0.25 * b.random();
  const Sheet sheet = addSheet(b, at, a, length, w, tint,
                               {.from = from, .to = from + style.droop, .widest = is_last ? 0.5 : 0.85, .narrow = 0.82,
                                .tip = is_last ? 0.48 : 0.2, .cup = style.cup, .wave = style.wave, .waves = 1.5,
                                .lobes = style.lobes, .curve = bend, .tile = 3, .cols = 6, .rows = style.rows,
                                .light = {0.94, 1.06}, .rib = 0, .paint = style.paint});
  if (is_last) return;
  const V3 end = sheet(0, 0.8) + polar(a, -0.1 * length);
  for (const int s : {-1, 1}) {
    const double facing = a + bend + s * (0.42 + 0.22 * b.rng());
    addThallus(b, end, facing, length * (0.78 + 0.2 * b.rng()), w * 0.88, depth - 1, tint, style);
  }
}

void marchantia(Brush& b) {
  const ThallusStyle style{.lift = 0.07, .droop = 0.1, .cup = 0.14, .wave = 0.12, .rows = 6,
                           .paint = [&](double, double x, const Colour& c) {
                             return (c * (1.02 - 0.24 * max(0.0, 1 - 5 * abs(x)))).lerp(b.accent, 0.4 * pow(abs(x), 3));
                           }};
  for (int i = 0; i < b.count; i++) {
    const double a = b.phase + i * golden;
    const V3 foot = polar(a, 0.55 * sqrt((i + 0.05) / b.count), 0.015 + 0.03 * b.rng());
    const double facing = a + 0.5 * b.random();
    addThallus(b, foot, facing, 0.33, 0.125, 2, b.varied(b.base, 0.4), style);
    if (i % 2 == 0) {
      // Round splash cups hold the gemmae on the upper surface.
      const V3 at = foot + polar(a + 0.2, 0.2, 0.045);
      b.patch(3, 10, 3, [&](double u, double t) -> Brush::Dot {
        return {at + polar(u * tau, 0.045 * (0.25 + 0.75 * t), 0.045 * t * t),
                b.base.lerp(b.accent, 0.6) * (0.6 + 0.5 * t)};
      }, true);
    }
    if (i % 3 != 1) continue;
    const V3 top = foot + polar(a + 0.6, 0.12, 0.62 + 0.35 * b.rng());
    b.sweep([&](double t) { return foot.lerp(top, t) + polar(a) * (0.05 * sin(PI * t)); }, 0.016,
            b.accent.lerp(b.base, 0.35), {.rows = 5, .cols = 5});
    // Nine drooping fingers form the little palm of the female stalk.
    for (int k = 0; k < 9; k++)
      addSheet(b, top, a + k * tau / 9, 0.17, 0.028, b.accent.lerp(b.base, 0.25),
               {.from = 1.1, .to = 2.25, .widest = 0.5, .narrow = 0.7, .tip = 0.5, .cup = -0.7, .cols = 2,
                .rows = b.close ? 6 : 4});
  }
}

void lungwort(Brush& b) {
  // Dark pits between pale ridges, as in lung tissue, staggered on every second row.
  const auto is_pit = [](double t, double x) {
    const int row = int(rounded(t * 9)), col = int(rounded((x + 1) * 3));
    return row % 2 == 1 && (row % 4 == 1 ? col % 2 == 1 : col == 2 || col == 4);
  };
  const ThallusStyle style{.lift = 0.27, .droop = 0.2, .cup = 0.1, .wave = 0.16, .rows = 9,
                           .lobes = [](double s) { return 1 + 0.12 * sin(9 * s); },
                           .paint = [&](double t, double x, const Colour& c) {
                             const bool is_dark = is_pit(t, x);
                             return (c * (is_dark ? 0.66 : 1.12)).lerp(b.accent, is_dark ? 0.1 : 0.45);
                           }};
  const int n = b.count + 3;
  for (int i = 0; i < n; i++) {
    const double q = double(i) / n, a = b.phase + i * golden, facing = a + 0.3 * b.random();
    const Colour green = b.base.lerp(b.accent, 0.15 + 0.2 * b.rng());
    addThallus(b, polar(a, 0.34 * sqrt(q), 0.12 + 0.2 * (1 - q)), facing, 0.42, 0.115, i % 3 ? 2 : 1,
               b.varied(green, 0.4), style);
  }
}

// Xanthoria hugs the bark: small round lobes at the edge, crowded fruiting discs with raised rims towards the middle.
void shield(Brush& b) {
  const Colour yellow = b.base.lerp(b.accent, 0.45), orange = b.base.lerp(Colour("#d2691a"), 0.4) * 0.95;
  const auto dome = [](double q) { return 0.085 * sqrt(max(0.0, 1 - q * q)); };
  for (int i = 0; i < b.count; i++) {
    const double a = b.phase + i * golden, r = b.width * (i ? 0.62 + 0.4 * b.rng() : 1.25);
    const V3 centre = polar(a, i ? 1.12 + 0.35 * b.rng() : 0);
    b.patch(6, 26, 3, [&](double u, double t) -> Brush::Dot {
      const double d = u * tau, rough = 0.018 * sin(9 * d + 7 * t + i) * sin(5 * t + 4 * d);
      return {centre + polar(d) * (r * 0.8 * t) + upward * (dome(t * 0.9) + rough * (1 - t * 0.5)),
              b.base.lerp(b.accent, 0.25 + 0.35 * t) * (0.92 + 5 * rough)};
    }, true);
    const int lobes = i ? 46 : 84;
    for (int k = 0; k < lobes; k++) {
      // Lobes shingle outwards at uneven distances and headings.
      const double q = 0.2 + 0.62 * sqrt((k + 0.5) / lobes) + 0.05 * b.random(), d = a + k * golden;
      const double facing = d + 0.7 * b.random(), length = r * (0.24 + 0.1 * b.rng()),
                   width = r * (0.085 + 0.05 * b.rng());
      addSheet(b, centre + polar(d, r * q, dome(q) + 0.008), facing, length, width, b.varied(yellow, 0.35),
               {.from = 1.3, .to = 1.75, .widest = 0.66, .narrow = 0.5, .tip = 0.42, .cup = 0.3, .wave = 0.13,
                .tile = 3, .cols = 4, .rows = 6, .light = {0.8, 1.08}, .rib = 0,
                .paint = [&](double t, double x, const Colour& c) {
                  return c.lerp(b.accent, 0.5 * max(pow(t, 3), pow(x, 4)));
                }});
    }
    const int discs = i ? 16 : 30;
    for (int k = 0; k < discs; k++) {
      const double q = 0.62 * sqrt((k + 0.3) / discs), size = r * (0.045 + 0.06 * b.rng() * (1.1 - q));
      const V3 at = centre + polar(k * golden, r * q, dome(q) + 0.03);
      b.patch(3, 10, 3, [&](double u, double t, int j, int) -> Brush::Dot {
        constexpr double heights[] = {0.12, 0.2, 0.5, -0.3};
        return {at + polar(u * tau, size * (j < 3 ? t * 1.4 : 0.72), size * heights[j]), j == 2 ? b.accent : orange};
      }, true);
    }
  }
}

// --- Shrubby lichens --------------------------------------------------------

struct Grey {
  Colour foot, tip;
};

void addReindeerBranch(Brush& b, const V3& root, const V3& dir, double length, double r, int depth, const V3& comb,
                       const Grey& grey) {
  const double sag = depth < 2 ? 0.34 : 0.06;
  const auto path = [&](double t) {
    return root + dir * (length * t) + comb * (sag * length * t * t) + upward * (-sag * 0.8 * length * t * t);
  };
  const Colour tint = grey.foot.lerp(grey.tip, 0.95 - 0.22 * depth);
  if (depth > 1) b.sweep(path, [=](double t) { return r * (1 - 0.4 * t); }, tint, {.rows = 2, .cols = 4, .tile = 3});
  else
    addHair(b, path, r * 3, tint,
            {.rows = depth ? 2 : 1, .tilt = b.rng() * PI, .taper = depth ? 0.3 : 0.55, .tile = 3});
  for (int i = 0; depth && i < 4; i++) {
    const V3 from = path(i ? (depth > 3 ? 0.26 : 0.45) + 0.18 * i : 1), spin = polar(b.rng() * tau + i * golden);
    const V3 out = (dir * 0.62 + spin * (0.72 + 0.2 * b.random()) + upward * 0.12).normalized();
    addReindeerBranch(b, from, out, length * (0.63 + 0.16 * b.rng()), r * 0.7, depth - 1, comb, grey);
  }
}

// Reindeer lichen divides in fours all the way to short blunt grey-white tips that lean over to one side, which closes
// each clump into a soft puff.
void reindeer(Brush& b) {
  const Grey grey{b.base.lerp(b.accent, 0.6), b.accent.lerp(Colour("#e6eef0"), 0.8)};
  const int clumps = b.count + 18;
  for (int i = 0; i < clumps; i++) {
    const double a = b.phase + i * golden, q = sqrt((i + 0.3) / clumps);
    const double length = 0.27 * (1 - 0.24 * q * q) * (0.85 + 0.25 * b.rng());
    addReindeerBranch(b, polar(a, 0.72 * q), polar(a, 0.75 * pow(q, 1.6), 1).normalized(), length, 0.017, 4,
                      polar(a + 0.5 * b.random()), grey);
  }
}

// A small uneven scarlet cap.
void addCap(Brush& b, const V3& at, const V3& axis, double size) {
  const double k = b.rng() * tau, height = size * (0.62 + 0.3 * b.rng());
  b.bead(at + axis * (0.35 * size), size, height, b.varied(b.accent, 0.5),
         {.axis = axis, .rows = 4, .cols = 7, .angle = k, .shape = [=](double z, double a) {
            return 1 + 0.2 * sin(2 * a + k) + 0.13 * sin(3 * a - k) + 0.15 * z;
          }});
}

// Thin crusty stalks fork near the top and end in caps. Overlapping grey-green scales cover the ground between them.
void soldiers(Brush& b) {
  const Colour pale = b.base.lerp(Colour("#cfdcc4"), 0.62);
  const Mound surface = addMound(b, 0.98, 0.1, b.base.lerp(pale, 0.35), {.bumps = 0.2, .rows = 5, .cols = 24});
  const int scales = b.count * 9;
  for (int i = 0; i < scales; i++) {
    const double a = b.phase + i * golden, q = sqrt((i + 0.5) / scales);
    const double facing = a + 1.2 * b.random(), length = 0.13 + 0.05 * b.rng();
    addSheet(b, surface(a, q) + upward * 0.01, facing, length, 0.05, pale,
             {.from = 0.5 + 0.9 * b.rng(), .to = 1.9, .widest = 0.65, .narrow = 0.5, .tip = 0.4, .cup = 0.3,
              .wave = 0.2, .tile = 3, .cols = 2, .rows = 3, .light = {0.62, 1.08}, .rib = 0});
  }
  const int stalks = int(rounded(b.count * 1.65));
  for (int i = 0; i < stalks; i++) {
    const double a = b.phase + 0.8 + i * golden, q = sqrt((i + 0.3) / stalks);
    const double h = (1 - 0.35 * q * q) * (0.55 + 0.4 * b.rng()), k = b.rng() * tau;
    const V3 foot = surface(a, 0.88 * q), lean = polar(a + 0.7 * b.random(), 0.05 + 0.16 * q), sway = polar(k, 0.035);
    const auto path = [&](double t) { return foot + upward * (h * t) + lean * (t * t) + sway * sin(5 * t + k); };
    const Colour tint = b.varied(pale, 0.45);
    const double r = 0.029 + 0.01 * b.rng();
    // Flakes roughen the skin and leave darker bare patches.
    b.sweep(path, [=](double t) { return r * (1.1 - 0.25 * t); }, tint,
            {.rows = 7, .cols = 6, .tile = 3, .sculpt = [=](const V3& at, const V3& centre, double t, double u) {
               return at.lerp(centre, 0.24 * sin(3 * u + 17 * t + k));
             }, .paint = [=](double t, double u, const Colour& c, const V3&) {
               return c * (0.84 + 0.2 * t + 0.16 * sin(3 * u + 17 * t + k));
             }});
    const int forks = 2 + int(2.6 * b.rng());
    for (int j = 0; j < forks; j++) {
      const V3 from = path(j ? 0.98 - 0.13 * j : 0.98), dir = polar(k + j * golden, j ? 0.75 : 0.25, 1).normalized();
      const V3 end = from + dir * (0.09 + 0.09 * b.rng());
      b.stem(from, end, r * 0.74, r * 0.85, tint, {.cols = 5, .tile = 3});
      addCap(b, end, dir, 0.04 + 0.022 * b.rng());
      if (j < 2) addCap(b, end + polar(k + 2 * j, 0.05, -0.025), dir, 0.028 + 0.012 * b.rng());
    }
  }
}

constexpr std::pair<std::string_view, Form> forms[] = {
    {"soldiers", soldiers},     {"sphagnum", sphagnum}, {"bryum", bryum},   {"cushion", cushion},  {"haircap", haircap},
    {"marchantia", marchantia}, {"lungwort", lungwort}, {"shield", shield}, {"reindeer", reindeer},
};

}  // namespace

Form cushionForm(const Row& nature) {
  const auto found = std::ranges::find(forms, nature.text("form"), &std::pair<std::string_view, Form>::first);
  return found == std::end(forms) ? nullptr : found->second;
}

}  // namespace treegen
