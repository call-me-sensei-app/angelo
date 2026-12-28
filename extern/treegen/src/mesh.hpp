// Triangles with normals, colours and places in a picture, and the batch that they are collected in.
#pragma once
#include <cstdint>
#include <span>
#include <vector>

#include "maths.hpp"

namespace treegen {

struct Mesh {
  std::vector<float> positions, normals, colours;  // three numbers per corner
  std::vector<float> uvs;                          // two
  std::vector<uint32_t> index;

  size_t corners() const { return positions.size() / 3; }
  V3 position(size_t i) const { return read(positions, i); }
  V3 normal(size_t i) const { return read(normals, i); }
  V3 colour(size_t i) const { return read(colours, i); }
  void setPosition(size_t i, const V3& v) { write(positions, i, v); }
  void setNormal(size_t i, const V3& v) { write(normals, i, v); }
  void setColour(size_t i, const V3& v) { write(colours, i, v); }

  struct Box {
    V3 min, max;
    V3 size() const { return max - min; }
    V3 middle() const { return (min + max) * 0.5; }
  };
  Box bounds() const;
  void translate(const V3& by);
  void scale(const V3& by);  // positions, and normals the other way round
  // As three.js does it, down to the rounding: the sum of the faces around a corner.
  void computeNormals();
  // Adds another mesh behind this one.
  void append(const Mesh& other);

 private:
  static V3 read(const std::vector<float>& list, size_t i) { return {list[i * 3], list[i * 3 + 1], list[i * 3 + 2]}; }
  static void write(std::vector<float>& list, size_t i, const V3& v) {
    list[i * 3] = float(v.x);
    list[i * 3 + 1] = float(v.y);
    list[i * 3 + 2] = float(v.z);
  }
};

// Whatever takes in corners and triangles: a mesh, or a picture that they are drawn into.
class Sink {
 public:
  virtual ~Sink() = default;
  virtual void vertex(const V3& p, const V3& n, double u, double v, const Colour& c) = 0;
  virtual void quad(uint32_t a, uint32_t b, uint32_t c, uint32_t d) = 0;
  virtual void tri(uint32_t a, uint32_t b, uint32_t c) = 0;
  uint32_t count = 0;  // of corners so far. The next one gets this number
};

// `Batch` in grow.js.
class Batch : public Sink {
 public:
  void vertex(const V3& p, const V3& n, double u, double v, const Colour& c) override;
  void quad(uint32_t a, uint32_t b, uint32_t c, uint32_t d) override;
  void tri(uint32_t a, uint32_t b, uint32_t c) override;
  Mesh geometry() &&{ return std::move(mesh); }

  uint32_t triangles = 0;
  // What was written so far, for code that goes back to it.
  Mesh mesh;
};

}  // namespace treegen
