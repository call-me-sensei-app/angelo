// Where branches leave the trunk. Ported from junction.js.
#include "junction.hpp"

#include <algorithm>

namespace treegen {

// A place between the corners of the trunk, on the same triangles as its mesh.
Wood::Surface Wood::surface(double row, double column) const {
  const int sides = trunk_.sides;
  column -= sides * std::floor(column / sides);
  const auto a = size_t(row) * size_t(sides + 1) + size_t(column);
  const double u = column - std::floor(column), v = row - std::floor(row);
  const size_t b = a + (u > v ? 1 : size_t(sides) + 1), c = a + size_t(sides) + 2;
  const double w0 = 1 - std::max(u, v), w1 = std::abs(u - v), w2 = std::min(u, v);
  const auto read = [&](V3 (Mesh::*what)(size_t) const) {
    const Mesh& mesh = batch.mesh;
    return (mesh.*what)(a) * w0 + (mesh.*what)(b) * w1 + (mesh.*what)(c) * w2;
  };
  return {read(&Mesh::position), read(&Mesh::normal).normalized(), read(&Mesh::colour)};
}

// Finds the first ring of a branch that is clear of the trunk. Works in a frame that follows a leaning trunk.
std::optional<Wood::Junction> Wood::junction(double t, const std::vector<V3>& points, double radius) const {
  if (!(t > 0.05 && t < 0.97)) return {};
  const auto& path = trunk_.path;
  const int sides = trunk_.sides, last = int(path.size()) - 1;
  const double row = t * last;
  const auto i = size_t(std::max(1, std::min(last - 1, int(rounded(row)))));
  V3 tangent = path[i + 1] - path[i - 1];
  if (tangent.lengthSq() < 1e-12) return {};
  tangent = tangent.normalized();
  const auto spoke = [&](double s) { return batch.mesh.position(i * size_t(sides + 1) + size_t(rounded(s))) - path[i]; };
  V3 x = spoke(0);
  const double r = (x.length() + spoke(sides / 2.0).length() + spoke(sides / 4.0).length() + spoke(3.0 * sides / 4).length()) / 4;
  if (radius > 0.95 * r || radius < 0.06 * r || x.lengthSq() < 1e-12) return {};
  x = x.normalized();
  V3 y = tangent.cross(x);
  if (y.lengthSq() < 1e-12) return {};
  y = y.normalized();
  for (int k = 1; k <= double(points.size() - 1) * 0.6; k++) {
    V3 d = points[size_t(k)] - points[0];
    V3 out = d + tangent * -d.dot(tangent);
    if (out.length() < r + 1.3 * radius) continue;
    out = out.normalized();
    d = d.normalized();
    const double sine = d.dot(out);
    if (sine < 0.27) return {};
    const double rise = d.dot(tangent) / sine, pitch = path[i + 1].distanceTo(path[i - 1]) / 2;
    const double centre = row + r * rise / pitch;
    if (centre + 1.7 * radius / (pitch * sine) >= last) return {};
    return Junction{k, d, tangent, out, tangent.cross(out), centre, rise, r, pitch, std::atan2(out.dot(y), out.dot(x)), sides, last + 1 - 1.001};
  }
  return {};
}

// Bends the foot of a branch out of the bark: it starts just below it, leaves along the surface and runs into the
// ring that is already there.
void Wood::fit(const Junction& join, uint32_t start, int sides, const std::vector<V3>& points, double tile_height) {
  Mesh& mesh = batch.mesh;
  const uint32_t rows = uint32_t(join.ring) + 5, columns = uint32_t(sides) + 1;
  for (uint32_t s = 0; s < columns; s++) {
    const size_t end = start + rows * columns + s;
    const V3 tip = mesh.position(end), normal = mesh.normal(end), tint = mesh.colour(end);
    const V3 offset = tip - points[size_t(join.ring)];
    const auto [row, column] = join.footprint(offset);
    const Surface base = surface(row, column);
    const double r = offset.length();
    const V3 root = base.position + base.normal * (-0.09 * r);
    V3 a = base.position.lerp(tip, 0.57);
    a += base.normal * (-(a - base.position).dot(base.normal) + 0.09 * r);
    const double length = tip.distanceTo(root);
    const V3 b = tip + join.direction * -std::min(0.38 * length, 1.22 * r);
    for (uint32_t j = 0; j <= rows; j++) {
      const size_t id = start + j * columns + s;
      const double t = double(j) / rows, f = 1 - t, w = smoothstep(t, 0.12, 0.93);
      mesh.setPosition(id, root * (f * f * f) + a * (3 * t * f * f) + b * (3 * t * t * f) + tip * (t * t * t));
      mesh.setNormal(id, base.normal.lerp(normal, w).normalized());
      mesh.setColour(id, base.tint.lerp(tint, w));
      mesh.uvs[id * 2] = mesh.uvs[end * 2];
      mesh.uvs[id * 2 + 1] = float(mesh.uvs[end * 2 + 1] - f * length / tile_height);
    }
  }
}

}  // namespace treegen
