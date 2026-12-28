#include "mesh.hpp"

#include <limits>

namespace treegen {

Mesh::Box Mesh::bounds() const {
  constexpr double far = std::numeric_limits<double>::infinity();
  Box box{{far, far, far}, {-far, -far, -far}};
  for (size_t i = 0; i < corners(); i++) {
    const V3 p = position(i);
    for (int axis = 0; axis < 3; axis++) {
      box.min[axis] = std::min(box.min[axis], p[axis]);
      box.max[axis] = std::max(box.max[axis], p[axis]);
    }
  }
  return box;
}

void Mesh::translate(const V3& by) {
  for (size_t i = 0; i < corners(); i++) setPosition(i, position(i) + by);
}

void Mesh::scale(const V3& by) {
  for (size_t i = 0; i < corners(); i++) {
    const V3 p = position(i);
    setPosition(i, {p.x * by.x, p.y * by.y, p.z * by.z});
  }
  for (size_t i = 0; i < normals.size() / 3; i++) {
    const V3 n = normal(i);
    setNormal(i, V3{n.x / by.x, n.y / by.y, n.z / by.z}.normalized());
  }
}

void Mesh::computeNormals() {
  normals.assign(positions.size(), 0);
  for (size_t i = 0; i + 2 < index.size(); i += 3) {
    const uint32_t a = index[i], b = index[i + 1], c = index[i + 2];
    const V3 face = (position(c) - position(b)).cross(position(a) - position(b));
    for (const uint32_t corner : {a, b, c}) setNormal(corner, normal(corner) + face);
  }
  for (size_t i = 0; i < corners(); i++) setNormal(i, normal(i).normalized());
}

void Mesh::append(const Mesh& other) {
  const auto first = uint32_t(corners());
  const auto add = [](auto& to, const auto& from) { to.insert(to.end(), from.begin(), from.end()); };
  add(positions, other.positions);
  add(normals, other.normals);
  add(colours, other.colours);
  add(uvs, other.uvs);
  for (const uint32_t i : other.index) index.push_back(first + i);
}

void Batch::vertex(const V3& p, const V3& n, double u, double v, const Colour& c) {
  const auto add = [](std::vector<float>& to, double x, double y, double z) {
    to.push_back(float(x));
    to.push_back(float(y));
    to.push_back(float(z));
  };
  add(mesh.positions, p.x, p.y, p.z);
  add(mesh.normals, n.x, n.y, n.z);
  add(mesh.colours, c.r, c.g, c.b);
  mesh.uvs.push_back(float(u));
  mesh.uvs.push_back(float(v));
  count++;
}

void Batch::quad(uint32_t a, uint32_t b, uint32_t c, uint32_t d) {
  for (const uint32_t i : {a, b, c, a, c, d}) mesh.index.push_back(i);
  triangles += 2;
}

void Batch::tri(uint32_t a, uint32_t b, uint32_t c) {
  for (const uint32_t i : {a, b, c}) mesh.index.push_back(i);
  triangles++;
}

}  // namespace treegen
