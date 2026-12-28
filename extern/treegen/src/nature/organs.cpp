#include "nature/organs.hpp"

#include "plants/surfaces.hpp"

namespace treegen {

using std::abs, std::cos, std::max, std::min, std::pow, std::sin, std::sqrt;

void addNeedle(Brush& b, const V3& at, const V3& direction, double length, double width, const Colour& colour,
               std::optional<V3> across) {
  V3 side = across.value_or(direction.cross(upward));
  if (side.lengthSq() < 1e-6) side = {1, 0, 0};
  side = side.normalized();
  b.patch(1, 1, 0, [&](double u, double t) -> Brush::Dot {
    return {at + direction * (length * t) + side * ((u - 0.5) * width * (1 - 0.92 * t)), colour * (0.86 + 0.3 * t)};
  });
}

void addStrand(Brush& b, const Brush::Path& path, double width, const Colour& colour, const StrandStyle& style) {
  const V3 across = style.side.normalized();
  b.patch(style.rows, 1, 3, [&](double u, double t) -> Brush::Dot {
    return {path(t) + across * ((u - 0.5) * width * (1 - 0.75 * t)), colour * (0.86 + 0.22 * t)};
  });
}

// One column of corners on every crest and in every furrow.
std::vector<std::vector<Crest>> addPleated(Brush& b, const Brush::Path& path, const Brush::Radius& radius,
                                           const Colour& colour, const PleatStyle& style) {
  const int ribs = style.ribs;
  std::vector<std::vector<Crest>> lines{size_t(ribs)};
  const Colour ridge = style.ridge.value_or(colour);
  const auto valley = [](double phase) { return 1 - abs(2 * (phase - std::floor(phase)) - 1); };
  SweepStyle stem{.rows = b.close ? int(rounded(style.rows * 1.5)) : style.rows, .cols = ribs * 2 * (b.close ? 2 : 1),
                  .tile = 3};
  stem.sculpt = [&](const V3& place, const V3& centre, double, double a) {
    const double phase = a * ribs / tau, k = rounded(phase);
    const V3 point = place.lerp(centre, style.depth * pow(valley(phase), 0.8));
    if (k < ribs && abs(phase - k) < 0.001) lines[size_t(k)].push_back({point, centre});
    return point;
  };
  stem.paint = [&](double t, double a, const Colour&, const V3&) {
    const double low = valley(a * ribs / tau);
    const Colour body = colour.lerp(ridge, style.tint * (1 - low));
    return (style.tone ? style.tone(t, body) : body) * (1.06 - 0.4 * low);
  };
  b.sweep(path, radius, colour, stem);
  return lines;
}

void visitAreoles(const std::vector<std::vector<Crest>>& lines, int tiers,
                  const std::function<void(const Areole&)>& visit, double from, double to) {
  for (int k = 0; k < int(lines.size()); k++) {
    const auto& line = lines[size_t(k)];
    for (int j = 0; j < tiers; j++) {
      const double t = from + (to - from) * (j + 0.5 * (k % 2)) / tiers;
      const double x = t * (double(line.size()) - 1), i = min(double(line.size()) - 2, std::floor(x));
      const Crest &low = line[size_t(i)], &high = line[size_t(i) + 1];
      const V3 place = low.place.lerp(high.place, x - i);
      V3 out = place - low.centre.lerp(high.centre, x - i);
      if (out.lengthSq() < 1e-9) continue;
      const V3 along = (high.place - low.place).normalized();
      out = (out + along * -out.dot(along)).normalized();
      visit({place, out, along, along.cross(out).normalized(), t, k, j});
    }
  }
}

void addSpines(Brush& b, const Areole& areole, int count, double length, double width, const Colour& colour,
               const SpineStyle& style) {
  for (int i = 0; i < count; i++) {
    const double q = style.spin + i * tau / count + areole.k * 0.7 + 0.5 * b.random();
    const V3 direction = (areole.along * cos(q) + areole.side * sin(q) +
                          areole.out * (style.lean * (0.7 + 0.6 * b.rng()))).normalized();
    const double size = length * (0.72 + 0.5 * b.rng());
    addNeedle(b, areole.place, direction, size, width, b.varied(colour, 0.5), direction.cross(areole.out));
  }
}

void addCorolla(Brush& b, const V3& at, double r, const Colour& colour, const CorollaStyle& style) {
  const V3& axis = style.axis;
  const double cup = style.cup, bowl = style.bowl, spin = style.spin.value_or(b.phase);
  const Colour throat = style.throat.value_or(colour * 0.8);
  const Frame ring(axis);
  for (int l = 0; l < style.layers; l++) {
    const double k = style.layers > 1 ? double(l) / (style.layers - 1) : 0;
    const int n = int(max(3.0, rounded(style.petals * (1 - 0.35 * k))));
    const double size = r * (1 - (1 - style.inner) * k), lift = cup + k * (1.25 - 0.55 * cup);
    for (int i = 0; i < n; i++) {
      const double a = spin + (i + l % 2 * 0.5 + 0.06 * b.random()) * tau / n + l * 0.13;
      const V3 out = ring(a), side = ring(a + PI / 2);
      const Colour tint = b.varied(colour, 0.14);
      const double reach = size / sqrt(1 + 0.55 * lift * lift);
      b.patch(style.rows, style.cols, 2, [&](double u, double t) -> Brush::Dot {
        const double x = 2 * u - 1;
        const double end = max(style.square, sqrt(max(0.0, 1 - pow(t, style.round))));
        const double w = size * style.width * (0.06 + pow(t, style.waist) * end * 1.12);
        const double z = size * (lift * (pow(t, 0.75 + bowl) - style.curl * 1.6 * pow(t, 3)) +
                                 style.fold * x * x * (0.4 + w / size));
        const double wave = style.ruffle * size * t * t * sin(9 * x + 7 * t + i * 2.1) * abs(x);
        const double along = reach * (t + (sin(t * PI * 0.6) - t) * min(1.0, bowl)) *
                             (1 - (0.1 + 0.12 * bowl) * x * x * t);
        return {at + out * (style.start * r + along) + side * (x * w) +
                    axis * (z + wave + (l * 0.015 + style.dome * k) * r),
                throat.lerp(tint, clamp(t * 3.2 - 0.12)) * (0.94 + 0.12 * t - 0.05 * x * x)};
      });
    }
  }
  if (style.eye)
    b.bead(at + axis * (r * (0.05 + 0.1 * cup)), r * 0.13, r * 0.13, *style.eye, {.axis = axis, .rows = 4, .cols = 6});
}

void addTrumpet(Brush& b, const V3& at, const V3& direction, double length, double r, const Colour& colour,
                const TrumpetStyle& style) {
  const double mouth = 0.7;
  const Colour tip = style.tip.value_or(colour);
  const auto opening = [=](double t) { return clamp((t - mouth) / (1 - mouth)); };
  b.sweep([&](double t) { return at + direction * (length * t) + upward * (-style.sag * length * t * t); },
          [&](double t) {
            return r * (0.3 + style.waist * sin(min(1.0, t * 1.7) * PI * 0.5) +
                        (style.flare - 0.9) * pow(opening(t), 1.6));
          },
          colour,
          {.rows = style.rows, .cols = style.cols, .tile = 2,
           .sculpt = [&](const V3& place, const V3&, double t, double a) {
             return place + direction * (style.cut * r * cos(style.lobes * a) * opening(t));
           },
           .paint = [&](double t, double, const Colour& c, const V3&) {
             return c.lerp(tip, clamp(t * 3 - 1.6)) * (0.86 + 0.2 * t);
           }});
}

V3 addPulp(Brush& b, const V3& at, const V3& direction, double length, double width, double thickness,
           const Colour& colour, const PulpStyle& style) {
  const V3 side = direction.cross(style.face).normalized(), n = side.cross(direction).normalized();
  const Colour tint = b.varied(colour, 0.3);
  const auto middle = [&](double t) {
    return at + direction * (length * t) + n * (style.bend * length * t * t) + side * (style.arc * length * t * t);
  };
  const auto shape = [&](double t) {
    return style.shape ? style.shape(t) : pow(t, 0.62) * sqrt(max(0.0, 1 - pow(t, 4))) * 1.16;
  };
  const int rows = style.rows.value_or(b.close ? 12 : 7), cols = style.cols.value_or(b.close ? 12 : 8);
  b.patch(rows, cols, style.tile, [&](double u, double t) -> Brush::Dot {
    // Rows close up towards both ends, where the outline turns quickly.
    const double y = 0.5 - 0.5 * cos(PI * (0.08 + 0.92 * t)) - (0.5 - 0.5 * cos(PI * 0.08)) * (1 - t);
    const double a = u * tau, x = cos(a), s = sin(a);
    const double w = max(style.neck * square(1 - y) * (y < 1 ? 1 : 0), shape(y)) + 0.004;
    const double depth = thickness * (0.25 + 0.75 * sqrt(min(1.0, w))) * (s > 0 ? 0.55 : 1);
    const V3 place = middle(y) + side * (x * w * width) +
                     n * (min(w * 3, 1.0) * depth * s + style.keel * width * w * x * x +
                          (style.wave ? style.wave(y, x) * width : 0));
    const Colour shade = tint * (0.86 + 0.16 * y + 0.12 * s);
    return {place, style.paint ? style.paint(y, x, shade, s) : shade};
  }, true);
  return middle(1);
}

std::function<V3(double, double)> addLamina(Brush& b, const V3& at, const V3& direction, double length,
                                            const Colour& colour, const LaminaStyle& style) {
  const V3 side = direction.cross(style.face).normalized(), n = side.cross(direction).normalized();
  const Colour tint = b.varied(colour, 0.22);
  const double swing = b.rng() * tau;
  const auto place = [=, o = style](double x, double t, double j) {
    const double q = abs(x), s = x < 0 ? -1 : 1, m = o.axis_row ? o.axis_row(t) : t;
    const auto [forward, sideways] = o.outline(t, s, j);
    const double stop = min(q, o.reach ? o.reach(j, s, t) : 1), y = m + (forward - m) * stop, w = sideways * stop;
    const double z = -o.droop * (square(max(0.0, y)) + 0.55 * w * w) + o.fold * w * (1 - 0.9 * w) +
                     (o.lift ? o.lift(j, s, stop, t) : 0) +
                     o.wave * w * stop * sin(o.waves * tau * t + swing + (s > 0 ? 1.3 : 0)) +
                     o.quilt * sin(PI * min(1.0, stop * 1.1)) * (std::fmod(j, 2) != 0 ? 1 : -1);
    return at + direction * (y * length) + side * (s * w * length) + n * (z * length);
  };
  b.patch(style.rows, style.cols.value_or(b.close ? 12 : 8), style.tile,
          [&](double u, double v, int j, int) -> Brush::Dot {
            const double t = style.row ? style.row(j) : v, x = 2 * u - 1;
            Colour shade = tint * (0.93 + 0.1 * cos(t * 9 + x * 2) - 0.05 * abs(x));
            if (style.vein && abs(x) < 0.03) shade = shade.lerp(*style.vein, 0.8);
            return {place(x, t, j), style.paint ? style.paint(t, x, shade, j) : shade};
          });
  return [place](double x, double t) { return place(x, t, 0.5); };
}

void addClefts(Brush& b, const V3& at, const V3& direction, double length, const Colour& colour,
               const CleftStyle& style) {
  const V3 side = direction.cross(upward).normalized(), n = side.cross(direction).normalized();
  const Colour tint = b.varied(colour, 0.22);
  const auto place = [&](double t, double q, int s, double z = 0) {
    const double m = style.axis_row(t);
    const auto [forward, sideways] = style.outline(t, s, 0);
    const double y = m + (forward - m) * q + style.bow * q * q * (1 - t) * min(1.0, 3 * t), w = sideways * q;
    return at + direction * (y * length) + side * (s * w * length) +
           n * ((z - style.droop * (square(max(0.0, y)) + 0.55 * w * w) + style.fold * w * (1 - 0.9 * w)) * length);
  };
  for (const int s : {-1, 1})
    for (int k = 0; k < style.lobes; k++) {
      const double hang = style.sway * b.random();
      const bool is_first = k == 0, is_last = k == style.lobes - 1;
      b.patch(style.rows, style.cols, 1, [&](double u, double v) -> Brush::Dot {
        const double x = (1 - 2 * u) * s, q = 1 - pow(1 - v, 1.35);
        // The leaf tip and the notch at the stalk keep their full outline.
        const double part = (is_last && x > 0) || (is_first && x < 0) ? 1 : style.open(q, k, s);
        const double t = clamp((k + 0.5 + 0.5 * x * part) / style.lobes);
        const double reach = is_last || is_first ? q : q * (1 - 0.05 * x * x);
        const Colour shade = tint * (0.97 + 0.07 * (1 - abs(x)) - 0.05 * q);
        return {place(t, reach, s, q * q * (hang - 0.012 * x * x)), style.paint ? style.paint(q, x, shade) : shade};
      });
    }
  // The raised midrib covers the line where the lobes meet.
  b.sweep([&](double t) { return place(0.17 + 0.8 * t, 0, 1); },
          [&](double t) { return length * 0.014 * (1 - 0.8 * t); }, style.vein, {.rows = 7, .cols = 4, .tile = 3});
}

Outline heartOutline(const HeartStyle& style) {
  return [=](double t, double, double) -> Rim {
    const auto [lobe, width, sharp, gap, shoulder] = style;
    if (t < 0.3) {
      // Around the lobe from the notch beside the stalk to its outer edge.
      const double a = t / 0.3 * PI * 0.94, middle = (gap + width * 0.93) / 2, r = (width * 0.93 - gap) / 2;
      return {-lobe * pow(sin(a), 0.8) * (1 - 0.18 * cos(a)) + shoulder * pow(t / 0.3, 3), middle - r * cos(a)};
    }
    const double s = (t - 0.3) / 0.7;
    return {shoulder + (1 - shoulder) * pow(s, 0.92),
            width * (0.97 + 0.25 * s * (1 - s)) *
                pow(max(0.0, 1 - pow(s, 1.5 / sharp + 0.35)), 0.62 + 0.36 * sharp)};
  };
}

Brush::Path addPetiole(Brush& b, const V3& from, const V3& to, double r, const Colour& colour,
                       const PetioleStyle& style) {
  const double lift = (to - from).length() * style.bow;
  const Brush::Path path = [=](double t) { return from.lerp(to, t) + upward * (lift * sin(PI * t)); };
  b.sweep(path, [&](double t) { return r * (1 - (1 - style.taper) * t) * (1 + style.sheath * pow(1 - t, 5)); }, colour,
          {.rows = style.rows, .cols = style.cols, .tile = 3});
  return path;
}

}  // namespace treegen
