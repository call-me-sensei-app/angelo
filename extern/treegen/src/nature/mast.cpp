#include "nature/mast.hpp"

#include "nature/turned.hpp"

namespace treegen {

using std::abs, std::cos, std::min, std::pow, std::sin, std::sqrt;

namespace {

V3 sideOf(const V3& axis) { return (abs(axis.y) > 0.9 ? V3{1, 0, 0} : upward).cross(axis).normalized(); }

struct Station {
  double out, rise, wide, thick;  // how far along, how high, and half of the width and thickness there
};

// A thick scale or valve: a closed, flattened section that follows a curved path.
void addWedge(Brush& b, const V3& at, const V3& d, const V3& axis, const std::vector<Station>& stations, int cols,
              double cupped, const std::function<Colour(double, double)>& paint) {
  const V3 lateral = d.cross(axis).normalized();
  b.patch(int(stations.size()) - 1, cols, 3, [&](double u, double t, int j, int) -> Brush::Dot {
    const auto& [out, rise, wide, thick] = stations[size_t(j)];
    const double a = u * tau, x = cos(a);
    return {at + d * out + axis * (rise + thick * sin(a) + cupped * wide * x * x) + lateral * (wide * x), paint(t, a)};
  }, true);
}

}  // namespace

void addCone(Brush& b, const V3& foot, const V3& axis, double length, double girth) {
  const V3 side = sideOf(axis), other = axis.cross(side);
  b.bead(foot + axis * (length * 0.45), girth * 0.36, length * 0.43, b.base * 0.5,
         {.axis = axis, .rows = 8, .cols = 9});
  constexpr int n = 78;
  for (int k = 0; k < n; k++) {
    const double t = (k + 0.5) / n, a = k * golden + b.phase;
    // Shaped like an egg: open scales below the middle, closing toward the tip.
    const double reach = girth * (0.4 + 0.6 * sin(PI * min(1.0, 0.2 + 0.86 * pow(t, 0.8)))) * (1 - 0.45 * pow(t, 5));
    const double w = girth * (0.33 - 0.13 * t) * (1 + 0.1 * b.random()), thick = girth * (0.085 - 0.02 * t);
    const double rise = reach * (0.05 + 0.75 * pow(t, 1.5));
    const Colour tint = b.varied(b.base.lerp(b.accent, 0.25));
    addWedge(b, foot + axis * (length * (0.03 + 0.83 * t)), side * cos(a) + other * sin(a), axis,
             {{0.1 * reach, 0, w * 0.3, thick * 0.3},
              {0.6 * reach, rise * 0.4, w * 0.74, thick * 0.5},
              {0.93 * reach, rise * 0.92, w, thick * 0.95},
              {1.02 * reach, rise * 1.06, w * 0.6, thick * 0.75},
              {1.07 * reach, rise * 1.08, w * 0.02, thick * 0.05}},
             b.close ? 14 : 8, 0.12, [&](double s, double) {
               return s > 0.9 ? b.accent * 1.12 : tint.lerp(b.accent, pow(s, 3) * 0.8) * (0.45 + 0.6 * s);
             });
  }
}

void addAcorn(Brush& b, const V3& at, const V3& axis, double length) {
  const double r = length * 0.36;
  const V3 centre{at.x, sqrt(square(length * 0.5 * axis.y) + square(r * 1.12) * (1 - square(axis.y))), at.z};
  const Colour nut = b.varied(b.base.lerp(Colour("#c08a48"), 0.35 * b.rng())), pale("#e2c08a");
  b.bead(centre, r, length * 0.55, nut,
         {.axis = axis, .rows = b.close ? 24 : 16, .cols = b.close ? 32 : 20,
          .shape = [](double z, double) { return z > 0.93 ? 0.62 : 1 + 0.12 * z * (1 - z); },
          .paint = [&](double t, double, const Colour& c, const V3&) {
            return (c * (0.86 + 0.3 * t)).lerp(pale, clamp((0.42 - t) * 4) * 0.5);
          }});
  // The cup is a real wall with its scales in the picture and a stalk behind it.
  const V3 side = sideOf(axis), other = axis.cross(side), seat = centre + axis * (-length * 0.63);
  addVessel(b, {}, [&](double k, double) -> Turning {
    return {r * 1.17 * pow(sin(k * 1.62), 0.8), length * 0.42 * (1 - cos(k * 1.5))};
  }, r * 0.12, {.rows = b.close ? 24 : 16, .cols = b.close ? 36 : 22, .tile = 2, .inner_tile = 3,
                .paint = [&](double k, double, bool is_inner) { return b.accent * (is_inner ? 0.7 : 1.1 + 0.4 * k); },
                .place = [&](const V3& p) { return seat + axis * p.y + side * p.x + other * p.z; }});
  b.sweep([&](double t) { return seat + axis * (0.02 - length * 0.3 * t) + side * (length * 0.06 * t * t); },
          [&](double t) { return r * (0.13 - 0.04 * t); }, b.accent, {.rows = 3, .cols = 6, .tile = 3});
}

void addHusk(Brush& b, const V3& at, const V3& axis, double size, double spin) {
  const V3 side = axis.cross({0.31, 0.2, 0.93}).normalized(), other = axis.cross(side);
  const auto radial = [&](double a) { return side * cos(a) + other * sin(a); };
  b.stem(at + axis * (-0.24 * size), at + axis * (0.06 * size), 0.05 * size, 0.08 * size, b.base,
         {.cols = 7, .tile = 3});
  for (int k = 0; k < 4; k++) {
    const V3 d = radial(spin + k * PI / 2);
    const double open = 0.62 + 0.3 * b.rng();
    const Colour tint = b.varied(b.base.lerp(b.accent, 0.22)), pale("#dcb98a");
    const auto station = [&](double t) -> Station {
      return {size * open * (0.1 + 0.62 * sin(t * 1.7) * pow(t, 0.35)), size * (0.02 + 0.8 * pow(t, 1.3)),
              size * 0.31 * (0.16 + 0.84 * pow(sin(PI * min(1.0, 0.09 + 0.8 * t)), 0.8)) * (1 - pow(t, 7)),
              size * 0.055 * (1 - 0.7 * t)};
    };
    std::vector<Station> stations;
    for (const double t : {0.0, 0.16, 0.36, 0.56, 0.76, 0.92, 1.0}) stations.push_back(station(t));
    // The edges turn in around the nuts.
    addWedge(b, at, d, axis, stations, b.close ? 18 : 12, 0.46, [&](double t, double a) {
      return (sin(a) > 0.1 ? tint.lerp(pale, 0.55) : tint) * (0.68 + 0.36 * t);
    });
    const V3 lateral = d.cross(axis), direction = (d + axis * -0.35).normalized();
    for (int j = 0; j < (b.close ? 60 : 36); j++) {
      const double t = 0.06 + 0.9 * b.rng(), x = b.random() * 0.9;
      const Station on = station(t);
      const V3 place = at + d * (on.out + size * 0.03) + axis * (on.rise + 0.46 * on.wide * x * x - size * 0.04) +
                       lateral * (on.wide * x);
      b.blade(place, direction, size * (0.1 + 0.05 * b.rng()), 0, size * 0.011, tint,
              {.rows = 2, .cols = 1, .tile = 3, .arch = size * 0.02, .axis = axis});
    }
  }
  // Two glossy, three-sided nuts between the open valves.
  const V3 beside = radial(spin + 0.7);
  for (const int s : {-1, 1})
    b.bead(at + axis * (0.42 * size) + beside * (s * 0.13 * size), 0.135 * size, 0.36 * size, Colour("#8a4a22"),
           {.axis = (axis + beside * (s * 0.2)).normalized(), .rows = 9, .cols = 12, .angle = double(s),
            .shape = [](double z, double a) { return (1 - 0.3 * z) * (1 + 0.24 * cos(3 * a)); }});
}

}  // namespace treegen
