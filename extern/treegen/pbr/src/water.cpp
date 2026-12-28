// A tile of the open sea. Waves are drawn from the spectrum that wind raises on deep water (Phillips 1957) and summed
// with an inverse Fourier transform, as Tessendorf (2001) does for film: the tile repeats without a seam because every
// wave fits a whole number of times. Slopes come from the same sum, exactly; foam lies where choppy crests fold over,
// where the Jacobian of the sideways motion falls below zero.
#include <cmath>
#include <complex>
#include <cstdint>
#include <stdexcept>

#include "finish.hpp"

namespace treegen::pbr {

namespace {

using Complex = std::complex<double>;
constexpr double pi = 3.14159265358979323846, gravity = 9.81;

// Reproducible random numbers on every computer: splitmix64, and Gaussian ones from two of them.
class Random {
 public:
  explicit Random(uint64_t seed) : state_(seed * 0x9e3779b97f4a7c15ull + 0x632be59bd9b4e019ull) {}
  double uniform() {
    uint64_t z = (state_ += 0x9e3779b97f4a7c15ull);
    z = (z ^ (z >> 30)) * 0xbf58476d1ce4e5b9ull;
    z = (z ^ (z >> 27)) * 0x94d049bb133111ebull;
    return double((z ^ (z >> 31)) >> 11) * (1.0 / 9007199254740992.0);
  }
  double gaussian() {
    const double u = std::max(uniform(), 1e-300), v = uniform();
    return std::sqrt(-2 * std::log(u)) * std::cos(2 * pi * v);
  }

