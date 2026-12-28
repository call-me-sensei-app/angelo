#include "nature/parts.hpp"

#include "plants/surfaces.hpp"

namespace treegen {

using std::abs, std::cos, std::max, std::min, std::pow, std::sin, std::sqrt;

Sheet addSheet(Brush& b, const V3& at, const V3& direction, double length, double width, const Colour& colour,
               const SheetStyle& style) {
  const V3 side = direction.cross(style.axis).normalized();
  const Colour tint = b.varied(colour, 0.2);
  const double turn = style.to.value_or(style.from + 0.4) - style.from, bend = abs(turn) < 0.01 ? 0.01 : turn;
  const double phase = style.wave != 0 ? b.rng() * tau : 0;
  const int rows = style.rows.value_or(b.close ? 10 : 7);
  const auto point = [=, o = style](double x, double t) {
    // The rows lie closer together towards a round tip, so that it stays round.
    const double s = 1 - pow(1 - t, o.tip < 0.8 ? 1.4 : 1.15);
    const double q = max(0.0, (s - o.widest) / (1 - o.widest)), edge = abs(x);
    double w = s < o.widest ? o.narrow + (1 - o.narrow) * sin(PI / 2 * (s / o.widest)) : pow(1 - q * q, o.tip);
    if (o.lobes) w *= o.lobes(s);
    // Every second row bites into the margin, so the teeth need no extra rows.
    if (o.tooth != 0 && std::fmod(rounded(t * rows), 2) != 0) w *= 1 - o.tooth * pow(edge, o.bite);
    w = max(0.012, w) * width;
    const double a = o.from + bend * s, roll = o.twist * s;
    const double run = (cos(o.from) - cos(a)) / bend, rise = (sin(a) - sin(o.from)) / bend;
    const double lift = w * (o.cup * x * x + o.fold * edge + x * sin(roll)) +
                        o.wave * width * edge * edge * sin(o.waves * tau * s + phase + x) +
                        (o.relief ? o.relief(t, x) * width : 0);
    const double along = -o.back * length * pow(edge, o.corner) * pow(1 - s, 3);
    return at + direction * (length * run + along * sin(o.from) - lift * cos(a)) +
           o.axis * (length * rise + along * cos(o.from) + lift * sin(a)) +
           side * (x * w * cos(roll) + o.curve * length * s * s);
  };
  const double rib = style.rib.value_or(style.tile == 1 ? 0.16 : 0);
  const auto [dark, bright] = style.light;
  b.patch(rows, style.cols, style.tile, [&, dark = dark, bright = bright](double u, double t) -> Brush::Dot {
    const double x = 2 * u - 1;
    const Colour shade = tint * (dark + (bright - dark) * sqrt(t) + rib * (pow(1 - abs(x), 6) - 0.2));
    return {point(x, t), style.paint ? style.paint(t, x, shade) : shade};
  });
  return point;
}

void addHair(Brush& b, const Brush::Path& path, double width, const Colour& colour, const HairStyle& style) {
  const V3 along = path(1) - path(0);
  V3 side = along.cross(upward);
  if (side.lengthSq() < 1e-9) side = {1, 0, 0};
  side = side.normalized();
  if (style.tilt != 0) side = side.turned(along.normalized(), style.tilt);
  b.patch(style.rows, 1, style.tile, [&](double u, double t) -> Brush::Dot {
    return {path(t) + side * ((u - 0.5) * width * (1 - style.taper * t * t)), colour * (0.86 + 0.2 * t)};
  });
}

// Slender stamens stand inside the petals. The anther is a wider second half.
void addStamens(Brush& b, const V3& at, const V3& axis, int count, double r, double height, const Colour& colour,
                const StamenStyle& style) {
  const Frame ring(axis);
  const double width = style.width.value_or(0.05 * r), inner = style.inner;
  for (int i = 0; i < count; i++) {
    const double q = sqrt((i + 0.5) / count), a = i * golden;
    const V3 out = ring(a), side = ring(a + PI / 2), root = at + out * (r * inner * q);
    const double reach = r * (inner + (style.spread - inner) * q) * (0.92 + 0.16 * b.rng());
    const V3 top = at + out * reach + axis * (height * (1 - 0.35 * q * q) * (0.9 + 0.2 * b.rng()));
    b.patch(2, 1, 2, [&](double u, double t) -> Brush::Dot {
      const double w = width * (t == 0.5 ? 0.45 : t > 0 ? 1.15 : 0.6);
      return {root.lerp(top, t == 0.5 ? 0.7 : t) + side * ((u - 0.5) * 2 * w),
              t < 0.6 ? colour : style.anther.value_or(colour)};
    });
  }
}

// A flower opens from a small receptacle.
void addFlower(Brush& b, const V3& at, double r, const Colour& colour, const std::vector<Whorl>& whorls,
               const FlowerStyle& style) {
  const V3& axis = style.axis;
  const Frame ring(axis);
  const Colour calyx = style.calyx.value_or(b.base);
  const double turn = style.turn.value_or(b.phase);
  if (style.stalk != 0)
    b.bead(at + axis * (-0.35 * style.stalk * r), r * style.stalk, r * style.stalk, calyx,
           {.axis = axis, .rows = 3, .cols = 6, .tile = 0});
  for (int i = 0; i < style.sepals; i++)
    addSheet(b, at, ring(turn + (i + 0.5) * tau / style.sepals), r * 0.8, r * style.sepal, calyx,
             {.axis = axis, .from = whorls[0].from + 0.12, .to = whorls[0].to + 0.15, .tip = 1, .tile = 0, .cols = 2,
              .rows = 4});
  for (size_t k = 0; k < whorls.size(); k++) {
    const auto& [n, from, to, length, width, tone] = whorls[k];
    for (int i = 0; i < n; i++) {
      const double a = turn + (i + (k % 2 ? 0.5 : 0)) * tau / n + 0.05 * b.random();
      const double size = r * length * (0.96 + 0.08 * b.rng());
      SheetStyle petal{.axis = axis, .from = from, .to = to + 0.07 * b.random(), .widest = 0.58, .narrow = 0.34,
                       .tip = style.tip, .cup = style.cup, .tile = 2, .rows = b.close ? 9 : 6, .light = {0.9, 1.05}};
      if (style.petal) style.petal(petal);
      addSheet(b, at + axis * (0.012 * r * double(k)) + ring(a) * (r * 0.02), ring(a), size, r * width,
               tone.value_or(colour), petal);
    }
  }
}

// A fused funnel with a gently pleated rim, as in bindweeds.
void addFunnel(Brush& b, const V3& at, const V3& axis, double length, double r, const Colour& colour,
               const FunnelStyle& style) {
  const Frame ring(axis);
  const Colour throat = style.throat.value_or(colour), star = style.star.value_or(colour);
  const int folds = style.folds;
  b.patch(b.close ? 11 : 8, folds * 4, 2, [&](double u, double t) -> Brush::Dot {
    const double a = u * tau, ray = pow(max(0.0, cos(folds * a)), 3), flare = 0.09 + 0.2 * t + 0.71 * pow(t, 3.2);
    const V3 place = at + ring(a) * (r * flare * (1 + 0.035 * pow(t, 4) * cos(folds * a))) +
                     axis * (length * (pow(t, 0.86) - 0.1 * pow(t, 6)));
    const Colour tone = throat.lerp(colour, clamp((t - 0.2) * 2.4));
    return {place, tone.lerp(star, 0.75 * ray * t) * (0.93 + 0.09 * t)};
  }, true);
}

void addFloret(Brush& b, const V3& at, const V3& axis, double r, const Colour& colour, const FloretStyle& style) {
  const Frame ring(axis);
  const Colour heart = style.heart.value_or(colour);
  b.patch(2, style.points * 2, 2, [&](double u, double t, int j, int i) -> Brush::Dot {
    const double reach = r * (j == 0 ? 0.03 : j == 1 ? 0.5 : i % 2 ? 1 - style.depth : 1);
    return {at + ring(style.angle + u * tau) * reach + axis * (r * style.cup * t * t),
            j == 0 ? heart : j == 1 ? heart.lerp(colour, 0.72) : colour * 1.05};
  }, true);
}

// One ring around a sunk centre, for umbels and mist.
void addSpeck(Brush& b, const V3& at, const V3& axis, double r, const Colour& colour, const SpeckStyle& style) {
  const Frame ring(axis);
  const Colour heart = style.heart.value_or(colour * 0.8);
  b.patch(1, 5, 2, [&](double u, double t) -> Brush::Dot {
    return {at + ring(-u * tau + style.angle) * (r * (t > 0 ? t : 0.02)) + axis * (r * 0.35 * t),
            t > 0 ? colour : heart};
  }, true);
}

// A lobed palmate blade that fans out from the end of its stalk. Lobes are rounded, teeth ripple the edge and the
// pleats follow the main veins.
void addFan(Brush& b, const V3& at, double angle, double r, const Colour& colour, const FanStyle& style) {
  const double tilt = style.tilt;
  const V3 side = polar(angle + PI / 2), lean = polar(angle, sin(tilt), cos(tilt));
  const V3 normal = polar(angle, -cos(tilt), sin(tilt));
  const Colour tint = b.varied(colour, 0.2);
  // Even samples in each lobe keep its tip, both shoulders and the notch.
  const int cols = style.lobes * style.seg.value_or(b.close ? 8 : 6);
  const double shift = style.lobes % 2 ? 0 : PI / 2;
  b.patch(style.rows, cols, 1, [&](double u, double t) -> Brush::Dot {
    const double x = 2 * u - 1, a = x * style.span, wave = abs(cos(x * style.lobes * PI / 2 + shift));
    const double shape = (1 - style.depth * (1 - pow(wave, style.round))) *
                         (1 - (1 - style.basal) * pow(abs(x), 1.6)) *
                         (1 - style.tooth * (0.5 + 0.5 * cos(x * style.lobes * style.teeth * PI)));
    const double s = r * t * (1 - (1 - shape) * pow(t, 0.7));
    const V3 place = at + lean * (s * cos(a)) + side * (s * sin(a)) +
                     normal * (r * (t * t * (style.pleat * 2 * (wave - 0.5)) - style.droop * t * t + 0.12 * t));
    const double vein = wave > 0.97 ? 0.09 : 0;
    return {place, tint * (style.light[0] + (style.light[1] - style.light[0]) * t + vein * (1 - t))};
  });
}

Mound addMound(Brush& b, double r, double height, const Colour& colour, const MoundStyle& style) {
  const auto surface = [=, p = b.phase, edge = style.edge, bumps = style.bumps](double a, double q) {
    const double rough =
        sin(5.3 * q * cos(a) + p) * cos(4.1 * q * sin(a) + 2 * p) + 0.5 * sin(9.7 * q * cos(a - 1) + 3 * p);
    const double reach = r * (1 + edge * sin(3 * a + p) + 0.6 * edge * cos(5 * a + 2 * p));
    return polar(a, q * reach, height * (pow(max(0.0, 1 - pow(q, 3.2)), 0.8) * (1 + bumps * 3 * rough)));
  };
  b.patch(style.rows, style.cols, 3, [&](double u, double t) -> Brush::Dot {
    return {surface(u * tau, 1 - t), colour * (0.6 + 0.4 * t)};
  }, true);
  return surface;
}

Cover::Cover(double count, double r, double height) : count_(count) {
  const auto rise = [=](double q) { return height * pow(max(0.0, 1 - pow(q, 3.2)), 0.8); };
  for (size_t i = 0; i < steps; i++) {
    const double a = double(i) / steps, b = double(i + 1) / steps;
    area_[i + 1] = area_[i] + (a + b) * sqrt(square(r * (b - a)) + square(rise(a) - rise(b)));
  }
}

double Cover::operator()(double i) const {
  const double goal = (i + 0.4) / count_ * area_[steps];
  size_t k = 1;
  while (k < steps && area_[k] < goal) k++;
  return (double(k) - 1 + (goal - area_[k - 1]) / (area_[k] - area_[k - 1])) / steps;
}

void addCompound(Brush& b, const V3& from, double angle, double size, int pairs, const Colour& colour,
                 const CompoundStyle& style) {
  const double stalk = size * (style.is_palmate ? 0.72 : 0.6 + 0.42 * pairs);
  const V3 lift = polar(angle, cos(style.rise), sin(style.rise));
  const auto path = [&](double t) { return from + lift * (stalk * t) + upward * (-0.16 * stalk * t * t); };
  addHair(b, path, size * 0.06, colour, {.taper = 0.4});
  const auto addLeaflet = [&](const V3& at, double direction, double k) {
    const double start = 1.1 + 0.25 * b.random(), end = 1.1 + style.droop + 0.2 * b.random();
    SheetStyle leaflet{.from = start, .to = end, .widest = 0.45, .narrow = 0.5, .tip = style.tip, .cup = 0.08,
                       .fold = 0.16, .tooth = style.tooth, .cols = b.close ? 4 : style.cols,
                       .rows = b.close ? 12 : style.rows, .rib = 0.26};
    if (style.pale)
      leaflet.paint = [&](double t, double x, const Colour& c) {
        return c.lerp(*style.pale, 0.16 * max(0.0, cos(24 * t - 7 * abs(x))));
      };
    addSheet(b, at, direction, size * k, size * k * style.wide, colour, leaflet);
  };
  // Short stalks of their own hold the leaflets of a hand apart.
  const auto seat = [&](double direction, double reach) {
    const V3 end = path(1);
    if (style.apart == 0) return end;
    const V3 at = end + polar(direction) * (style.apart * size * reach), start = path(0.98);
    addHair(b, [&](double t) { return start.lerp(at, t); }, size * 0.045, colour, {.rows = 1, .taper = 0.2});
    return at;
  };
  addLeaflet(seat(angle, 1), angle, 1);
  for (int j = 0; j < pairs; j++)
    for (const int s : {-1, 1}) {
      const double direction = angle + s * (style.is_palmate ? 1.05 + 0.85 * j : 1.05);
      addLeaflet(style.is_palmate ? seat(direction, 0.3) : path(0.96 - 0.44 * (j + 1) / pairs), direction,
                 0.86 - 0.17 * j);
    }
}

}  // namespace treegen
