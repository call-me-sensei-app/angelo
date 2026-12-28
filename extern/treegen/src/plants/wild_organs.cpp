#include "plants/wild_organs.hpp"

#include <stdexcept>

namespace treegen {

using std::abs, std::cos, std::max, std::min, std::pow, std::sin, std::sqrt;

Profile profileOf(std::string_view name) {
  static constexpr std::pair<std::string_view, Profile> profiles[] = {
      {"lance", [](double t) { return pow(sin(PI * pow(t, 0.78)), 0.95); }},
      {"oval", [](double t) { return pow(sin(PI * pow(t, 0.9)), 0.62); }},
      {"strap", [](double t) { return min(1.0, 0.45 + 3 * t) * sqrt(1 - pow(t, 4)); }},
      {"linear", [](double t) { return min(1.0, 0.6 + 4 * t) * pow(1 - t * t, 0.8); }},
      {"spoon",
       [](double t) {
         return t < 0.72 ? 0.2 + 0.8 * pow(sin(PI * 0.5 * max(0.0, (t - 0.25) / 0.47)), 1.6)
                         : sqrt(max(0.0, 1 - pow((t - 0.72) / 0.28, 2.4)));
       }},
      {"wedge", [](double t) { return (0.1 + 0.9 * pow(t, 0.8)) * sqrt(max(0.0, 1 - pow(t, 9))); }},
      {"fan", [](double t) { return 0.1 + 0.9 * pow(t, 0.8); }},  // blunt, its end is cut by `fringe`
      {"heart", [](double t) { return (0.1 + 0.9 * pow(t, 0.7)) * pow(max(0.0, 1 - pow(t, 12)), 0.4); }},
      {"round", [](double t) { return pow(sqrt(max(0.0, 1 - square(2 * t - 1))), 0.8); }},
      {"obovate",
       [](double t) {
         return (0.13 + 0.87 * sin(PI * 0.5 * min(1.0, t / 0.68))) *
                (t < 0.68 ? 1 : sqrt(max(0.0, 1 - pow((t - 0.68) / 0.32, 2.2))));
       }},
      {"tepal",
       [](double t) {
         return (0.35 + 0.65 * sin(PI * 0.5 * min(1.0, t / 0.45))) *
                (t < 0.45 ? 1 : pow(cos((t - 0.45) / 0.55 * PI * 0.5), 0.7));
       }},
      {"ray", [](double t) { return min(1.0, 0.35 + 2.4 * t) * sqrt(max(0.0, 1 - pow(t, 7))); }},
  };
  for (const auto& [word, profile] : profiles)
    if (word == name) return profile;
  throw std::logic_error("No such shape of a blade: " + std::string(name));
}

LeafPlane::LeafPlane(const V3& base, const V3& direction, const V3& axis, double length, double pitch, double droop,
                     double roll)
    : base_(base),
      direction_(direction),
      axis_(axis),
      across_(direction.cross(axis).normalized()),
      pitch_(pitch),
      droop_(droop),
      bend_(droop / length),
      cos_roll_(cos(roll)),
      sin_roll_(sin(roll)) {}

V3 LeafPlane::operator()(double x, double y, double lift) const {
  const double e = pitch_ - bend_ * y;
  const bool is_flat = abs(droop_) < 1e-3;
  const double out = is_flat ? y * cos(pitch_) : (sin(pitch_) - sin(e)) / bend_;
  const double rise = is_flat ? y * sin(pitch_) : (cos(e) - cos(pitch_)) / bend_;
  const V3 normal = direction_ * -sin(e) + axis_ * cos(e);
  return base_ + direction_ * out + axis_ * rise + across_ * (x * cos_roll_ - lift * sin_roll_) +
         normal * (lift * cos_roll_ + x * sin_roll_);
}

Organs::Organs(Sink& sink, const Recipe& recipe, double scale, double line)
    : recipe_(recipe), draw_(sink, recipe_), line_(line) {
  recipe_.height = scale;
}

void Organs::vertex(const Corner& corner, int panel) {
  V3 place = corner.position;
  // Leaves that droop come to rest on the soil instead of growing through it.
  if (place.y < 0) place.y *= 0.04;
  draw_.vertex(place, panel, corner.u, corner.v, corner.colour);
}

V3 Organs::curve(std::vector<V3> points, double from, double to, const Colour& colour, const StalkStyle& style) {
  const bool is_bent = points.size() > 2;
  const int steps = style.steps ? style.steps : is_bent ? 7 : 1;
  const V3 first = points.front(), last = points.back();
  const Curve path(std::move(points));
  const auto at = [&](double t) { return is_bent ? path.at(t) : first.lerp(last, t); };
  const Colour end = style.end.value_or(colour);
  V3 centre, u, v;
  double radius = 0;
  grid(steps, style.sides, 0, [&](double t, double x, int j, int i) {
    if (!i) {
      centre = at(t);
      const V3 along = (at(min(1.0, t + 0.02)) - at(max(0.0, t - 0.02))).normalized();
      if (!j) u = Frame(along)(0);
      u = (u + along * -u.dot(along)).normalized();
      v = along.cross(u);
      radius = max(line_, from + (to - from) * t);
    }
    return Corner{centre + u * (radius * cos(x * 2 * PI)) + v * (radius * sin(x * 2 * PI)), colour.lerp(end, t), x,
                  0.01 + 0.02 * t};
  });
  return at(1);
}

void Organs::strip(const V3& base, const V3& direction, double length, double width, const Colour& colour,
                   const StripStyle& s) {
  const LeafPlane at(base, direction, s.axis, length, s.pitch, s.droop, s.roll);
  const Profile profile = profileOf(s.shape);
  const int rows = s.lobes ? s.lobes * 4 : s.rows;
  if (s.thick) {
    // Flat above, with a keel below.
    static constexpr double section[7][2] = {{-1, 0},    {0, 0.12},      {1, 0}, {0.55, -0.62},
                                             {0, -1.15}, {-0.55, -0.62}, {-1, 0}};
    grid(rows, 6, s.panel, [&](double t, double x, int j, int i) {
      const double w = width * (j == rows ? 0.12 : max(0.1, profile(t)));
      const auto [px, pz] = section[i];
      Colour c = colour * (0.82 + 0.24 * t + (pz ? 0 : 0.08));
      if (s.edge) c = c.lerp(*s.edge, 0.8 * max(0.0, 3.4 * t - 2.4));
      return Corner{at(px * w, length * t, pz * w * s.thick), c, 0.15 + 0.1 * x, 0.06 * t};
    });
    return;
  }
  const bool is_fan = s.shape == "fan";
  grid(rows, s.cols, s.panel, [&](double t, double u, int j, int i) {
    const double x = 2 * u - 1;
    double w = width * max(j == rows ? 0.02 : 0.06, profile(t));
    if (is_fan && j == rows) w *= 0.94;
    if (s.lobes) w *= 1 - s.depth * (0.5 + 0.5 * cos(j * PI / 2)) * min(1.0, 6 * t);
    else if (s.teeth && j % 2) w *= 1 - s.teeth;
    double y = length * t + (s.lobes ? s.sweep * abs(x) * w * (t < 0.98 ? 1 : 0) : 0);
    if (s.notch) y -= length * s.notch * pow(t, 5) * pow(1 - abs(x), 1.4);
    if (is_fan) y -= length * 0.13 * t * x * x;
    if (s.fringe && i % 2) y -= length * s.fringe * pow(t, 8);
    const double lift = w * (s.fold * x * x * 2 + s.ripple * sin(9 * t + 5 * x));
    Colour c = colour * (0.8 + 0.24 * t + (abs(x) < 0.05 && !s.panel ? 0.1 : 0));
    if (s.shade) s.shade(c, t, x, 0);
    return Corner{at(x * w, y, lift), c, u, 0.04 + 0.92 * t};
  });
}

void Organs::plate(const V3& base, const V3& direction, double length, std::span<const OutlinePoint> outline,
                   const Colour& colour, const PlateStyle& s) {
  const LeafPlane at(base, direction, s.axis, length, s.pitch, s.droop, s.roll);
  const int half = int(outline.size()) - 1;
  const double wide = std::ranges::max(outline, {}, &OutlinePoint::x).x;
  const double low = std::ranges::min(outline, {}, &OutlinePoint::y).y;
  const double high = std::ranges::max(outline, {}, &OutlinePoint::y).y - low;
  grid(s.rings, 2 * half, s.panel, [&](double t, double u, int j, int i) {
    const OutlinePoint& point = outline[size_t(i <= half ? i : 2 * half - i)];
    const double px = i <= half ? point.x : -point.x;
    const double reach = t * (s.teeth && j == s.rings && i % 2 ? 1 - s.teeth : 1);
    const double x = px * reach * s.width, y = point.y * reach;
    Colour c = colour * (0.88 + 0.16 * t + s.nerve * point.nerve);
    if (s.shade) s.shade(c, t, x, y);
    const double lift = s.cup * (x * x) * 1.6 + s.wave * t * t * sin(i * 1.7);
    return Corner{at(x * length, y * length, lift * length), c, s.is_palmate ? u : 0.5 + 0.46 * px * reach / wide,
                  s.is_palmate ? 0.45 + 0.02 * t : (point.y * reach - low) / high};
  });
}

V3 Organs::lathe(const V3& base, const V3& axis, std::span<const Turned> rows, const Colour& colour,
                 const LatheStyle& style) {
  const Frame around(axis);
  grid(int(rows.size()) - 1, style.sides, style.panel, [&](double t, double u, int j, int i) {
    const auto [y, radius] = rows[size_t(j)];
    Colour c = colour;
    if (style.shade) style.shade(c, t, u, i);
    return Corner{base + axis * y + around(u * 2 * PI) * radius, c, u, 0.1 + 0.8 * t};
  });
  return base + axis * rows.back().y;
}

void Organs::ball(const V3& centre, const V3& axis, double width, double height, const Colour& colour, int sides,
                  int rows, int panel) {
  Turned rings[16];
  for (int j = 0; j <= rows; j++) {
    const double a = PI * (double(j) / rows - 0.5);
    rings[j] = {height * sin(a), max(width * 0.02, width * cos(a))};
  }
  lathe(centre, axis, std::span(rings, size_t(rows) + 1), colour,
        {sides, panel, [](Colour& c, double t, double, double) { c *= 0.8 + 0.3 * t; }});
}

}  // namespace treegen