 private:
  uint64_t state_;
};

// In place, along one line of `n` values `stride` apart. Inverse: no scaling, the sign that sums waves.
void transform(Complex* data, int n, int stride) {
  for (int i = 1, j = 0; i < n; i++) {
    int bit = n >> 1;
    for (; j & bit; bit >>= 1) j ^= bit;
    j ^= bit;
    if (i < j) std::swap(data[size_t(i) * stride], data[size_t(j) * stride]);
  }
  for (int length = 2; length <= n; length <<= 1) {
    const Complex turn = std::polar(1.0, 2 * pi / length);
    for (int start = 0; start < n; start += length) {
      Complex w = 1;
      for (int k = 0; k < length / 2; k++) {
        Complex& a = data[size_t(start + k) * stride];
        Complex& b = data[size_t(start + k + length / 2) * stride];
        const Complex t = b * w;
        b = a - t;
        a += t;
        w *= turn;
      }
    }
  }
}

void transform2d(std::vector<Complex>& field, int n) {
  inBands(n, [&](int from, int to) {
    for (int y = from; y < to; y++) transform(&field[size_t(y) * n], n, 1);
  });
  inBands(n, [&](int from, int to) {
    for (int x = from; x < to; x++) transform(&field[size_t(x)], n, n);
  });
}

// Index of a wave in the transform for wave number m, from -n/2 to n/2 - 1, placed so that the sum is centred.
int wrapIndex(int m, int n) { return (m + n) % n; }

}  // namespace

Material makeWater(const tg_pbr_water_desc& desc) {
  const int n = int(desc.texels);
  if (n < 64 || n > 2048 || (n & (n - 1))) throw std::invalid_argument("Water needs 64 to 2048 texels, a power of two");
  if (!(desc.metres > 0) || !(desc.wind > 0)) throw std::invalid_argument("Water needs a size and some wind");
  const double size = desc.metres, wind = std::clamp(desc.wind, 1.0, 30.0);
  const double longest = wind * wind / gravity;  // the waves that this wind raises best
  const double smallest = size / n * 2;          // shorter waves would fall between texels
  const double wx = std::cos(desc.direction), wz = std::sin(desc.direction);

  // Heights of all waves, made real by pairing each with its mirror.
  std::vector<Complex> h0(size_t(n) * n);
  Random random(uint64_t(std::llround(desc.seed * 1000003.0)) + 17);
  for (int j = 0; j < n; j++)
    for (int i = 0; i < n; i++) {
      const int mx = i - n / 2, mz = j - n / 2;
      const double kx = 2 * pi * mx / size, kz = 2 * pi * mz / size, k = std::sqrt(kx * kx + kz * kz);
      const double a = random.gaussian(), b = random.gaussian();
      if (k < 1e-9) continue;
      const double along = (kx * wx + kz * wz) / k;
      // Waves that run against the wind are weaker still.
      const double facing = along * along * (along < 0 ? 0.25 : 1.0);
      const double spectrum = std::exp(-1 / (k * longest * k * longest)) / (k * k * k * k) * facing *
                              std::exp(-k * k * smallest * smallest);
      h0[size_t(wrapIndex(mz, n)) * n + wrapIndex(mx, n)] = Complex(a, b) * std::sqrt(spectrum / 2);
    }
  std::vector<Complex> height(h0.size()), slope_x(h0.size()), slope_z(h0.size()), dxx(h0.size()), dzz(h0.size()),
      dxz(h0.size());
  for (int j = 0; j < n; j++)
    for (int i = 0; i < n; i++) {
      const int mx = (i < n / 2 ? i : i - n), mz = (j < n / 2 ? j : j - n);
      const double kx = 2 * pi * mx / size, kz = 2 * pi * mz / size, k = std::sqrt(kx * kx + kz * kz);
      const size_t at = size_t(j) * n + i, mirror = size_t(wrapIndex(-mz, n)) * n + wrapIndex(-mx, n);
      const Complex h = h0[at] + std::conj(h0[mirror]);
      height[at] = h;
      slope_x[at] = Complex(0, kx) * h;
      slope_z[at] = Complex(0, kz) * h;
      // Choppy waves move sideways by -i k/|k| h; these are the derivatives of that motion.
      const double inv = k > 1e-9 ? 1 / k : 0;
      dxx[at] = -kx * kx * inv * h;
      dzz[at] = -kz * kz * inv * h;
      dxz[at] = -kx * kz * inv * h;
    }
  for (auto* field : {&height, &slope_x, &slope_z, &dxx, &dzz, &dxz}) transform2d(*field, n);

  // Steepness of a sea of this wind: the mean slope grows with it (Cox and Munk 1954), within reason.
  const size_t texels = size_t(n) * n;
  double slope_sum = 0, d_sum = 0, lowest = 1e300, highest = -1e300;
  for (size_t i = 0; i < texels; i++) {
    slope_sum += std::norm(Complex(slope_x[i].real(), slope_z[i].real()));
    d_sum += dxx[i].real() * dxx[i].real() + dzz[i].real() * dzz[i].real();
  }
  const double mean_slope = std::sqrt(slope_sum / double(texels));
  const double wanted_slope = std::sqrt(0.003 + 0.00512 * wind) * 0.75;
  const double scale = mean_slope > 0 ? wanted_slope / mean_slope : 0;
  const double sideways_spread = std::sqrt(d_sum / double(texels) / 2) * scale;
  const double chop = sideways_spread > 0 ? std::clamp(desc.choppiness, 0.0, 2.0) * 0.55 / sideways_spread : 0;
  for (size_t i = 0; i < texels; i++) {
    lowest = std::min(lowest, height[i].real());
    highest = std::max(highest, height[i].real());
  }

  Material material(n);
  material.surface = TG_PBR_WATER;
  material.specular = 0.02f;
  material.ior = 1.333f;
  std::vector<float> foam(texels);
  for (size_t i = 0; i < texels; i++) {
    const double jx = 1 + chop * dxx[i].real() * scale, jz = 1 + chop * dzz[i].real() * scale, jxz = chop * dxz[i].real() * scale;
    const double jacobian = jx * jz - jxz * jxz;
    foam[i] = float(std::clamp((0.2 - jacobian) / 0.5, 0.0, 1.0));
  }
  // Foam spreads a little from where crests break, wrapping round the tile.
  std::vector<float> soft(texels);
  for (int y = 0; y < n; y++)
    for (int x = 0; x < n; x++) {
      float sum = 0;
      for (int dy = -1; dy <= 1; dy++)
        for (int dx = -1; dx <= 1; dx++) sum += foam[size_t((y + dy + n) % n) * n + size_t((x + dx + n) % n)];
      soft[size_t(y) * n + x] = std::min(1.0f, sum / 9 * 1.4f);
    }
  const float base_roughness = 0.04f;
  for (size_t i = 0; i < texels; i++) {
    const double sx = slope_x[i].real() * scale, sz = slope_z[i].real() * scale;
    const double length = std::sqrt(sx * sx + sz * sz + 1);
    float* c = &material.colour.values[i * 4];
    c[0] = 0.78f, c[1] = 0.8f, c[2] = 0.8f, c[3] = soft[i];
    float* v = &material.normal.values[i * 4];
    v[0] = float(-sx / length), v[1] = float(-sz / length), v[2] = float(1 / length), v[3] = 0;
    const float h = float((height[i].real() - lowest) / std::max(highest - lowest, 1e-12));
    float* m = &material.mask.values[i * 4];
    m[0] = std::pow(base_roughness, 4.0f), m[1] = 1, m[2] = 0, m[3] = h;
    // Light scattered in the water shows through where crests stand high and thin.
    float* s = &material.scatter.values[i * 4];
    s[0] = 0.02f, s[1] = 0.22f, s[2] = 0.2f, s[3] = std::clamp((h - 0.55f) * 2.5f, 0.0f, 1.0f);
  }
  return material;
}

}  // namespace treegen::pbr
