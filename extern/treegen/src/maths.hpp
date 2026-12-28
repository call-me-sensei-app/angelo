// Numbers, directions and colours, with the same names and the same results as in the JavaScript version and
// in three.js, so that ported code can be read side by side with its source. Everything is double. Only what
// is stored in a mesh is float.
#pragma once
#include <algorithm>
#include <array>
#include <cmath>
#include <cstdint>
#include <numbers>
#include <string_view>
#include <vector>

namespace treegen {

inline constexpr double PI = std::numbers::pi;

constexpr double clamp(double x, double low = 0, double high = 1) { return std::max(low, std::min(high, x)); }
constexpr double mix(double a, double b, double t) { return a + (b - a) * t; }
constexpr double smooth(double x) { return x * x * (3 - 2 * x); }  // without clamping
constexpr double square(double x) { return x * x; }
// MathUtils.smoothstep of three.js.
constexpr double smoothstep(double x, double from, double to) {
  return x <= from ? 0 : x >= to ? 1 : smooth((x - from) / (to - from));
}
// Math.sin and Math.cos to the last bit, where std::sin differs once in fifty times. Slower, so only for the few places
// where the last bit decides something.
namespace exact {
double sin(double angle);
double cos(double angle);
}  // namespace exact
// Math.round: halves go up.
inline double rounded(double x) { return std::floor(x + 0.5); }
// x % y of JavaScript keeps the sign of x, as std::fmod does.

// What happens to a number that is written into a Uint8ClampedArray: halves go to the even neighbour.
inline uint8_t toByte(double x) { return x > 0 ? x < 255 ? uint8_t(std::nearbyint(x)) : 255 : 0; }

struct V3 {
  double x = 0, y = 0, z = 0;

  double& operator[](int axis) { return axis == 0 ? x : axis == 1 ? y : z; }
  double operator[](int axis) const { return axis == 0 ? x : axis == 1 ? y : z; }
  V3& operator+=(const V3& v) { x += v.x; y += v.y; z += v.z; return *this; }
  V3& operator-=(const V3& v) { x -= v.x; y -= v.y; z -= v.z; return *this; }
  V3& operator*=(double s) { x *= s; y *= s; z *= s; return *this; }
  friend V3 operator+(V3 a, const V3& b) { return a += b; }
  friend V3 operator-(V3 a, const V3& b) { return a -= b; }
  friend V3 operator*(V3 a, double s) { return a *= s; }
  friend V3 operator*(double s, V3 a) { return a *= s; }
  friend V3 operator-(const V3& a) { return {-a.x, -a.y, -a.z}; }

  double dot(const V3& v) const { return x * v.x + y * v.y + z * v.z; }
  V3 cross(const V3& v) const { return {y * v.z - z * v.y, z * v.x - x * v.z, x * v.y - y * v.x}; }
  double lengthSq() const { return dot(*this); }
  double length() const { return std::sqrt(lengthSq()); }
  // As in three.js: multiplies by one over the length, and leaves zero alone.
  V3 normalized() const {
    const double size = length();
    return *this * (1 / (size ? size : 1));
  }
  V3 lerp(const V3& to, double t) const { return {x + (to.x - x) * t, y + (to.y - y) * t, z + (to.z - z) * t}; }
  double distanceTo(const V3& v) const { return (*this - v).length(); }
  // Turned about an axis of length one, as by Vector3.applyAxisAngle.
  V3 turned(const V3& axis, double angle) const;
};

// A rotation, as in three.js.
struct Quaternion {
  double x = 0, y = 0, z = 0, w = 1;
  static Quaternion fromAxisAngle(const V3& axis, double angle);
  // Both of length one.
  static Quaternion fromUnitVectors(const V3& from, const V3& to);
  V3 apply(const V3& v) const;
};

// A colour as three.js keeps it: linear, and read from words such as #4e752d.
struct Colour {
  double r = 1, g = 1, b = 1;

  Colour() = default;
  Colour(double r, double g, double b) : r(r), g(g), b(b) {}
  explicit Colour(std::string_view hex);
  static Colour grey(double value) { return {value, value, value}; }  // setScalar

  double& operator[](int i) { return i == 0 ? r : i == 1 ? g : b; }
  double operator[](int i) const { return i == 0 ? r : i == 1 ? g : b; }
  Colour& operator*=(double s) { r *= s; g *= s; b *= s; return *this; }
  Colour& operator*=(const Colour& c) { r *= c.r; g *= c.g; b *= c.b; return *this; }
  friend Colour operator*(Colour a, double s) { return a *= s; }
  friend Colour operator*(Colour a, const Colour& c) { return a *= c; }
  Colour lerp(const Colour& to, double t) const { return {r + (to.r - r) * t, g + (to.g - g) * t, b + (to.b - b) * t}; }
  Colour toSrgb() const;    // convertLinearToSRGB
  Colour toLinear() const;  // convertSRGBToLinear
  std::array<double, 3> list() const { return {r, g, b}; }
};

// Points on a smooth curve through others: CatmullRomCurve3 of three.js with its usual centripetal form.
class Curve {
 public:
  explicit Curve(std::vector<V3> points) : points_(std::move(points)) {}
  V3 at(double t) const;                         // getPoint
  std::vector<V3> points(int divisions) const;   // getPoints

 private:
  std::vector<V3> points_;
};

// A stream of random numbers from a seed: `random` in rules.js.
class Random {
 public:
  explicit Random(double seed) : state_(uint32_t(int64_t(seed))) {}
  double operator()() {
    uint32_t t = state_ += 0x6d2b79f5u;
    t = (t ^ t >> 15) * (t | 1);
    t ^= t + (t ^ t >> 7) * (t | 61);
    return (t ^ t >> 14) / 4294967296.0;
  }
  // Leaves out so many numbers.
  void skip(uint64_t count) { state_ += uint32_t(count) * 0x6d2b79f5u; }

 private:
  uint32_t state_;
};

// Noise that repeats, so that pictures have no seams: `noiseSource` in noise.js. Not to be shared by threads.
class Noise {
 public:
  explicit Noise(double seed);
  // Smooth, from 0 to 1. `w` and `h` count its bumps along both sides of the picture.
  double noise(double u, double v, int w, int h) const;
  struct Period {
    int w, h;
  };
  double noise(double u, double v, Period period) const { return noise(u, v, period.w, period.h); }

  // The same noise at the centres of texels. Neighbouring rows usually lie between the same two
  // lines of the grid, so they can share the interpolation along those lines.
  class Rows {
   public:
    Rows(const Noise& noise, int size, Period period);
    void setRow(int y);
    double operator[](int x) const { return mix(lower_[size_t(x)], upper_[size_t(x)], weight_); }

   private:
    void fill(std::vector<double>& line, int row) const;
    const Noise& noise_;
    int size_, w_, h_, row_ = -2;
    double weight_ = 0;
    std::vector<double> lower_, upper_;
  };

  // The second smallest distance to the middle of a cell less the smallest: zero along the borders.
  double cells(double u, double v, int w, int h) const;

 private:
  const std::vector<double>& neighbours(int w, int h) const;
  std::vector<float> data_;
  struct Grid {
    int w, h;
    std::vector<double> points;
  };
  mutable std::vector<Grid> grids_;
};

}  // namespace treegen
