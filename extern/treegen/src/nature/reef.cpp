// Corals and sponges. Ported from nature/reef.js.
#include "nature/forms.hpp"
#include "nature/reliefs.hpp"
#include "nature/sheets.hpp"
#include "nature/turned.hpp"

namespace treegen {

using std::cos, std::max, std::min, std::pow, std::sin, std::sqrt;

namespace {

// The tubes rise from one encrusting base and end in smooth, rounded lips.
void tubeSponge(Brush& b) {
  const double w = b.width;
  for (int i = 0; i < 5; i++)
    b.bead(polar(b.phase + i * 1.26, w * (i ? 1.5 : 0), w * 0.12), w * 1.7, w * 0.42, b.base * 0.72,
           {.rows = 7, .cols = 14, .shape = [&](double, double a) { return 1 + 0.1 * sin(3 * a + i); }});
  for (int i = 0; i < b.count; i++) {
    const double a = b.phase + i * golden, q = sqrt(double(i) / b.count), r = w * (0.74 + 0.36 * b.rng());
    const double h = (1 - 0.42 * q) * (0.66 + 0.34 * b.rng());
    const Colour tint = b.varied(b.base, 0.4);
    const V3 bow = polar(b.rng() * tau, 0.05 * h);
    const double seed = b.rng() * tau;
    const auto wall = [&](double k, double d) -> Turning {
      const double swell =
          1 + 0.09 * sin(5 * k + seed) + 0.045 * sin(3 * d + 4 * k + seed) + 0.03 * sin(2 * d - 7 * k);
      return {r * min(1.0, k * 14) * (0.78 + 0.2 * k) * swell * (1 - 0.12 * max(0.0, k - 0.93) * 14), h * k};
    };
    addVessel(b, polar(a, w * 2.35 * q, -0.02), wall, r * 0.27,
              {.rows = b.close ? 44 : 28, .cols = b.close ? 34 : 20,
               .warp = [&](V3& at, double k, double, double) {
                 at += polar(a) * (q * h * 0.42 * k * k) + bow * sin(PI * k);
               },
               .paint = [&](double k, double d, bool is_inner) {
                 return tint.lerp(b.accent, clamp(0.75 * pow(k, 5) + 0.1 + 0.07 * sin(4 * d + 9 * k))) *
                        (is_inner ? 0.12 + 0.86 * pow(k, 9) : 0.66 + 0.38 * k);
               }});
  }
}

// Thick, broken buttresses run up a rough wall into a deep bowl.
void barrelSponge(Brush& b) {
  const auto rib = [&](double k, double d) {
    const double x = d * 13 + 1.1 * sin(2 * d + b.phase) + 0.5 * sin(5 * k + 3 * d);
    const double broken = 0.74 + 0.26 * sin(7 * k + 2.4 * sin(3 * d + b.phase) + x * 0.31);
    return pow(0.5 + 0.5 * cos(x), 1.3) * broken + 0.17 * sin(29 * d + 3 * sin(9 * k)) + 0.07 * sin(37 * k + 13 * d);
  };
  const auto wall = [&](double k, double d) -> Turning {
    const double ridge = rib(k, d);
    return {b.width * 0.86 * min(1.0, k * 12) * (0.74 + 0.36 * sin(PI * min(1.0, 0.12 + 0.78 * k))) *
                (1 + 0.17 * ridge * min(1.0, 8 * (1 - k) + 0.35)),
            0.98 * k + 0.035 * ridge * pow(k, 6)};
  };
  addVessel(b, {}, wall, b.width * 0.2,
            {.rows = b.close ? 88 : 60, .cols = b.close ? 144 : 104, .paint = [&](double k, double d, bool is_inner) {
               const double ridge = rib(k, d);
               return b.base.lerp(b.accent, clamp(0.1 + 0.42 * ridge + 0.3 * pow(k, 8))) *
                      (is_inner ? 0.1 + 0.85 * pow(k, 12) : 0.62 + 0.26 * k + 0.3 * ridge);
             }});
}

void brain(Brush& b) {
  const CoralChannels channels(b.p.seed, b.count);
  b.patch(b.close ? 168 : 96, b.close ? 352 : 220, 3, [&](double u, double t) -> Brush::Dot {
    const double a = u * tau + b.phase, latitude = t * PI * 0.582, k = channels(u, t);
    const double r =
        b.width * (1 + 0.061 * k + 0.072 * cos(5 * a) * sin(latitude) + 0.043 * cos(9 * a + 10 * t) * sin(latitude));
    return {polar(a, r * (sin(latitude) + 0.001), (0.28 + cos(latitude)) * r * 0.87),
            b.base.lerp(b.accent, k) * (0.73 + 0.29 * cos(latitude) + 0.12 * k)};
  }, true);
}

// A branch of a staghorn coral, which forks as often as `level` says.
void addBranch(Brush& b, const V3& from, const V3& dir, double length, double r, int level) {
  const V3 bend = polar(b.rng() * tau, length * 0.111);
  const auto path = [&](double t) { return from + dir * (t * length) + bend * sin(PI * t); };
  b.sweep(path, [&](double t) { return r * (1 - (level ? 0.38 : 0.79 * pow(t, 6)) * t); }, b.base,
          {.rows = b.close ? 9 : 6, .cols = b.close ? 9 : 6, .tile = 3,
           .paint = [&](double t, double a, const Colour& c, const V3&) {
             return c.lerp(b.accent, level ? 0.081 * t : t * t) * (0.73 + 0.41 * t + 0.093 * cos(a * 5 + t));
           }});
  if (!level) return;
  const int many = level == 2 ? 5 : 3;
  for (int j = 0; j < many; j++) {
    const double turned = j * golden + dir.x * 17 + b.random() * 0.65;
    const V3 side = polar(turned, j ? 0.934 : 0.39, 0.48 + b.rng() * 0.56);
    const double reach = length * (0.36 + 0.39 * b.rng()), thick = r * (0.54 + 0.18 * b.rng());
    addBranch(b, path(j ? 0.26 + 0.66 * j / many : 1), (side + dir * 0.46).normalized(), reach, thick, level - 1);
  }
}

void staghorn(Brush& b) {
  for (int i = 0; i < b.count; i++) {
    const double a = b.phase + golden * i, k = sqrt(double(i) / b.count);
    const V3 dir = polar(a, k, 0.94 + 0.27 * b.random()).normalized();
    addBranch(b, polar(a, k * 0.29), dir, 0.41 + 0.25 * b.rng(), b.width, 2);
  }
}

// Acropora plates: a short stalk opens into a thin, broad table of fused branches that is covered with short upright
// branchlets.
void tableCoral(Brush& b) {
  struct Plate {
    double offset, turned, height, radius;
  };
  for (const auto& [offset, turned, height, radius] :
       {Plate{0, 0, 0.94, 0.8}, Plate{0.52, 2.4, 0.62, 0.42}, Plate{0.44, 4.7, 0.43, 0.36}}) {
    const double a = b.phase + turned, seed = b.rng() * tau;
    const V3 foot = polar(a, offset * 0.14);
    const auto drift = [&](double k) { return polar(a) * (offset * 0.72 * k * k); };
    const auto plate = [&](double k, double d) -> Turning {
      const double rim = 1 + 0.09 * sin(3 * d + seed) + 0.06 * sin(7 * d - seed) + 0.045 * sin(17 * d);
      return {radius * (0.2 * (1 - k) + pow(k, 2.5) * rim),
              height * 0.92 * pow(min(1.0, max(0.0, k - 0.08) * 2), 0.62) + 0.03 * k * k * k};
    };
    addVessel(b, foot, plate, radius * 0.05,
              {.rows = b.close ? 30 : 20, .cols = b.close ? 72 : 44,
               .warp = [&](V3& at, double k, double, double) { at += drift(k); },
               .paint = [&](double k, double, bool is_inner) {
                 return b.base.lerp(b.accent, is_inner ? 0.3 : 0.25 * pow(k, 6)) * (is_inner ? 0.66 : 0.5 + 0.3 * k);
               }});
    const int n = int(rounded((b.close ? 1500 : 1150) * radius * radius));
    for (int i = 0; i < n; i++) {
      const double q = sqrt((i + 0.5) / n), d = i * golden, k = pow(0.01 + 0.99 * q, 0.4);
      const auto [r, level] = plate(k, d);
      const V3 at = foot + polar(d) * (r * 0.98) + drift(k) + upward * level;
      const double lean = 0.18 + 0.75 * pow(q, 5);
      const V3 dir = polar(d + 0.7 * b.random(), sin(lean), cos(lean));
      const double length = (0.07 + 0.045 * b.rng()) * (1 - 0.15 * q), size = b.width * (0.3 + 0.1 * b.rng());
      const Colour tint = b.varied(b.base, 0.3);
      b.sweep([&](double t) { return at + dir * (length * (1 - pow(1 - t, 1.6))); },
              [&](double t) { return size * (1 - 0.3 * t) * sqrt(max(0.0, 1 - pow(t, 5))); }, tint,
              {.rows = 4, .cols = 5, .tile = 3, .paint = [&](double t, double, const Colour& c, const V3&) {
                 return c.lerp(b.accent, 0.15 + 0.85 * t * t) * (0.7 + 0.36 * t);
               }});
    }
  }
}

// A flat net: rows of knots, each of which hangs on one of the row before.
void seaFan(Brush& b) {
  const double turned = -0.15 + 0.34 * sin(b.phase);
  const V3 plane = polar(turned), side = polar(turned + PI / 2), root{0, 0.122, 0};
  b.stem({}, root, 0.049, 0.033, b.base);
  std::vector<V3> last{root};
  for (int j = 1; j <= 21; j++) {
    std::vector<V3> row;
    const int n = j * 3 + 1;
    for (int i = 0; i < n; i++) {
      const double u = (i + 0.21 * b.random()) / (n - 1), a = (u - 0.5) * 2.368;
      const double h = (j + 0.38 * b.random()) / 21 * (0.975 + 0.063 * sin(17 * u + b.phase) + 0.057 * cos(23 * u));
      const V3 at =
          root + plane * (sin(a) * h * 0.773) + upward * (h * cos(a)) + side * (h * 0.081 * sin(11 * u + 3 * h));
      const Colour tint = b.base.lerp(b.accent, 0.72 * h * h + 0.19 * b.rng());
      const double r = b.width * (0.17 + 0.37 * pow(1 - h, 4)), thick = i % 7 ? r : 1.26 * r;
      b.stem(last[size_t(rounded(clamp(u) * double(last.size() - 1)))], at, thick, thick * 0.87, tint,
             {.cols = b.close ? 7 : 4});
      if (i > 0 && b.rng() > 0.31) b.stem(row.back(), at, r * 0.63, r * 0.54, tint, {.cols = 4});
      if (j == 21) b.stem(at, at + upward * (0.027 + 0.056 * b.rng()), r, r * 0.11, b.accent, {.cols = 5});
      row.push_back(at);
    }
    last = std::move(row);
  }
}

// Balls of grapes.
void bubbleCoral(Brush& b) {
  for (int i = 0; i < b.count; i++) {
    const double a = b.phase + golden * i, k = sqrt(double(i) / b.count), r = b.width * (0.91 + 0.25 * b.rng());
    const V3 centre = polar(a, k * 0.467, 0.321 * (1 - k * k) + 0.148);
    b.bead(centre, r * 1.1, 0.18, b.base.lerp(b.accent, 0.35));
    for (int j = 0; j < 42; j++) {
      const double y = 1 - j / 42.0;
      const V3 d = polar(j * golden, sqrt(1 - y * y), y);
      const double h = r * (0.5 + 0.08 * b.random());
      b.bead(centre + d * (r * 1.14), r * 0.42, h, b.base.lerp(b.accent, 0.54 + 0.42 * b.rng()),
             {.axis = d, .rows = b.close ? 9 : 6, .cols = b.close ? 13 : 8});
    }
  }
}

// Overlapping whorls of thin plates, upright inside and shelving outward.
void lettuceCoral(Brush& b) {
  for (int i = 0; i < b.count; i++) {
    const double a = b.phase + golden * i, k = sqrt(double(i) / b.count), r = b.width * (0.91 + 0.25 * b.rng());
    addRuffle(b, polar(a, k * 0.2, 0.02), a + 0.25 * b.random(), r * (0.98 + 0.34 * k),
              {.spread = 1.05, .rise = 1.42 - 0.95 * k, .curl = 0.34 * k, .fold = 0.085, .waves = 2.4,
               .seed = i * 1.9 + b.phase, .tile = 3, .rows = b.close ? 20 : 12, .cols = b.close ? 48 : 32,
               .paint = [&](double t, double, double wave) {
                 return b.base.lerp(b.accent, clamp(0.08 + 0.1 * t + 0.9 * pow(t, 14))) *
                        (0.5 + 0.5 * t + 0.07 * wave);
               }});
  }
}

}  // namespace

Form reefForm(const Row& nature) {
  if (!nature.is("collection", "reef")) return nullptr;
  const std::string_view f = nature.text("form");
  if (f == "brain") return brain;
  if (f == "fan") return seaFan;
  if (f == "tube") return tubeSponge;
  if (f == "barrelSponge") return barrelSponge;
  if (f == "staghorn") return staghorn;
  if (f == "table") return tableCoral;
  return f == "bubble" ? bubbleCoral : lettuceCoral;
}

}  // namespace treegen
