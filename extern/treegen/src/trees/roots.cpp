// Roots that run along the ground. Ported from surface-roots.js.
#include <algorithm>

#include "../plants/surfaces.hpp"
#include "junction.hpp"

namespace treegen {

// What sort of root it is, and where it leaves the tree.
struct Wood::RootStyle {
  double foot = 0;  // how far out the trunk ends
  bool is_low = false, is_fork = false;
  bool is_fin = false;  // goes on from a buttress
  bool is_sleek = false;
  std::function<double(double)> wall;  // the height of the trunk over each distance
};

// Turns a root toward the closest ridge at the foot of the trunk, and says how far that reaches out. With
// buttresses it can be several times the radius of the trunk.
double Wood::rootCollar(V3& direction) const {
  const double r = p_.radius;
  double best = -INFINITY;
  V3 foot;
  for (int s = 0; s < trunk_.sides; s++) {
    V3 rim = batch.mesh.position(size_t(s));
    rim.y = 0;
    const double radius = rim.length(), alignment = direction.dot(rim) / radius;
    if (alignment < 0.97) continue;
    const double score = radius + r * 5 * (alignment - 1);
    if (score <= best) continue;
    best = score;
    foot = rim;
  }
  if (std::isinf(best)) return r;
  direction = foot.normalized();
  return foot.length();
}

// How high the trunk stands over each distance out in one direction. A root may lean on that wall, but must not
// stand up beside a leaning stem.
std::function<double(double)> Wood::rootWall(const V3& direction) const {
  const int segments = int(trunk_.path.size()) - 1, rows = std::min(segments, int(std::ceil(0.35 * segments)));
  struct Edge {
    double out = 0, y = 0;
  };
  std::vector<Edge> profile;
  for (int row = 0; row <= rows; row++) {
    Edge edge;
    for (int s = 0; s < trunk_.sides; s++) {
      const V3 at = batch.mesh.position(size_t(row * (trunk_.sides + 1) + s));
      const double out = direction.dot(at);
      if (out > edge.out && out > 0.96 * std::hypot(at.x, at.z)) edge = {out, at.y};
    }
    profile.push_back(edge);
  }
  return [profile](double d) {
    size_t i = 0;
    while (i + 1 < profile.size() && profile[i + 1].out > d) i++;
    if (i + 1 == profile.size()) return profile[i].y;
    const auto [a, low] = profile[i];
    const auto [b, high] = profile[i + 1];
    return a <= d ? 0 : low + (high - low) * (a - d) / (a - b);
  };
}

// Grows one root. Its seam lies on the ground and its back is raised.
std::vector<Wood::Section> Wood::traceRoot(const V3& base, const V3& direction, double length, double width, const RootStyle& style) {
  const Recipe& p = p_;
  const double r = p.radius, amount = p.surface_roots, foot = style.foot;
  const bool is_paper = p.bark_type == "paper" || p.bark_type == "scroll", is_fork = style.is_fork, is_fin = style.is_fin;
  Random& draw = is_fork ? root_forks_ : root_random_;
  const V3 side = direction.cross(up);
  const double phase = draw() * 2 * PI, start_angle = std::atan2(-direction.z, direction.x);
  const double curve = (draw() - 0.5) * 0.24;
  const bool is_compact = amount == 0, is_close = p.isCloseup();
  // Short toes run straight out. A bend would turn their tips into hooks.
  const double longer = is_fork ? 1 : smoothstep(amount, 0, 0.35);
  const double curl = is_fork ? 1 : longer * smoothstep((length - foot) / r, 0.3, 2.2);
  const double drift = (draw() - 0.5) * (0.06 + 0.37 * curl);
  const int segments = is_fork ? 8 : is_compact ? (is_close ? 12 : 8) : is_close ? 24 : 16;
  const int sides = is_fork ? 8 : is_compact ? 10 : is_close ? 16 : 12;
  limbs_++;

  // The sections come first, so that the normals can follow the slope between them.
  std::vector<Section> sections;
  for (int i = 0; i <= segments; i++) {
    const double t = double(i) / segments;
    // A short root spends more of its rings on its round end.
    const double d = length * (is_compact ? std::sin(t * PI / 2) : t);
    const double bend = t * (curl * curve * std::sin(7 * t + phase) + drift * t + 0.018 * std::sin(14 * t - phase));
    // It sinks through the soil. The strip that is left above narrows with the square root of its height.
    const double out = d / length, sink = 1 - out * out, end = 1 - 0.99 * smoothstep(t, 0.54, 1);
    const double taper = mix(0.004 + 0.996 * std::sqrt(sink), 0.008 + 0.992 * (1 - 0.49 * t) * std::sqrt(1 - std::pow(t, 5)), longer);
    const double swell = 1 + (0.25 + 0.75 * longer) * (0.136 * std::sin(11 * t + phase) + 0.064 * std::sin(19 * t - phase));
    const double shoulder = is_fork ? 0 : 1 - smoothstep(d, 0, foot + r * 1.2);
    // Leaves the stem in a hollow curve, under its flare.
    const double lean = is_fork ? 0 : r * (style.is_low ? 0.2 : 1) * square(std::max(0.0, 1 - d / (foot + r * 0.9)));
    const double rise = style.wall ? std::min(lean, 0.8 * style.wall(d)) : lean;
    // The open first ring is hidden inside the parent. On a buttress the root widens towards its tip, so that no
    // edge breaks the thin fin.
    const double inlet = i == 0 ? (is_fork ? 0.38 : is_fin ? 0.3 : 0.51) : 1;
    const double spread = is_fin ? 0.25 + 0.75 * smoothstep(d, 0, foot) : 1;
    const double half_width = width * taper * swell * (1 + (is_fin ? 0 : 0.59) * shoulder) * inlet * spread;
    const double crest = style.is_low ? 0.25 + 0.065 * std::sin(13 * t + phase) : 0.94 + 0.16 * std::sin(8 * t + phase);
    const double blunt = mix((style.is_sleek || is_fin ? 0.44 : 0.62) * std::sqrt(sink), end, longer);
    sections.push_back({base + direction * d + side * (length * bend), half_width,
                        half_width * crest * blunt + rise * (is_fin ? 0.38 : 1) * end + 0.0004 * r});
  }

  // Fades the normals and colours of the trunk over the ridge that leaves it.
  const auto& path = trunk_.path;
  const auto blend = [&](const V3& at, V3& normal, Colour& colour) {
    size_t i = 0;
    while (i < path.size() - 2 && path[i + 1].y < at.y) i++;
    const double t = clamp((at.y - path[i].y) / std::max(0.0001, path[i + 1].y - path[i].y), 0, 0.999), row = double(i) + t;
    const V3 centre = path[i].lerp(path[i + 1], t);
    const double offset = std::atan2(centre.z - at.z, at.x - centre.x) - start_angle;
    double angle = start_angle + std::atan2(std::sin(offset), std::cos(offset));
    if (kind_.plank) angle = finAngle(angle, row / double(path.size() - 1));
    const Surface bark = surface(row, angle * trunk_.sides / (2 * PI));
    const double share = 1 - smoothstep(at.distanceTo(bark.position) / r, 0.08, 0.94);
    if (!share) return;
    colour = colour.lerp({bark.tint.x, bark.tint.y, bark.tint.z}, share);
    normal = normal.lerp(bark.normal, share).normalized();
  };

  double distance = 0;
  for (int i = 0; i <= segments; i++) {
    const double t = double(i) / segments;
    const auto& [centre, half_width, height] = sections[size_t(i)];
    const Section& before = sections[size_t(std::max(0, i - 1))];
    const Section& after = sections[size_t(std::min(segments, i + 1))];
    if (i) distance += centre.distanceTo(before.centre);
    const V3 chord = after.centre - before.centre;
    const double slope = (before.height - after.height) / chord.length();
    const double narrowing = (before.half_width - after.half_width) / chord.length();
    const V3 tangent = chord.normalized(), across = tangent.cross(up);
    const double earth = (is_fork ? 1 : smoothstep((distance - foot) / r, -0.3, 1.9)) * (is_paper ? 0.82 : 0.23);
    for (int j = 0; j <= sides; j++) {
      const double a = 2 * PI * j / sides;
      // Only its top can be seen. The flat underside lies on the ground.
      const double rise = std::max(0.0, -std::cos(a));
      const double ridge = 1 + 0.046 * std::sin(5 * a + t * 5 + phase) + 0.034 * std::cos(3 * a - t * 8);
      V3 at = centre + across * (-std::sin(a) * half_width * ridge);
      at.y = height * rise * ridge;
      V3 normal = across * (-std::sin(a) * height);
      normal.y = -std::cos(a) * half_width;
      normal = (normal + tangent * (slope * rise * normal.y + narrowing * height * square(std::sin(a)))).normalized();
      const double shade = (0.24 + 0.65 * rise) * (1 - 0.36 * t);
      Colour colour = Colour(1 - 0.88 * earth, 1 - earth, 1 - 1.065 * earth) * shade;
      if (!is_fork && distance < foot + r) blend(at, normal, colour);
      const uint32_t b = batch.count, wide = uint32_t(sides);
      batch.vertex(at, normal, double(j) / sides + phase, distance / p.bark_scale + phase, colour);
      if (i && j) batch.quad(b - wide - 2, b - wide - 1, b, b - 1);
    }
  }
  return sections;
}

void Wood::surfaceRoot(const V3& origin, const V3& delta) {
  double phase;
  const std::vector<V3> points = course(origin, delta, 8, 1, -0.06, true, phase);
  const Recipe& p = p_;
  const double r = p.radius, amount = p.surface_roots;
  const bool has_planks = kind_.plank > 0, is_paper = p.bark_type == "paper" || p.bark_type == "scroll";
  const std::string_view type = p.bark_type;
  // Young, slender and smooth stems barely show their roots.
  const bool is_sleek = is_paper || type == "smooth" || type == "fine" || type == "lenticel" || type == "ringed" || type == "lace" ||
                        p.species == "Queensland Kauri";
  const double stout = (is_paper ? 0.05 : is_sleek ? 0.13 : 0.4) * (0.6 + 0.4 * smoothstep(r, 0.12, 0.45));
  // Keeps the direction that the anchors of the tree had, but not their height: on a tall tree that would leave
  // the whole root in the air.
  V3 run = points.back() - points[0];
  run.y = 0;
  const double load = clamp(run.length() / r, 1, 4.8);
  V3 direction = run.normalized();
  // Every plank gets a root of its own before any of them gets two.
  if (has_planks && roots_ < fins) direction = radial(2 * PI * roots_ / fins);
  const double radius = rootCollar(direction);
  // A buttress carries the root most of the way out.
  const bool is_fin = has_planks && radius > 2.4 * r;
  const double start = is_fin ? radius - 1.7 * r : std::min(r * 0.38, radius * 0.35), foot = radius - start;
  if (roots_ % 3 == 0) shallow_root_ = roots_ + int(root_relief_() * 3);
  const bool is_low = roots_ == shallow_root_;
  // The others stay inside of the planks unless the roots are laid bare.
  const bool is_spare = has_planks && roots_ >= fins;
  const bool is_major = roots_++ % 2 == 0;
  const double reach = is_major ? 0.86 + root_random_() * 1.09 : 0.07 + root_random_() * 0.71;
  const double toe = (0.15 + root_random_() * 0.27) * std::min(1.0, p.flare) * (is_fin ? 0.7 : stout);
  const double length = foot + r * (load * (toe + amount * reach) - (is_spare ? 0.5 : is_sleek && !is_fin ? 0.09 : 0));
  const double width = r * (is_major ? 0.51 : 0.37) * (is_fin ? 0.62 : 1) * (0.86 + root_random_() * 0.28) * (0.89 + 0.17 * p.flare);
  const std::vector<Section> sections =
      traceRoot(direction * start, direction, length, width, {foot, is_low, false, is_fin, is_sleek, rootWall(direction)});
  if (!is_major || amount <= 0) return;
  // The fork starts inside the middle ring and shows more of itself the more the root is exposed.
  const size_t middle = sections.size() / 2;
  const double sign = root_forks_() < 0.5 ? 1 : -1, angle = sign * (0.43 + root_forks_() * 0.58);
  const V3 branch = (sections[middle + 1].centre - sections[middle - 1].centre).normalized().turned(up, angle);
  const double span = length * (0.23 + 0.245 * root_forks_()) * (0.15 + 0.85 * amount);
  traceRoot(sections[middle].centre, branch, span, sections[middle].half_width * 0.73 * std::sqrt(amount),
            {.is_low = is_low, .is_fork = true, .is_sleek = is_sleek});
}

}  // namespace treegen
