// Sundews and pitcher plants. Ported from nature/dew.js.
#include "nature/forms.hpp"
#include "nature/parts.hpp"

namespace treegen {

using std::abs, std::cos, std::max, std::min, std::pow, std::sin, std::sqrt;

namespace {

// --- Sundews ----------------------------------------------------------------

struct SpoonStyle {
  int hairs;
  double narrow, widest;
};

// A spoon-shaped trap. Glandular hairs cover the whole upper face, short in the middle and long at the margin, and each
// ends in a clear drop.
void addSpoon(Brush& b, const V3& from, double dir, double petiole, double length, double wide, double tilt,
              const SpoonStyle& style) {
  const Colour red = b.accent.lerp(Colour("#8c1e2c"), 0.25), dewy = b.accent.lerp(Colour("#ffd9cf"), 0.35);
  const V3 lift = polar(dir, sin(tilt), cos(tilt));
  const auto path = [&](double t) {
    return from + lift * (petiole * t) + upward * (-petiole * 0.18 * sin(PI * t));
  };
  b.sweep(path, [=](double t) { return wide * (0.17 - 0.04 * t); }, b.base.lerp(red, 0.72),
          {.rows = 4, .cols = 4, .tile = 1});
  // Fine white hairs on the stalk soften its outline.
  for (int k = 0; k < 7; k++) {
    const V3 at = path(0.2 + 0.11 * k), out = polar(k * golden, 1, 0.3);
    addHair(b, [&](double t) { return at + out * (wide * 0.42 * t); }, wide * 0.035, red.lerp(Colour("#ffffff"), 0.35),
            {.rows = 1});
  }
  const Sheet sheet = addSheet(b, path(1), dir, length, wide, b.base,
                               {.from = tilt, .to = tilt + 0.35, .widest = style.widest, .narrow = style.narrow,
                                .tip = 0.5, .cup = 0.3, .cols = 6, .rows = 7, .rib = 0,
                                .paint = [&](double t, double x, const Colour& c) {
                                  return c.lerp(red, 0.24 + 0.56 * max(pow(abs(x), 3), pow(t, 5)));
                                }});
  const V3 middle = sheet(0, 0.5), normal = polar(dir, -cos(tilt), sin(tilt));
  const int n = style.hairs;
  for (int k = 0; k < n; k++) {
    // The marginal tentacles follow the rim. The rest fill the face evenly.
    const bool is_edge = k < n * 0.45;
    double x, t;
    if (is_edge) {
      const double a = -2.5 + 5 * (k + 0.5) / (n * 0.45);
      x = sin(a) * 0.97;
      t = 0.5 + 0.49 * cos(a);
    } else {
      const double j = k - n * 0.45, r = 0.78 * sqrt((j + 0.5) / (n * 0.55));
      x = r * cos(j * golden);
      t = 0.52 + 0.46 * r * sin(j * golden);
    }
    const V3 root = sheet(x, t), out = (root - middle) * ((is_edge ? 1.5 : 0.7) / max(1e-6, length * 0.5));
    const V3 way = (normal * (is_edge ? 0.45 : 1) + out).normalized();
    const double reach = wide * (is_edge ? 0.85 : 0.42) * (0.85 + 0.3 * b.rng());
    const auto top = [&](double s) {
      return root + way * (reach * s) + upward * (reach * (is_edge ? 0.16 : 0) * s * s);
    };
    addHair(b, top, wide * 0.062, red, {.rows = 1, .tilt = b.random(), .taper = 0.35});
    b.bead(top(1), wide * 0.062, wide * 0.07, dewy,
           {.rows = 3, .cols = 5, .paint = [](double s, double, const Colour& c, const V3&) {
              return c * (0.85 + 0.3 * s);
            }});
  }
}

void sundew(Brush& b) {
  for (int i = 0; i < b.count; i++) {
    const double q = (i + 0.5) / b.count, a = b.phase + i * golden, facing = a + 0.15 * b.random();
    // Old leaves lie on the moss and young ones rise in the middle.
    addSpoon(b, polar(a, 0.04, 0.05), facing, 0.62 - 0.24 * q + 0.08 * b.rng(), 0.27, 0.125,
             1.54 - 0.72 * pow(q, 1.7), {.hairs = 40, .narrow = 0.42, .widest = 0.5});
  }
}

void islandSundew(Brush& b) {
  const auto stem = [&](double t) { return polar(b.phase + 3 * t, 0.018 * sin(4 * t), 0.86 * t); };
  b.sweep(stem, [](double t) { return 0.014 - 0.005 * t; },
          b.base.lerp(b.accent.lerp(Colour("#8c1e2c"), 0.4), 0.78), {.rows = 10, .cols = 6});
  for (int i = 0; i < b.count; i++) {
    const double q = double(i) / (b.count - 1), petiole = 0.185 * (1 - 0.3 * pow(q, 3)) + 0.035 * b.rng();
    addSpoon(b, stem(0.12 + 0.88 * pow(q, 0.85)), b.phase + i * golden, petiole, 0.15, 0.041,
             1.75 - 1.2 * pow(q, 2.2) + 0.12 * b.random(), {.hairs = 30, .narrow = 0.2, .widest = 0.62});
  }
}

// --- Pitcher plants ---------------------------------------------------------

// A tendril hangs from the tip of a leaf, turns up and swells into a covered pitcher.
void addPitcher(Brush& b, int i, const V3& tip, double a, double w, double h) {
  const bool is_red = b.form == "redPitcher";
  const Colour lime(is_red ? "#a8a84c" : "#aebb35");
  const Colour flush = is_red ? b.accent.lerp(Colour("#8a1a1a"), 0.88) : Colour("#b8442c");
  const Colour lip = is_red ? Colour("#7d1a1c") : b.accent.lerp(Colour("#8fae32"), 0.5);
  // The tendril drops below the pitcher before it curves up into its base.
  V3 foot = tip + polar(a, 0.07 + 0.05 * b.rng());
  foot.y = max(0.02, tip.y - h - 0.05 - 0.09 * b.rng());
  const V3 leave = tip + polar(a, 0.08, -0.05), arrive = foot + polar(a, -0.075, -0.012);
  b.sweep([&](double t) {
    const double s = 1 - t;
    return tip * (s * s * s) + leave * (3 * s * s * t) + arrive * (3 * s * t * t) + foot * (t * t * t) +
           upward * (foot.y > 0.08 ? -0.045 * square(sin(PI * t)) : 0);
  }, [](double t) { return 0.0042 + 0.005 * pow(t, 5); }, b.base.lerp(lime, 0.5), {.rows = 12, .cols = 5});

  const auto mid = [&](double t) {
    return foot + polar(a, (is_red ? 0.012 : 0.03) * sin(1.6 * t) + (is_red ? 0 : 0.012 * t), h * t);
  };
  const auto radius = [&](double t) {
    if (!is_red) return w * (0.13 + 0.34 * pow(min(1.0, t * 2.4), 1.2) + 0.36 * pow(t, 2.4));
    const double belly = 0.72 * pow(sin(PI * min(1.0, min(t, 0.62) * 1.28 + 0.03)), 0.9);
    return w * (0.14 + belly + 0.32 * pow(max(0.0, (t - 0.62) / 0.38), 1.3));
  };
  // The mouth slopes up towards the back, where the lid is hinged.
  const auto tilt = [&](const V3& at, const V3& centre, double t) {
    return at + upward * (-0.34 * (at - centre).dot(polar(a)) * pow(t, 5));
  };
  b.sweep(mid, radius, lime,
          {.rows = 16, .cols = 16, .tile = 2,
           .sculpt = [&](const V3& at, const V3& centre, double t, double) { return tilt(at, centre, t); },
           .paint = [&](double t, double x, const Colour& c, const V3&) {
             const double blotch = max(0.0, sin(5 * x + 9 * t + i) * sin(17 * t - 3 * x + 2 * i));
             return c.lerp(flush, is_red ? 0.84 + 0.14 * t * (1 - 0.4 * blotch) : 0.6 * pow(blotch, 3) * t + 0.12 * t) *
                    (0.9 + 0.12 * t);
           }});
  // Seen from above, the throat is pale and darkens downwards.
  b.sweep([&](double t) { return mid(0.78 + 0.22 * t); }, [&](double t) { return 0.93 * radius(0.78 + 0.22 * t); },
          lime, {.rows = 4, .cols = 14, .tile = 2, .sculpt = [&](const V3& at, const V3& centre, double t, double) {
                   return tilt(at, centre, 0.78 + 0.22 * t);
                 }, .paint = [](double t, double, const Colour& c, const V3&) { return c * (0.2 + 0.65 * t); }});
  // Two fringed wings run down the front.
  for (const double s : {-0.45, 0.45})
    b.patch(12, 1, 2, [&](double u, double t, int j, int) -> Brush::Dot {
      const double y = 0.1 + 0.84 * t, fringe = 0.17 + (j % 2 ? 0.12 : 0);
      const V3 at = mid(y) + polar(a + s) * (radius(y) * (0.97 + u * fringe * sqrt(max(0.0, sin(PI * t)))));
      return {tilt(at, mid(y), y), lime.lerp(flush, 0.35 + 0.4 * u)};
    });
  const V3 mouth = mid(1);
  const double r = radius(1);
  b.patch(6, b.close ? 40 : 28, 2, [&](double u, double t, int, int k) -> Brush::Dot {
    const V3 at = mouth + polar(tau * u) * (r * (1.02 + 0.17 * cos(t * tau - 0.5))) +
                  upward * (r * 0.13 * sin(t * tau - 0.5));
    return {tilt(at, mouth, 1), lip * (k % 2 ? 1.22 : 0.74)};
  }, true);
  // A broad domed lid shelters the mouth without touching it.
  const V3 hinge = mouth + polar(a, -r, r * 0.3), back = mouth + polar(a, -r * 1.02, r * 0.46);
  addHair(b, [&](double t) { return hinge.lerp(back, t); }, r * 0.3, lime, {.rows = 1, .taper = 0.1});
  addSheet(b, back, a, r * 2.15, r * 1.02, lime.lerp(flush, is_red ? 0.86 : 0.22),
           {.from = 1 + 0.12 * b.random(), .to = 1.75, .widest = 0.5, .narrow = 0.5, .tip = 0.5, .cup = -0.18,
            .back = 0.08, .tile = 2, .cols = 6, .rows = 9});
}

// Nepenthes: strap leaves run out into tendrils with pitchers. The lowest rest on the ground.
void pitchers(Brush& b) {
  const bool is_red = b.form == "redPitcher";
  const double crown = is_red ? 0.52 : 0.72;
  const auto stem = [&](double t) { return polar(b.phase + 2 * t, 0.03 * t, crown * t); };
  b.sweep(stem, [](double t) { return 0.019 - 0.007 * t; }, b.base.lerp(Colour("#7a5a35"), 0.3),
          {.rows = 7, .cols = 7});
  const int leaves = b.count + 5;
  for (int i = 0; i < leaves; i++) {
    const double q = (i + 0.5) / leaves, a = b.phase + i * golden;
    const double length = (0.4 - 0.1 * q) * (0.92 + 0.16 * b.rng());
    const Sheet leaf = addSheet(b, stem(0.4 + 0.6 * q), a, length, 0.053, b.varied(b.base, 0.4),
                                {.from = 1.05 - 0.75 * q * q, .to = 1.85 - 0.75 * q * q, .widest = 0.56, .narrow = 0.28,
                                 .tip = 0.85, .cup = 0.1, .fold = 0.18, .cols = 4, .rows = 11, .rib = 0.3});
    if (i < b.count) addPitcher(b, i, leaf(0, 1), a, b.width * (is_red ? 0.82 : 0.95), is_red ? 0.235 : 0.285);
  }
}

}  // namespace

Form dewForm(const Row& nature) {
  const std::string_view form = nature.text("form");
  if (form == "sundew") return sundew;
  if (form == "islandSundew") return islandSundew;
  if (form == "yellowPitcher" || form == "redPitcher") return pitchers;
  return nullptr;
}

}  // namespace treegen
