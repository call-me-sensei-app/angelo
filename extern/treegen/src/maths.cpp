#include "maths.hpp"

#include <bit>
#include <charconv>
#include <utility>

namespace treegen {

V3 V3::turned(const V3& axis, double angle) const { return Quaternion::fromAxisAngle(axis, angle).apply(*this); }

Quaternion Quaternion::fromAxisAngle(const V3& axis, double angle) {
  const double s = std::sin(angle / 2);
  return {axis.x * s, axis.y * s, axis.z * s, std::cos(angle / 2)};
}

Quaternion Quaternion::fromUnitVectors(const V3& from, const V3& to) {
  double r = from.dot(to) + 1;
  Quaternion q;
  if (r < 1e-8) {
    r = 0;
    if (std::abs(from.x) > std::abs(from.z)) q = {-from.y, from.x, 0, r};
    else q = {0, -from.z, from.y, r};
  } else {
    const V3 c = from.cross(to);
    q = {c.x, c.y, c.z, r};
  }
  const double size = std::sqrt(q.x * q.x + q.y * q.y + q.z * q.z + q.w * q.w);
  if (size == 0) return {};
  const double k = 1 / size;
  return {q.x * k, q.y * k, q.z * k, q.w * k};
}

V3 Quaternion::apply(const V3& v) const {
  // t = 2 * cross(q, v), then v + w * t + cross(q, t)
  const double tx = 2 * (y * v.z - z * v.y), ty = 2 * (z * v.x - x * v.z), tz = 2 * (x * v.y - y * v.x);
  return {v.x + w * tx + y * tz - z * ty, v.y + w * ty + z * tx - x * tz, v.z + w * tz + x * ty - y * tx};
}

Colour::Colour(std::string_view hex) {
  uint32_t bits = 0xffffff;
  if (!hex.empty()) std::from_chars(hex.data() + 1, hex.data() + hex.size(), bits, 16);
  *this = Colour((bits >> 16 & 255) / 255.0, (bits >> 8 & 255) / 255.0, (bits & 255) / 255.0).toLinear();
}

Colour Colour::toLinear() const {
  const auto curve = [](double c) { return c < 0.04045 ? c * 0.0773993808 : std::pow(c * 0.9478672986 + 0.0521327014, 2.4); };
  return {curve(r), curve(g), curve(b)};
}

Colour Colour::toSrgb() const {
  const auto curve = [](double c) { return c < 0.0031308 ? c * 12.92 : 1.055 * std::pow(c, 0.41666) - 0.055; };
  return {curve(r), curve(g), curve(b)};
}

V3 Curve::at(double t) const {
  const auto count = int(points_.size());
  const double p = (count - 1) * t;
  int i = int(std::floor(p));
  double weight = p - i;
  if (weight == 0 && i == count - 1) {
    i = count - 2;
    weight = 1;
  }
  const auto& at = points_;
  // Beyond both ends the curve goes on as it came.
  const V3 p0 = i > 0 ? at[size_t(i - 1)] : at[0] - at[1] + at[0];
  const V3 &p1 = at[size_t(i % count)], &p2 = at[size_t((i + 1) % count)];
  const V3 p3 = i + 2 < count ? at[size_t(i + 2)] : at[size_t(count - 1)] - at[size_t(count - 2)] + at[size_t(count - 1)];
  const auto step = [](const V3& a, const V3& b) { return std::pow((a - b).lengthSq(), 0.25); };
  double dt0 = step(p0, p1), dt1 = step(p1, p2), dt2 = step(p2, p3);
  if (dt1 < 1e-4) dt1 = 1;
  if (dt0 < 1e-4) dt0 = dt1;
  if (dt2 < 1e-4) dt2 = dt1;
  const auto along = [&](double x0, double x1, double x2, double x3) {
    double t1 = (x1 - x0) / dt0 - (x2 - x0) / (dt0 + dt1) + (x2 - x1) / dt1;
    double t2 = (x2 - x1) / dt1 - (x3 - x1) / (dt1 + dt2) + (x3 - x2) / dt2;
    t1 *= dt1;
    t2 *= dt1;
    const double c2 = -3 * x1 + 3 * x2 - 2 * t1 - t2, c3 = 2 * x1 - 2 * x2 + t1 + t2;
    const double s = weight;
    return x1 + t1 * s + c2 * (s * s) + c3 * (s * s * s);
  };
  return {along(p0.x, p1.x, p2.x, p3.x), along(p0.y, p1.y, p2.y, p3.y), along(p0.z, p1.z, p2.z, p3.z)};
}

std::vector<V3> Curve::points(int divisions) const {
  std::vector<V3> all;
  for (int d = 0; d <= divisions; d++) all.push_back(at(double(d) / divisions));
  return all;
}

// --- Sine and cosine as in V8 -------------------------------------------------

namespace exact {
namespace {

// The part of fdlibm that V8 uses, for angles up to some hundred thousand turns.
double nearZeroSin(double x, double tail) {
  const double z = x * x, v = z * x;
  const double r = 8.33333333332248946124e-03 +
                   z * (-1.98412698298579493134e-04 +
                        z * (2.75573137070700676789e-06 + z * (-2.50507602534068634195e-08 +
                                                            z * 1.58969099521155010221e-10)));
  constexpr double s1 = -1.66666666666666324348e-01;
  return tail == 0 ? x + v * (s1 + z * r) : x - ((z * (0.5 * tail - v * r) - tail) - v * s1);
}

double nearZeroCos(double x, double tail) {
  const double z = x * x;
  const double r =
      z * (4.16666666666666019037e-02 +
           z * (-1.38888888888741095749e-03 +
                z * (2.48015872894767294178e-05 +
                     z * (-2.75573143513906633035e-07 + z * (2.08757232129817482790e-09 +
                                                         z * -1.13596475577881948265e-11)))));
  const uint64_t bits = std::bit_cast<uint64_t>(std::abs(x)), high = bits >> 32;
  if (high < 0x3fd33333) return 1 - (0.5 * z - (z * r - x * tail));
  const double q = high > 0x3fe90000 ? 0.28125 : std::bit_cast<double>((high - 0x00200000) << 32);
  return (1 - q) - ((0.5 * z - q) - (z * r - x * tail));
}

double quarters(double angle, int turns) {
  const double size = std::abs(angle);
  double rest = size, tail = 0;
  if (size > PI / 4) {
    // Takes away quarters of a turn, with half a turn in pieces so that nothing is lost.
    const double n = std::floor(size * 6.36619772367581382433e-01 + 0.5);
    double from = size - n * 1.57079632673412561417e+00, low = n * 6.07710050650619224932e-11;
    const auto exponent = [](double x) { return std::bit_cast<uint64_t>(std::abs(x)) >> 52; };
    const auto lost = [&] { return exponent(size) - exponent(rest); };
    rest = from - low;
    for (const auto& [part, next] : {std::pair{6.07710050630396597660e-11, 2.02226624879595063154e-21},
                                     std::pair{2.02226624871116645580e-21, 8.47842766036889956997e-32}}) {
      if (lost() <= (part > 1e-15 ? 16u : 49u)) break;
      const double before = from;
      from = before - n * part;
      low = n * next - ((before - from) - n * part);
      rest = from - low;
    }
    tail = (from - rest) - low;
    turns += (angle < 0 ? -1 : 1) * int(n);
  }
  if (angle < 0) rest = -rest, tail = -tail;
  const double value = turns & 1 ? nearZeroCos(rest, tail) : nearZeroSin(rest, tail);
  return turns & 2 ? -value : value;
}

}  // namespace

double sin(double angle) { return quarters(angle, 0); }
double cos(double angle) { return quarters(angle, 1); }

}  // namespace exact

// --- Noise ------------------------------------------------------------------

static int wrapped(int i, int size) {
  if (unsigned(i) < unsigned(size)) return i;
  const int rest = i % size;
  return rest < 0 ? rest + size : rest;
}

Noise::Noise(double seed) : data_(65536) {
  Random random(seed);
  for (float& value : data_) value = float(random());
}

double Noise::noise(double u, double v, int w, int h) const {
  const double x = u * w, y = v * h;
  const double i = std::floor(x), j = std::floor(y);
  const double a = smooth(x - i), b = smooth(y - j);
  const int l = wrapped(int(i), w), r = l + 1 == w ? 0 : l + 1;
  const int d = wrapped(int(j), h) * 256, t = d + 256 == h * 256 ? 0 : d + 256;
  const auto at = [&](int k) { return double(data_[size_t(k)]); };
  return mix(mix(at(d + l), at(d + r), a), mix(at(t + l), at(t + r), a), b);
}

Noise::Rows::Rows(const Noise& noise, int size, Period period)
    : noise_(noise), size_(size), w_(period.w), h_(period.h), lower_(size), upper_(size) {}

void Noise::Rows::fill(std::vector<double>& line, int row) const {
  const float* data = noise_.data_.data() + row * 256;
  for (int x = 0; x < size_; x++) {
    const double u = (x + 0.5) / size_ * w_;
    const int left = int(u), right = left + 1 == w_ ? 0 : left + 1;
    line[size_t(x)] = mix(data[left], data[right], smooth(u - left));
  }
}

void Noise::Rows::setRow(int y) {
  const double v = (y + 0.5) / size_ * h_;
  const int row = int(v);
  weight_ = smooth(v - row);
  if (row == row_) return;
  // Each worker starts at its own band, and a small picture can skip whole grid lines.
  if (row == row_ + 1) lower_.swap(upper_);
  else fill(lower_, row);
  fill(upper_, row + 1 == h_ ? 0 : row + 1);
  row_ = row;
}

// The offsets of the nine middles around every cell. A picture asks for the same few millions of times.
const std::vector<double>& Noise::neighbours(int w, int h) const {
  for (const Grid& grid : grids_)
    if (grid.w == w && grid.h == h) return grid.points;
  std::vector<double> points;
  points.reserve(size_t(w) * h * 18);
  for (int y = 0; y < h; y++)
    for (int x = 0; x < w; x++)
      for (int j = -1; j <= 1; j++)
        for (int i = -1; i <= 1; i++) {
          const int k = wrapped(y + j, h) * 256 + wrapped(x + i, w);
          points.push_back(i + double(data_[size_t(k)]));
          points.push_back(j + double(data_[size_t((k + 8117) & 65535)]));
        }
  grids_.push_back({w, h, std::move(points)});
  return grids_.back().points;
}

double Noise::cells(double u, double v, int w, int h) const {
  const double x = u * w, y = v * h;
  const int ix = int(std::floor(x)), iy = int(std::floor(y));
  const double fx = x - ix, fy = y - iy;
  const double* points = &neighbours(w, h)[size_t(wrapped(iy, h) * w + wrapped(ix, w)) * 18];
  double first = 8, second = 8;
  for (int j = 0; j < 18; j += 2) {
    const double dx = points[j] - fx, dy = points[j + 1] - fy, d = dx * dx + dy * dy;
    if (d < first) {
      second = first;
      first = d;
    } else if (d < second) second = d;
  }
  return std::sqrt(second) - std::sqrt(first);
}

}  // namespace treegen
