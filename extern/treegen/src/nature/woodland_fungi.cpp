// Unusual fungi: cups, stars, shelves, corals and a mane of spines. Ported from nature/woodland-fungi.js.
#include "nature/forms.hpp"
#include "nature/turned.hpp"

namespace treegen {

using std::cos, std::max, std::min, std::pow, std::sin, std::sqrt;

namespace {

// Elf cups, and birds' nests with small eggs inside.
void addCup(Brush& b, const V3& root, double a, double r, double h, bool is_nest) {
  const Colour pale("#f4d4ad");
  const auto profile = [=](double k, double d) -> Turning {
    if (is_nest)
      return {r * sqrt(k) * (0.78 + 0.34 * k * k + 0.02 * cos(14 * d) * k), h * pow(max(0.0, k - 0.1), 1.4) * 1.06};
    // A short, flat-footed stub that opens into the bowl.
    const double wavy = 1 + (0.05 * sin(3 * d + a) + 0.03 * sin(5 * d - 2 * a)) * pow(k, 3);
    return {r * (0.27 * min(1.0, k * 7.1) + 0.7 * pow(max(0.0, (k - 0.2) / 0.8), 0.95) - 0.05 * pow(k, 9)) * wavy,
            h * (0.12 * min(1.0, max(0.0, k - 0.141) * 7) + 0.82 * pow(max(0.0, k - 0.1), 2.2) * 1.26) * wavy};
  };
  addVessel(b, root, profile, r * (is_nest ? 0.1 : 0.085),
            {.rows = b.close ? 32 : 22, .cols = b.close ? 60 : is_nest ? 42 : 34, .tile = is_nest ? 0 : 3,
             .warp = [=](V3& at, double k, double d, double span) { at += upward * (k * 0.08 * span * cos(a + d)); },
             .paint = [&](double k, double d, bool is_inner) {
               return (is_inner ? b.accent : b.base).lerp(pale, pow(k, 60) * 0.5) *
                      ((is_inner ? 0.74 : 0.7) + 0.32 * k + (is_nest && is_inner ? 0.12 * cos(14 * d) : 0));
             }});
  if (!is_nest) return;
  // Shaggy hairs on the outer wall and the rim, then the eggs.
  const int hairs = b.close ? 80 : 48;
  for (int j = 0; j < hairs; j++) {
    const double k = 0.28 + 0.72 * sqrt(b.rng()), d = j * golden;
    const V3 at = root + polar(d) * (r * sqrt(k) * (0.8 + 0.35 * k * k)) +
                  upward * (h * pow(k - 0.1, 1.4) * 1.06 + k * 0.08 * r * cos(a + d));
    const double length = r * (0.1 + 0.1 * b.rng()), rise = r * 0.15 * b.rng();
    b.blade(at, d, length, rise, r * 0.036, b.varied(b.base), {.rows = 2, .cols = 1, .tile = 0});
  }
  for (int j = 0; j < 5; j++) {
    const V3 egg = root + polar(j * golden + a) * (r * 0.25 * sqrt(double(j))) + upward * (h * (0.56 + 0.05 * b.rng()));
    b.bead(egg, r * 0.23, h * 0.075, b.varied(Colour("#aba691")),
           {.axis = polar(j * golden, 0.37, 0.929).normalized(), .rows = 4, .cols = 9});
  }
}

// Rounded branches from one shared base that fork again and again.
void addAntler(Brush& b, const V3& from, const V3& dir, double length, double r, int depth, const Colour& tint) {
  const V3 bow = polar(b.rng() * tau, length * 0.13);
  const bool is_last = depth == 0;
  const auto path = [&](double t) {
    const double s = is_last ? 1 - square(1 - t) : t;
    return from + dir * (length * s) + bow * sin(PI * s);
  };
  b.sweep(path, [&](double t) { return r * (is_last ? 0.98 * sqrt(max(0.0, 1 - pow(t, 4))) : 1 - 0.1 * t); }, tint,
          {.rows = is_last ? 5 : 3, .cols = b.close ? 8 : 5, .tile = 3,
           .paint = [&](double t, double, const Colour& c, const V3&) {
             return c.lerp(b.accent, (is_last ? 0.5 : 0.16) * t) * (0.84 + 0.05 * (4 - depth) + 0.05 * t);
           }});
  if (is_last) return;
  const double a = b.rng() * tau;
  const V3 end = path(0.97);
  for (const int s : {1, -1}) {
    const double lean = s * (0.42 + 0.2 * b.rng()), rise = 0.32 + 0.12 * b.random();
    const V3 next = (dir + polar(a) * lean + upward * rise).normalized();
    addAntler(b, end, next, length * (0.68 + 0.22 * b.rng()), r * 0.84, depth - 1, tint);
  }
}

// A ball with a mouth on a star of lobes.
void addEarthstar(Brush& b, int i, const V3& root, double a, double r) {
  const V3 middle = root + upward * (r * 0.78);
  const int lobes = 7 + i;
  for (int j = 0; j < lobes; j++)
    b.blade(middle, a + j * tau / lobes, r * 2.45, -r * 0.74, r * 0.78, b.base,
            {.rows = 14, .cols = 6, .arch = r * 0.536, .fold = 0.31, .twist = b.random() * 0.37, .ripple = 0.065,
             .edge = [](double t, double) { return 1.51 - t; },
             .paint = [&](double, double x, const Colour& c) { return c.lerp(b.accent, 0.56 * pow(x, 4)); }});
  b.bead(middle + upward * (r * 0.925), r, r * 0.898, b.accent,
         {.rows = b.close ? 21 : 14, .cols = b.close ? 28 : 18, .shape = [](double z, double) { return 1 - 0.16 * z; },
          .paint = [](double t, double x, const Colour& c,
                      const V3&) { return c * (0.71 + 0.32 * t + 0.064 * cos(x * 8)); }});
  const V3 top = middle + upward * (r * 1.77);
  b.sweep([&](double t) { return top + upward * (r * t * 0.34); }, [&](double t) { return r * (0.374 - 0.213 * t); },
          b.base, {.rows = 6, .cols = 19, .tile = 3});
  b.bead(top + upward * (r * 0.345), r * 0.142, r * 0.025, Colour("#382b23"));
}

// One large pom-pom with two smaller ones against it.
void addMane(Brush& b, int i, double a) {
  const double r = b.width * (i == 0 ? 1.32 : i == 1 ? 0.86 : 0.74);
  const V3 centre = polar(a, i ? b.width * 1.12 : 0, i == 0 ? 0.78 : i == 1 ? 0.55 : 0.46);
  const Colour white = b.accent.lerp(Colour(), 0.6);
  b.bead(centre, r * 0.99, r * 0.84, white * 0.82,
         {.rows = 12, .cols = 18, .shape = [](double z, double x) { return 1 + 0.03 * sin(x * 5 + z * 7); }});
  // Spines start all over the dome, follow its curve and then hang free.
  for (int j = 0; j < 390; j++) {
    const double y = 1 - 1.62 * (j + 7) / 390, d = j * golden + 0.2 * b.random(), from = std::acos(y);
    const double length = r * (0.5 + 0.34 * b.rng() + 0.16 * max(0.0, y));
    const auto path = [&](double t) {
      const double s = from + length * t / r, bend = min(s, max(from, PI * 0.5)), over = (s - bend) * r;
      const double out = r * (1 + 0.1 * t * sin(min(bend, PI / 2)));
      return centre + polar(d) * (out * sin(bend)) + upward * (0.84 * out * cos(bend) - over);
    };
    b.sweep(path, [&](double t) { return r * 0.058 * (1.05 - 0.97 * t * t) * min(1.0, 0.2 + 4 * t); },
            b.varied(white, 0.12), {.rows = b.close ? 7 : 4, .cols = b.close ? 7 : 4, .tile = 2});
  }
}

void addSpindle(Brush& b, int i, const V3& root, double a, double q, double h, double r) {
  const double reach = 0.29 * q + 0.18 * b.rng();
  b.sweep([&](double t) { return root + polar(a + 0.36 * sin(5 * t + i)) * (t * reach) + upward * (h * t); },
          [&](double t) { return r * (0.59 + 0.71 * sin(t * PI * 0.78)) * (1 - 0.984 * pow(t, 8)); }, b.base,
          {.rows = b.close ? 21 : 12, .cols = b.close ? 9 : 6, .tile = 3,
           .paint = [&](double t, double, const Colour& c, const V3&) { return c.lerp(b.accent, t); }});
}

// A convex cap with a small dimple, and thick, widely spaced gills below.
void addDeceiver(Brush& b, int i, const V3& root, double a, double q, double h, double r) {
  const auto path = [&](double t) {
    return root + polar(a + 0.32 * sin(t * 3)) * (q * 0.26 * t) + upward * (h * 0.82 * t);
  };
  b.sweep(path, [&](double t) { return r * (0.105 + 0.02 * cos(5 * t)); }, b.base,
          {.rows = 9, .cols = b.close ? 14 : 9});
  const V3 tip = path(1);
  const double dimple = 0.12 + 0.12 * b.rng();
  const Colour top = b.base.lerp(b.accent, 0.65);
  for (const bool is_below : {false, true})
    b.patch(b.close ? 14 : 9, b.close ? 72 : 44, is_below ? 2 : 3, [&](double u, double t) -> Brush::Dot {
      const double d = (is_below ? 1 - u : u) * tau, k = sin(PI / 2 * t);
      const double rim = 0.022 * cos(d * 3 + i) + 0.012 * sin(d * 7);
      const double y = is_below ? -0.065 * pow(1 - k, 0.7) + 0.055
                                : 0.36 * sqrt(max(0.0, 1 - 0.96 * k * k)) - dimple * pow(1 - k * k, 5);
      return {tip + polar(d) * (r * (0.008 + 0.93 * k * (1 + rim * k))) + upward * (r * (k * rim * 2 - 0.02 + y)),
              is_below ? b.base * (0.8 + 0.4 * k) : top * (1.12 - 0.2 * pow(k, 6))};
    }, true);
}

void woodlandFungi(Brush& b) {
  const std::string_view f = b.form;
  for (int i = 0; i < b.count; i++) {
    const double a = b.phase + golden * i, q = sqrt(double(i) / b.count);
    const double h = (1 - 0.34 * q) * (0.86 + 0.22 * b.rng()), r = b.width * h;
    if (f == "violet")
      addAntler(b, polar(a, 0.17 * q), polar(a, 0.55 * q, 1).normalized(), h * 0.3, r * 0.72, 4, b.varied(b.base));
    else if (f == "elfcup") addCup(b, polar(a, b.width * sqrt(double(i)) * 1.19), a, r, h * 0.71, false);
    else if (f == "nest") addCup(b, polar(a, b.width * sqrt(double(i)) * 1.19), a, r, h, true);
    else if (f == "earthstar") addEarthstar(b, i, polar(a, q * 1.35), a, r);
    else if (f == "mane" && i < 3) addMane(b, i, a);
    else if (f == "spindle") addSpindle(b, i, polar(a, q * 0.31), a, q, h, r);
    else if (f == "deceiver") addDeceiver(b, i, polar(a, q * 0.71), a, q, h, r);
  }
}

}  // namespace

Form woodlandFungusForm(const Row& nature) {
  if (!nature.is("collection", "woodlandFungi")) return nullptr;
  return nature.is("form", "sulphur") ? brackets : woodlandFungi;
}

}  // namespace treegen
