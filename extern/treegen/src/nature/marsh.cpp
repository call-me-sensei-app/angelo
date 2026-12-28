// Plants of salt marshes and wet ground: glasswort, sedge, papyrus, rush and horsetail. Ported from nature/marsh.js.
#include "nature/forms.hpp"
#include "nature/parts.hpp"

namespace treegen {

using std::cos, std::max, std::pow, std::sin, std::sqrt;

namespace {

// Fleshy joints that fork in pairs.
void addJoints(Brush& b, const V3& root, const V3& dir, int n, double size) {
  V3 from = root;
  for (int j = 0; j < n; j++) {
    const V3 to = from + dir * (3.28 * size);
    b.sweep([&](double t) { return from.lerp(to, t); },
            [&](double t) { return size * (0.7 + 0.37 * t + 0.156 * sin(t * PI) - 0.414 * pow(t, 7)); },
            b.base.lerp(b.accent, square(double(j) / n) * 0.98), {.rows = 5, .cols = b.close ? 9 : 6, .tile = 3});
    if (n >= 7 && j > 1 && j < n - 2 && j % 2 == 0)
      for (int k = 0; k < 2; k++) {
        const V3 side = polar(j * golden + PI * k, 0.535, 0.86);
        addJoints(b, from, (side + dir * 0.76).normalized(), n - j - 1, size * 0.714);
      }
    from = to;
  }
}

void glasswort(Brush& b) {
  for (int i = 0; i < b.count; i++) {
    const double a = i * golden + b.phase, k = sqrt(double(i) / b.count);
    b.rng();  // keeps the random order of older versions
    const int joints = 9 + int(5 * b.rng());
    addJoints(b, polar(a, k * 0.193), polar(a, k * 0.91, 1).normalized(), joints, b.width);
  }
}

// The mop of threads on top of a papyrus, some of which fork at their ends.
void addPapyrusHead(Brush& b, const V3& at, double a) {
  for (int j = 0; j < 86; j++) {
    const double d = a + j * golden, k = j / 86.0;
    const double length = b.width * (1 - 0.65 * k) * (0.77 + 0.25 * b.rng());
    LeafStyle thread{.rows = b.close ? 12 : 8, .cols = 2};
    thread.arch = length * (0.23 + 0.21 * b.rng());
    thread.curve = 0.05 * b.random();
    const V3 end = b.blade(at, d, length, b.width * (1.19 * k - 0.54), 0.0022, j % 3 ? b.base : b.accent, thread);
    if (j % 4 == 0)
      for (int l = -1; l <= 1; l++) b.blade(end, d + 0.62 * l, 0.034, 0.026, 0.0043, b.accent, {.rows = 3, .cols = 2});
  }
  for (int j = 0; j < 4; j++) b.blade(at, a + j * 1.57, b.width, -0.25, 0.014, b.base, {.arch = 0.071, .flare = -0.56});
}

// Long leaves from the foot, and catkins that hang from the bent stalk.
void dressSedge(Brush& b, const Brush::Path& path, const V3& foot, double a) {
  for (int j = 0; j < 10; j++) {
    const double k = j / 10.0;
    b.blade(foot, a + j * golden, 0.64 - 0.31 * k, 0.26 * k + 0.1, b.width, b.base,
            {.rows = b.close ? 18 : 11, .arch = 0.21 + 0.22 * k, .fold = 0.73, .twist = b.random() * 0.48});
  }
  for (int j = 0; j < 5; j++) {
    const V3 at = path(0.672 + j * 0.081), dir = polar(a + j * golden);
    b.sweep(
        [&](double t) { return at + dir * (0.085 * sin(t * 1.94)) + upward * (-0.27 * t * t); },
        [](double t) { return 0.0018 + 0.0072 * pow(max(0.0, sin(PI * t)), 0.6); }, b.accent,
        {.rows = b.close ? 31 : 19, .cols = 6, .tile = 3, .paint = [](double t, double, const Colour& c, const V3&) {
           return c * (0.78 + 0.26 * cos(17 * PI * t));
         }});
  }
}

// Rings of thin spurs at every joint of a horsetail.
void addSpurs(Brush& b, const Brush::Path& path, double a) {
  const double r = b.width;
  for (int j = 1; j <= 10; j++) {
    const double t = j / 11.0;
    const V3 at = path(t);
    const int spurs = 5 + j % 4;
    b.stem(at, path(t + 0.018), r * 1.34, r * 1.21, b.accent, {.cols = 8});
    for (int k = 0; k < spurs; k++) {
      const double reach = (0.127 + 0.037 * b.random()) * (1 - 0.7 * t), rise = 0.102 + 0.072 * b.rng();
      b.stem(at, at + polar(tau * k / spurs + 0.36 * j + a) * reach + upward * rise, r * 0.35, r * 0.049, b.base,
             {.cols = 4});
    }
  }
}

// The panicle bursts from one side of the stem. Slender rays of uneven length carry small pointed capsules.
void addPanicle(Brush& b, const V3& at, double a) {
  const double out = a + 2.4 * b.random();
  for (int j = 0; j < 7; j++) {
    const double turned = out + 0.95 * b.random();
    const V3 ray = polar(turned, 1, 0.9 - 0.27 * j + 0.3 * b.random()).normalized();
    const double length = 0.026 + 0.034 * b.rng();
    const auto arm = [&](double t) { return at + ray * (length * t); };
    addHair(b, arm, 0.0022, b.base.lerp(b.accent, 0.4), {.rows = 1, .taper = 0.4});
    for (int k = 0; k < 4; k++) {
      const V3 dir = (ray + polar(j + k * golden, 1, 0.3) * (k ? 0.75 : 0)).normalized();
      b.bead(arm(1 - 0.21 * k) + dir * 0.0085, 0.0036, 0.0085, b.varied(b.accent, 0.7),
             {.axis = dir, .rows = 3, .cols = 4, .shape = [](double z, double) { return 1 - 0.35 * z; }});
    }
  }
}

void marshes(Brush& b) {
  const bool is_sedge = b.form == "pendula", is_papyrus = b.form == "papyrus", is_rush = b.form == "rush";
  if (!is_sedge && !is_papyrus && !is_rush && b.form != "horsetail") return glasswort(b);
  for (int i = 0; i < b.count; i++) {
    const double a = b.phase + golden * i, q = sqrt((i + 0.5) / b.count);
    const double h = (0.78 + 0.28 * b.rng()) * (1 - (is_rush ? 0.35 : 0.21) * q);
    const V3 foot = polar(a, q * (is_rush ? 0.114 : is_sedge || is_papyrus ? 0.177 : 0.32));
    const Brush::Path path = [&](double t) {
      return foot + polar(a) * (q * t * t * (is_sedge ? 0.572 : is_papyrus ? 0.374 : 0.234)) +
             upward * (h * t * (1 - (is_sedge ? 0.34 : 0.092) * pow(t, 5)));
    };
    const double r = is_papyrus ? 0.0091 : is_sedge ? 0.005 : b.width;
    b.sweep(path, [&](double t) { return r * (1 - (is_rush ? 0.99 * pow(t, 5) : 0.45 * t)); }, b.varied(b.base),
            {.rows = b.close ? 19 : 12, .cols = b.close ? 8 : 5,
             .paint = [](double t, double x, const Colour& c, const V3&) {
               return c * (0.58 + t * 0.52 + 0.093 * cos(4 * x));
             }});
    if (is_papyrus) addPapyrusHead(b, path(1), a);
    else if (is_sedge) dressSedge(b, path, foot, a);
    else if (!is_rush) {
      addSpurs(b, path, a);
      if (i % 2 == 0) b.bead(path(1), 0.018, 0.047, b.accent);
    } else if (i % 3 == 0) {
      addPanicle(b, path(0.73), a);
    }
  }
}

}  // namespace

Form marshForm(const Row& nature) { return nature.is("collection", "marshes") ? marshes : nullptr; }

}  // namespace treegen
