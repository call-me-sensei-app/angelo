/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 * SPDX-License-Identifier: GPL-2.0-or-later
 *
 * Intel oneAPI / SYCL 2020 GPU backend for bf_intern_angelo_gpu_sim.
 * Compiled into optional companion DSO bf_intern_angelo_gpu_sim_oneapi.{so,dll}
 * using icpx -fsycl and loaded lazily via dlopen/LoadLibrary so non-Intel systems
 * carry zero runtime dependency on libsycl / Level Zero.
 */

#ifdef ANGELO_GPUSIM_HAS_ONEAPI

#include <sycl/sycl.hpp>

#include "angelo_gpu_sim_api.h"
#include "angelo_apic_fluid_api.h"
#include "gpu_sim_internal.h"
#include "gpu_sim_apic_fluid_internal.h"
#include "gpu_sim_airflow_internal.h"

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <memory>
#include <mutex>
#include <vector>

namespace {

constexpr float kPi = 3.14159265358979323846f;

struct OneApiState {
  /* Constructed lazily inside try/catch in get_oneapi(): a value-member sycl::queue
   * default-constructs with sycl::default_selector_v and throws uncaught sycl::exception
   * (0xe06d7363 on Windows) on machines without any SYCL/OpenCL/Level-Zero device. */
  std::unique_ptr<sycl::queue> q;
  bool ready = false;
  int32_t max_wg = 256;
  char dev_name[128] = {0};
  std::mutex mtx;

  struct PoolBuf {
    void *ptr = nullptr;
    size_t bytes = 0;
  };
  std::vector<PoolBuf> pool;
  size_t pool_bytes = 0;
  static constexpr size_t kMaxPoolBytes = 256ULL * 1024ULL * 1024ULL;

  ~OneApiState()
  {
    if (ready && q) {
      try { q->wait(); } catch (...) {}
      for (auto &e : pool) {
        try { sycl::free(e.ptr, *q); } catch (...) {}
      }
      pool.clear();
      pool_bytes = 0;
    }
  }
};

static OneApiState &get_oneapi()
{
  static OneApiState st;
  static std::once_flag once;
  std::call_once(once, []() {
    try {
      sycl::device dev(sycl::gpu_selector_v);
      st.q = std::make_unique<sycl::queue>(dev, sycl::property::queue::in_order{});
      std::string name = dev.get_info<sycl::info::device::name>();
      std::snprintf(st.dev_name, sizeof(st.dev_name), "%.127s", name.c_str());
      st.max_wg = int32_t(std::min<size_t>(1024, dev.get_info<sycl::info::device::max_work_group_size>()));
      st.ready = true;
    }
    catch (...) {
      st.q.reset();
      st.ready = false;
    }
  });
  return st;
}

template<typename T>
struct ScopedUsm {
  OneApiState &st;
  T *ptr = nullptr;
  size_t bytes = 0;

  ScopedUsm(OneApiState &s, size_t count) : st(s), bytes(std::max<size_t>(16, count * sizeof(T)))
  {
    for (size_t i = 0; i < st.pool.size(); ++i) {
      if (st.pool[i].bytes >= bytes && st.pool[i].bytes <= bytes * 2) {
        ptr = static_cast<T *>(st.pool[i].ptr);
        bytes = st.pool[i].bytes;
        st.pool_bytes -= bytes;
        st.pool[i] = st.pool.back();
        st.pool.pop_back();
        return;
      }
    }
    ptr = static_cast<T *>(sycl::malloc_device(bytes, *st.q));
  }
  ~ScopedUsm() noexcept
  {
    if (!ptr) return;
    if (std::uncaught_exceptions() > 0) {
      try {
        st.q->wait();
      }
      catch (...) {
      }
    }
    if (bytes > OneApiState::kMaxPoolBytes / 2) {
      try { sycl::free(ptr, *st.q); } catch (...) {}
      return;
    }
    try {
      while (!st.pool.empty() && st.pool_bytes + bytes > OneApiState::kMaxPoolBytes) {
        sycl::free(st.pool.front().ptr, *st.q);
        st.pool_bytes -= st.pool.front().bytes;
        st.pool.erase(st.pool.begin());
      }
      st.pool.push_back({ptr, bytes});
      st.pool_bytes += bytes;
    }
    catch (...) {
      try { sycl::free(ptr, *st.q); } catch (...) {}
    }
  }
  ScopedUsm(const ScopedUsm &) = delete;
  ScopedUsm &operator=(const ScopedUsm &) = delete;
};

inline int idx3(int x, int y, int z, int n) { return (z * n + y) * n + x; }
inline uint32_t oa_pcg(uint32_t x) {
  uint32_t s = x * 747796405u + 2891336453u;
  uint32_t w = ((s >> ((s >> 28u) + 4u)) ^ s) * 277803737u;
  return (w >> 22u) ^ w;
}
inline float oa_h2f(int ix, int iy, uint32_t seed) {
  uint32_t h = oa_pcg(uint32_t(ix) * 374761393u + uint32_t(iy) * 668265263u + seed * 1442695041u);
  return float(h & 0x00FFFFFFu) * (1.0f / 16777216.0f);
}
inline float oa_tnoise(float u, float v, int per, uint32_t seed) {
  float x = u * float(per), y = v * float(per);
  int x0 = int(sycl::floor(x)), y0 = int(sycl::floor(y));
  float fx = x - float(x0), fy = y - float(y0);
  float sx = fx * fx * (3.0f - 2.0f * fx), sy = fy * fy * (3.0f - 2.0f * fy);
  int wx0 = ((x0 % per) + per) % per, wx1 = (wx0 + 1) % per;
  int wy0 = ((y0 % per) + per) % per, wy1 = (wy0 + 1) % per;
  float nx0 = oa_h2f(wx0, wy0, seed) * (1.0f - sx) + oa_h2f(wx1, wy0, seed) * sx;
  float nx1 = oa_h2f(wx0, wy1, seed) * (1.0f - sx) + oa_h2f(wx1, wy1, seed) * sx;
  return nx0 * (1.0f - sy) + nx1 * sy;
}

static int32_t oneapi_available(char *name_out, int32_t name_cap, int32_t *max_tpg_out)
{
  try {
    OneApiState &st = get_oneapi();
    if (!st.ready || !st.q) return 0;
    if (name_out && name_cap > 0) std::snprintf(name_out, size_t(name_cap), "%s", st.dev_name);
    if (max_tpg_out) *max_tpg_out = st.max_wg;
    return 1;
  }
  catch (...) {
    return 0;
  }
}

static void oneapi_purge_pool(void)
{
  try {
    OneApiState &st = get_oneapi();
    if (!st.ready || !st.q) return;
    std::lock_guard<std::mutex> lk(st.mtx);
    st.q->wait();
    for (auto &e : st.pool) sycl::free(e.ptr, *st.q);
    st.pool.clear();
    st.pool_bytes = 0;
  }
  catch (...) {
  }
}

static void oneapi_pool_stats(int64_t *bytes_cached, int32_t *buffers_cached)
{
  try {
    OneApiState &st = get_oneapi();
    std::lock_guard<std::mutex> lk(st.mtx);
    if (bytes_cached) *bytes_cached = int64_t(st.pool_bytes);
    if (buffers_cached) *buffers_cached = int32_t(st.pool.size());
  }
  catch (...) {
    if (bytes_cached) *bytes_cached = 0;
    if (buffers_cached) *buffers_cached = 0;
  }
}

static int32_t oneapi_smoke(const AngeloSmokeDesc *d, float *out_dens, float *out_temp, float *out_max_div)
{
  OneApiState &st = get_oneapi();
  if (!st.ready || !st.q) return -30;
  std::lock_guard<std::mutex> lk(st.mtx);
  try {
    const int n = d->grid_res;
    const size_t n3 = size_t(n) * size_t(n) * size_t(n);
    const float cell = d->domain_size_m / float(n), er = std::max(cell * 1.1f, d->emitter_radius);
    const float er2 = er * er, inv_2c = 0.5f / std::max(1e-6f, cell);
    const float dec_d = std::exp(-0.1f * d->dt), dec_t = std::exp(-std::max(0.0f, d->cooling_rate) * d->dt);
    const float dec_f = std::exp(-0.15f * d->dt);
    const bool need_fire = (d->is_fire != 0);

    ScopedUsm<float> bu(st, n3), bv(st, n3), bw(st, n3), bu2(st, n3), bv2(st, n3), bw2(st, n3);
    ScopedUsm<float> bdens(st, n3), btemp(st, n3), bfuel(st, need_fire ? n3 : 4), btmp(st, n3);
    ScopedUsm<float> bdiv(st, n3), bp0(st, n3), bp1(st, n3);
    for (float *p : {bu.ptr, bv.ptr, bw.ptr, bu2.ptr, bv2.ptr, bw2.ptr, bdens.ptr, btemp.ptr, btmp.ptr, bdiv.ptr, bp0.ptr, bp1.ptr}) {
      if (!p) return -31;
      st.q->memset(p, 0, n3 * sizeof(float));
    }
    if (need_fire) st.q->memset(bfuel.ptr, 0, n3 * sizeof(float));

    float *u = bu.ptr, *v = bv.ptr, *w = bw.ptr, *u2 = bu2.ptr, *v2 = bv2.ptr, *w2 = bw2.ptr;
    float *dens = bdens.ptr, *temp = btemp.ptr, *fuel = bfuel.ptr, *tmp = btmp.ptr;
    float *div = bdiv.ptr, *p0 = bp0.ptr, *p1 = bp1.ptr;
    const AngeloSmokeDesc desc = *d;

    auto project = [&](int iters) {
      st.q->parallel_for(sycl::range<3>(size_t(n), size_t(n), size_t(n)), [=](sycl::id<3> id) {
        int z = int(id[0]), y = int(id[1]), x = int(id[2]);
        int i = idx3(x, y, z, n);
        p0[i] = 0.0f;
        if (x == 0 || x == n - 1 || y == 0 || y == n - 1 || z == 0 || z == n - 1) { div[i] = 0.0f; return; }
        div[i] = -0.5f * cell * ((u[idx3(x + 1, y, z, n)] - u[idx3(x - 1, y, z, n)]) +
                                 (v[idx3(x, y + 1, z, n)] - v[idx3(x, y - 1, z, n)]) +
                                 (w[idx3(x, y, z + 1, n)] - w[idx3(x, y, z - 1, n)]));
      });
      for (int it = 0; it < iters; ++it) {
        st.q->parallel_for(sycl::range<3>(size_t(n), size_t(n), size_t(n)), [=](sycl::id<3> id) {
          int z = int(id[0]), y = int(id[1]), x = int(id[2]);
          int i = idx3(x, y, z, n);
          if (x == 0 || x == n - 1 || y == 0 || y == n - 1 || z == 0 || z == n - 1) { p1[i] = 0.0f; return; }
          p1[i] = (div[i] + p0[idx3(x + 1, y, z, n)] + p0[idx3(x - 1, y, z, n)] +
                   p0[idx3(x, y + 1, z, n)] + p0[idx3(x, y - 1, z, n)] +
                   p0[idx3(x, y, z + 1, n)] + p0[idx3(x, y, z - 1, n)]) * (1.0f / 6.0f);
        });
        std::swap(p0, p1);
      }
      st.q->parallel_for(sycl::range<3>(size_t(n), size_t(n), size_t(n)), [=](sycl::id<3> id) {
        int z = int(id[0]), y = int(id[1]), x = int(id[2]);
        int i = idx3(x, y, z, n);
        if (x == 0 || x == n - 1 || y == 0 || y == n - 1 || z == 0 || z == n - 1) { u[i] = v[i] = w[i] = 0.0f; return; }
        u[i] -= inv_2c * (p0[idx3(x + 1, y, z, n)] - p0[idx3(x - 1, y, z, n)]);
        v[i] -= inv_2c * (p0[idx3(x, y + 1, z, n)] - p0[idx3(x, y - 1, z, n)]);
        w[i] -= inv_2c * (p0[idx3(x, y, z + 1, n)] - p0[idx3(x, y, z - 1, n)]);
      });
    };

    auto advect = [&](float *src, float *dst, float decay) {
      float inv_c = desc.dt / sycl::max(1e-6f, cell);
      float fmax = float(n - 1);
      st.q->parallel_for(sycl::range<3>(size_t(n), size_t(n), size_t(n)), [=](sycl::id<3> id) {
        int z = int(id[0]), y = int(id[1]), x = int(id[2]);
        int i = idx3(x, y, z, n);
        float sx = sycl::clamp(float(x) - inv_c * u[i], 0.0f, fmax);
        float sy = sycl::clamp(float(y) - inv_c * v[i], 0.0f, fmax);
        float sz = sycl::clamp(float(z) - inv_c * w[i], 0.0f, fmax);
        int x0 = sycl::min(int(sx), sycl::max(0, n - 2)), x1 = sycl::min(x0 + 1, n - 1);
        int y0 = sycl::min(int(sy), sycl::max(0, n - 2)), y1 = sycl::min(y0 + 1, n - 1);
        int z0 = sycl::min(int(sz), sycl::max(0, n - 2)), z1 = sycl::min(z0 + 1, n - 1);
        float tx = sx - float(x0), ty = sy - float(y0), tz = sz - float(z0);
        float c00 = src[idx3(x0, y0, z0, n)] * (1.0f - tx) + src[idx3(x1, y0, z0, n)] * tx;
        float c10 = src[idx3(x0, y1, z0, n)] * (1.0f - tx) + src[idx3(x1, y1, z0, n)] * tx;
        float c01 = src[idx3(x0, y0, z1, n)] * (1.0f - tx) + src[idx3(x1, y0, z1, n)] * tx;
        float c11 = src[idx3(x0, y1, z1, n)] * (1.0f - tx) + src[idx3(x1, y1, z1, n)] * tx;
        dst[i] = ((c00 * (1.0f - ty) + c10 * ty) * (1.0f - tz) + (c01 * (1.0f - ty) + c11 * ty) * tz) * decay;
      });
    };

    for (int f = 0; f < d->frames; ++f) {
      float inj = (!d->is_fire || f < std::max(4, d->frames / 2)) ? 1.0f : 0.25f;
      st.q->parallel_for(sycl::range<3>(size_t(n), size_t(n), size_t(n)), [=](sycl::id<3> id) {
        int z = int(id[0]), y = int(id[1]), x = int(id[2]);
        int i = idx3(x, y, z, n);
        float xx = -0.5f * desc.domain_size_m + (float(x) + 0.5f) * cell;
        float yy = -0.5f * desc.domain_size_m + (float(y) + 0.5f) * cell;
        float zz = (float(z) + 0.5f) * cell;
        float dx = xx - desc.emitter_pos[0], dy = yy - desc.emitter_pos[1], dz = zz - desc.emitter_pos[2];
        float dd = dens[i], tt = temp[i], fl = need_fire ? fuel[i] : 0.0f;
        if (dx * dx + dy * dy + dz * dz <= er2) {
          dd = sycl::clamp(dd + 0.65f * inj, 0.0f, 2.0f);
          tt = sycl::clamp(tt + (need_fire ? 1.8f : 0.9f) * inj, 0.0f, 4.0f);
          if (need_fire) fl = sycl::clamp(fl + desc.fuel_rate * 0.4f * inj, 0.0f, 2.0f);
        }
        if (need_fire) {
          float burn = sycl::min(fl, tt > 0.2f ? 0.35f : 0.0f);
          fl -= burn; tt += burn * 2.2f; dd += burn * 0.35f;
          u[i] += dx * burn * 1.4f; v[i] += dy * burn * 1.4f; w[i] += dz * burn * 1.4f;
          fuel[i] = fl;
        }
        w[i] += desc.dt * (desc.buoyancy * tt - 0.35f * dd);
        dens[i] = dd; temp[i] = tt;
      });
      project(std::max(1, d->jacobi_iters_a));
      advect(u, u2, 1.0f); advect(v, v2, 1.0f); advect(w, w2, 1.0f);
      std::swap(u, u2); std::swap(v, v2); std::swap(w, w2);
      project(std::max(1, d->jacobi_iters_b));
      advect(dens, tmp, dec_d); std::swap(dens, tmp);
      advect(temp, tmp, dec_t); std::swap(temp, tmp);
      if (need_fire) { advect(fuel, tmp, dec_f); std::swap(fuel, tmp); }
    }
    st.q->memcpy(out_dens, dens, n3 * sizeof(float));
    st.q->memcpy(out_temp, temp, n3 * sizeof(float));
    st.q->wait();
    if (out_max_div) *out_max_div = 0.0f;
    return ANGELO_GPUSIM_BACKEND_ONEAPI;
  }
  catch (...) {
    return -32;
  }
}

static int32_t oneapi_erosion(const AngeloErosionDesc *d, float *inout_h, float *out_flow,
                              float *out_cliff, float *out_sed)
{
  OneApiState &st = get_oneapi();
  if (!st.ready || !st.q) return -30;
  std::lock_guard<std::mutex> lk(st.mtx);
  try {
    const int n = d->grid_res;
    const size_t n2 = size_t(n) * size_t(n);
    const float cell = std::max(1e-4f, d->cell_m), inv_c = 1.0f / cell;
    const float talus = std::tan(std::clamp(d->talus_angle_deg, 5.0f, 80.0f) * (kPi / 180.0f)) * cell;
    const float evap_m = std::max(0.0f, 1.0f - d->evaporation * d->dt);
    ScopedUsm<float> bh(st, n2), bh2(st, n2), bw(st, n2), bs(st, n2), bs2(st, n2), bfl(st, n2), bcl(st, n2);
    ScopedUsm<float> bfL(st, n2), bfR(st, n2), bfU(st, n2), bfD(st, n2), bvx(st, n2), bvy(st, n2), bw2(st, n2);
    st.q->memcpy(bh.ptr, inout_h, n2 * sizeof(float));
    for (float *p : {bw.ptr, bw2.ptr, bs.ptr, bs2.ptr, bfl.ptr, bcl.ptr, bfL.ptr, bfR.ptr, bfU.ptr, bfD.ptr, bvx.ptr, bvy.ptr})
      st.q->memset(p, 0, n2 * sizeof(float));
    float *h = bh.ptr, *h2 = bh2.ptr, *w = bw.ptr, *w2 = bw2.ptr, *sed = bs.ptr, *sed2 = bs2.ptr;
    float *flow = bfl.ptr, *cliff = bcl.ptr, *fL = bfL.ptr, *fR = bfR.ptr, *fU = bfU.ptr, *fD = bfD.ptr;
    float *vx = bvx.ptr, *vy = bvy.ptr;
    const AngeloErosionDesc desc = *d;
    for (int stp = 0; stp < d->hydraulic_steps; ++stp) {
      /* Pass 1: uniform rain into double-buffered water grid w2 (zero neighbor races). */
      st.q->parallel_for(sycl::range<2>(size_t(n), size_t(n)), [=](sycl::id<2> id) {
        int i = int(id[0]) * n + int(id[1]);
        w2[i] = w[i] + desc.rain_rate * desc.dt;
      });
      /* Pass 2: compute outflow fluxes from immutable (h, w2). */
      st.q->parallel_for(sycl::range<2>(size_t(n), size_t(n)), [=](sycl::id<2> id) {
        int y = int(id[0]), x = int(id[1]), i = y * n + x;
        float wi = w2[i];
        float tot = h[i] + wi;
        float fl = (x > 0) ? sycl::max(0.0f, fL[i] + desc.dt * 9.81f * (tot - (h[i - 1] + w2[i - 1])) * inv_c) : 0.0f;
        float fr = (x + 1 < n) ? sycl::max(0.0f, fR[i] + desc.dt * 9.81f * (tot - (h[i + 1] + w2[i + 1])) * inv_c) : 0.0f;
        float fu = (y > 0) ? sycl::max(0.0f, fU[i] + desc.dt * 9.81f * (tot - (h[i - n] + w2[i - n])) * inv_c) : 0.0f;
        float fd = (y + 1 < n) ? sycl::max(0.0f, fD[i] + desc.dt * 9.81f * (tot - (h[i + n] + w2[i + n])) * inv_c) : 0.0f;
        float sum = fl + fr + fu + fd;
        float k = (sum > 1e-6f) ? sycl::min(1.0f, (wi * cell * cell) / (sum * desc.dt)) : 1.0f;
        fL[i] = fl * k; fR[i] = fr * k; fU[i] = fu * k; fD[i] = fd * k;
      });
      /* Pass 3: water update, slope erosion/deposition into double-buffered (h2, sed2, w). */
      st.q->parallel_for(sycl::range<2>(size_t(n), size_t(n)), [=](sycl::id<2> id) {
        int y = int(id[0]), x = int(id[1]), i = y * n + x;
        float inL = (x > 0) ? fR[i - 1] : 0.0f, inR = (x + 1 < n) ? fL[i + 1] : 0.0f;
        float inU = (y > 0) ? fD[i - n] : 0.0f, inD = (y + 1 < n) ? fU[i + n] : 0.0f;
        float dw = desc.dt * ((inL + inR + inU + inD) - (fL[i] + fR[i] + fU[i] + fD[i])) / (cell * cell);
        float wnew = sycl::max(0.0f, w2[i] + dw);
        float vxi = 0.5f * ((inL - fL[i]) + (fR[i] - inR)) / (cell * sycl::max(0.01f, 0.5f * (w2[i] + wnew)));
        float vyi = 0.5f * ((inU - fU[i]) + (fD[i] - inD)) / (cell * sycl::max(0.01f, 0.5f * (w2[i] + wnew)));
        vx[i] = vxi; vy[i] = vyi;
        float spd = sycl::sqrt(vxi * vxi + vyi * vyi);
        flow[i] += spd * wnew;
        float gx = ((x + 1 < n ? h[i + 1] : h[i]) - (x > 0 ? h[i - 1] : h[i])) * 0.5f * inv_c;
        float gy = ((y + 1 < n ? h[i + n] : h[i]) - (y > 0 ? h[i - n] : h[i])) * 0.5f * inv_c;
        float slope = sycl::max(0.02f, sycl::sqrt(gx * gx + gy * gy));
        float cap = desc.kc * slope * spd;
        float hi = h[i], si = sed[i];
        if (cap > si) {
          float dh = sycl::min(0.25f * cell, desc.ks * (cap - si));
          hi -= dh; si += dh;
        } else {
          float dh = desc.kd * (si - cap);
          hi += dh; si -= dh;
        }
        h2[i] = hi;
        sed2[i] = sycl::max(0.0f, si);
        w[i] = wnew * evap_m;
      });
      std::swap(h, h2);
      /* Pass 4: semi-Lagrangian sediment transport from sed2 -> sed. */
      st.q->parallel_for(sycl::range<2>(size_t(n), size_t(n)), [=](sycl::id<2> id) {
        int y = int(id[0]), x = int(id[1]), i = y * n + x;
        float sx = sycl::clamp(float(x) - vx[i] * desc.dt * inv_c, 0.0f, float(n - 1));
        float sy = sycl::clamp(float(y) - vy[i] * desc.dt * inv_c, 0.0f, float(n - 1));
        int x0 = int(sycl::floor(sx)), y0 = int(sycl::floor(sy));
        int x1 = sycl::min(n - 1, x0 + 1), y1 = sycl::min(n - 1, y0 + 1);
        float tx = sx - float(x0), ty = sy - float(y0);
        float c0 = sed2[y0 * n + x0] * (1.0f - tx) + sed2[y0 * n + x1] * tx;
        float c1 = sed2[y1 * n + x0] * (1.0f - tx) + sed2[y1 * n + x1] * tx;
        sed[i] = c0 * (1.0f - ty) + c1 * ty;
      });
    }
    for (int stp = 0; stp < d->thermal_steps; ++stp) {
      st.q->parallel_for(sycl::range<2>(size_t(n), size_t(n)), [=](sycl::id<2> id) {
        int y = int(id[0]), x = int(id[1]), i = y * n + x;
        float hi = h[i], dh = 0.0f;
        const int ox[4] = {-1, 1, 0, 0}, oy[4] = {0, 0, -1, 1};
        for (int k = 0; k < 4; ++k) {
          int nx = x + ox[k], ny = y + oy[k];
          if (nx < 0 || nx >= n || ny < 0 || ny >= n) continue;
          float diff = hi - h[ny * n + nx];
          if (diff > talus) dh -= 0.125f * (diff - talus);
          else if (-diff > talus) dh += 0.125f * (-diff - talus);
        }
        h2[i] = hi + dh;
      });
      std::swap(h, h2);
    }
    st.q->parallel_for(sycl::range<2>(size_t(n), size_t(n)), [=](sycl::id<2> id) {
      int y = int(id[0]), x = int(id[1]), i = y * n + x;
      float gx = ((x + 1 < n ? h[i + 1] : h[i]) - (x > 0 ? h[i - 1] : h[i])) * 0.5f * inv_c;
      float gy = ((y + 1 < n ? h[i + n] : h[i]) - (y > 0 ? h[i - n] : h[i])) * 0.5f * inv_c;
      cliff[i] = sycl::clamp(sycl::sqrt(gx * gx + gy * gy) / sycl::max(0.05f, talus * inv_c), 0.0f, 1.0f);
    });
    st.q->memcpy(inout_h, h, n2 * sizeof(float));
    st.q->memcpy(out_flow, flow, n2 * sizeof(float));
    st.q->memcpy(out_cliff, cliff, n2 * sizeof(float));
    st.q->memcpy(out_sed, sed, n2 * sizeof(float));
    st.q->wait();
    return ANGELO_GPUSIM_BACKEND_ONEAPI;
  }
  catch (...) {
    return -32;
  }
}

static int32_t oneapi_proctex(const AngeloProcTexDesc *d, float *out_alb, float *out_h,
                              float *out_rgh, float *out_nrm)
{
  OneApiState &st = get_oneapi();
  if (!st.ready || !st.q) return -30;
  std::lock_guard<std::mutex> lk(st.mtx);
  try {
    const int res = d->resolution;
    const size_t n2 = size_t(res) * size_t(res);
    ScopedUsm<float> balb(st, n2 * 3), bh(st, n2), brgh(st, n2), bnrm(st, n2 * 3);
    float *alb = balb.ptr, *h = bh.ptr, *rgh = brgh.ptr, *nrm = bnrm.ptr;
    const int pat = d->pattern_id;
    const float sc = d->scale, det = d->detail;
    const float ph1 = float(d->seed) * 0.37f, ph2 = float(d->seed) * 1.13f;
    const uint32_t seed = uint32_t(d->seed);
    st.q->parallel_for(sycl::range<2>(size_t(res), size_t(res)), [=](sycl::id<2> id) {
      int y = int(id[0]), x = int(id[1]), i = y * res + x;
      float u = float(x) / float(res), v = float(y) / float(res);
      auto tn = [&](float freq, float ph) {
        float a = u * 2.0f * kPi * freq, b = v * 2.0f * kPi * freq;
        return 0.5f + 0.25f * sycl::sin(a + ph) * sycl::cos(b - ph) + 0.25f * sycl::cos(a * 2.0f - b + ph * 1.7f);
      };
      float n1 = tn(sycl::max(1.0f, sycl::round(sc)), ph1);
      float n2v = tn(sycl::max(2.0f, sycl::round(sc * 2.0f)), ph2);
      float hv = 0.5f, ar = 0.5f, ag = 0.5f, ab = 0.5f;
      if (pat == 0) {
        float rows = sycl::max(2.0f, sycl::round(sc)), cols = sycl::max(2.0f, sycl::round(sc * 0.5f));
        float ub = sycl::fmod(u * cols + 0.5f * sycl::floor(v * rows), 1.0f), vb = sycl::fmod(v * rows, 1.0f);
        float m = sycl::clamp(sycl::min(sycl::min(ub, 1.0f - ub), sycl::min(vb, 1.0f - vb)) / 0.08f, 0.0f, 1.0f);
        hv = sycl::clamp(0.15f + 0.78f * m + 0.07f * det * n2v, 0.0f, 1.0f);
        ar = 0.22f + 0.45f * m; ag = 0.20f + 0.14f * m; ab = 0.19f + 0.08f * m;
      } else if (pat == 1) {
        float k = sycl::max(2.0f, sycl::round(sc * 2.0f));
        float wp = 0.5f + 0.5f * sycl::sin(u * 2.0f * kPi * k), wf = 0.5f + 0.5f * sycl::sin(v * 2.0f * kPi * k);
        float chk = float((int(sycl::floor(u * k)) + int(sycl::floor(v * k))) & 1);
        hv = sycl::clamp(chk * wp + (1.0f - chk) * wf, 0.0f, 1.0f);
        ar = 0.22f + 0.25f * hv; ag = 0.30f + 0.25f * hv; ab = 0.48f + 0.22f * hv;
      } else if (pat == 2) {
        hv = sycl::clamp(0.3f + 0.6f * (0.5f + 0.5f * sycl::sin((u * sycl::round(sc) + 0.18f * n1) * 2.0f * kPi)) + 0.1f * det * n2v, 0.0f, 1.0f);
        ar = 0.32f + 0.34f * hv; ag = 0.19f + 0.20f * hv; ab = 0.10f + 0.10f * hv;
      } else if (pat == 3) {
        float k = sycl::max(2.0f, sycl::round(sc));
        float gx = u * k, gy = v * k;
        float gxs = sycl::fmod(gx + 0.5f * sycl::floor(gy), 1.0f) - 0.5f, gys = sycl::fmod(gy, 1.0f) - 0.5f;
        hv = sycl::clamp(1.0f - sycl::sqrt(gxs * gxs + gys * gys) * 2.1f + 0.08f * det * n2v, 0.0f, 1.0f);
        ar = 0.16f + 0.22f * hv; ag = 0.42f + 0.30f * hv; ab = 0.48f + 0.28f * hv;
      } else if (pat == 4) {
        int cells = sycl::max(2, int(sycl::round(sc)));
        float gx = u * float(cells), gy = v * float(cells);
        int cx = int(sycl::floor(gx)), cy = int(sycl::floor(gy));
        float d1 = 1e9f, d2 = 1e9f;
        for (int oy = -1; oy <= 1; ++oy)
          for (int ox = -1; ox <= 1; ++ox) {
            int nx = ((cx + ox) % cells + cells) % cells, ny = ((cy + oy) % cells + cells) % cells;
            float px = float(cx + ox) + oa_h2f(nx, ny, seed), py = float(cy + oy) + oa_h2f(nx, ny, seed + 19937u);
            float dist = sycl::sqrt((gx - px) * (gx - px) + (gy - py) * (gy - py));
            if (dist < d1) { d2 = d1; d1 = dist; } else if (dist < d2) { d2 = dist; }
          }
        hv = sycl::clamp(0.12f + 0.72f * sycl::clamp((d2 - d1) / 0.14f, 0.0f, 1.0f) * (0.55f + 0.45f * sycl::clamp(1.0f - d1 * 1.15f, 0.0f, 1.0f)) + 0.10f * det * n2v, 0.0f, 1.0f);
        ar = 0.30f + 0.28f * hv; ag = 0.29f + 0.26f * hv; ab = 0.27f + 0.24f * hv;
      } else {
        hv = sycl::clamp(0.65f * n1 + 0.35f * det * n2v, 0.0f, 1.0f);
        ar = 0.35f + 0.28f * hv; ag = 0.34f + 0.27f * hv; ab = 0.33f + 0.25f * hv;
      }
      h[i] = hv; rgh[i] = sycl::clamp(0.85f - 0.55f * hv, 0.12f, 0.95f);
      alb[i * 3 + 0] = ar; alb[i * 3 + 1] = ag; alb[i * 3 + 2] = ab;
    });
    st.q->parallel_for(sycl::range<2>(size_t(res), size_t(res)), [=](sycl::id<2> id) {
      int y = int(id[0]), x = int(id[1]), i = y * res + x;
      int xp = (x + 1) % res, xm = (x + res - 1) % res, yp = (y + 1) % res, ym = (y + res - 1) % res;
      float dhx = (h[y * res + xp] - h[y * res + xm]) * 2.4f;
      float dhy = (h[yp * res + x] - h[ym * res + x]) * 2.4f;
      float il = sycl::rsqrt(dhx * dhx + dhy * dhy + 1.0f);
      nrm[i * 3 + 0] = 0.5f * (-dhx * il) + 0.5f;
      nrm[i * 3 + 1] = 0.5f * (-dhy * il) + 0.5f;
      nrm[i * 3 + 2] = 0.5f * il + 0.5f;
    });
    st.q->memcpy(out_alb, alb, n2 * 3 * sizeof(float));
    st.q->memcpy(out_h, h, n2 * sizeof(float));
    st.q->memcpy(out_rgh, rgh, n2 * sizeof(float));
    st.q->memcpy(out_nrm, nrm, n2 * 3 * sizeof(float));
    st.q->wait();
    return ANGELO_GPUSIM_BACKEND_ONEAPI;
  }
  catch (...) {
    return -32;
  }
}

static int32_t oneapi_geodesic_voxel(const AngeloGeodesicVoxelDesc *d, const uint8_t *solid_mask,
                                     const int32_t *bone_seed_voxels, const int32_t *bone_seed_offsets,
                                     const float *vert_pos, float *out_weights)
{
  OneApiState &st = get_oneapi();
  if (!st.ready || !st.q) return -30;
  std::lock_guard<std::mutex> lk(st.mtx);
  try {
    const int n = d->grid_res, n2 = n * n, n3 = n2 * n, nb = d->num_bones, nv = d->num_verts;
    const float inv_vs = 1.0f / std::max(1e-6f, d->voxel_size), vs = d->voxel_size;
    std::vector<int32_t> vert_vox(size_t(nv), 0);
    for (int v = 0; v < nv; ++v) {
      int gx = int(std::clamp((vert_pos[v * 3] - d->domain_min[0]) * inv_vs, 0.0f, float(n - 1)));
      int gy = int(std::clamp((vert_pos[v * 3 + 1] - d->domain_min[1]) * inv_vs, 0.0f, float(n - 1)));
      int gz = int(std::clamp((vert_pos[v * 3 + 2] - d->domain_min[2]) * inv_vs, 0.0f, float(n - 1)));
      vert_vox[v] = gz * n2 + gy * n + gx;
    }
    ScopedUsm<uint8_t> bsol(st, size_t(n3));
    ScopedUsm<float> bd0(st, size_t(n3)), bd1(st, size_t(n3));
    ScopedUsm<uint32_t> bchg(st, 1);
    st.q->memcpy(bsol.ptr, solid_mask, size_t(n3));
    uint8_t *sol = bsol.ptr;
    uint32_t *chg = bchg.ptr;
    std::vector<float> hdist(static_cast<size_t>(n3)), raw_w(size_t(nv) * size_t(nb), 0.0f);
    const float pwr = std::clamp(d->falloff, 0.5f, 8.0f);
    const int max_waves = std::min(n * 3, 256);
    for (int b = 0; b < nb; ++b) {
      std::fill(hdist.begin(), hdist.end(), 1e20f);
      int s0 = std::max(0, std::min(d->num_seeds, bone_seed_offsets[b]));
      int s1 = std::max(s0, std::min(d->num_seeds, bone_seed_offsets[b + 1]));
      for (int s = s0; s < s1; ++s) {
        int vi = bone_seed_voxels[s];
        if (vi >= 0 && vi < n3) hdist[vi] = 0.0f;
      }
      st.q->memcpy(bd0.ptr, hdist.data(), size_t(n3) * sizeof(float));
      float *cur = bd0.ptr, *nxt = bd1.ptr;
      for (int w = 0; w < max_waves; w += 12) {
        st.q->memset(chg, 0, sizeof(uint32_t));
        for (int k = 0; k < std::min(12, max_waves - w); ++k) {
          st.q->parallel_for(sycl::range<3>(size_t(n), size_t(n), size_t(n)), [=](sycl::id<3> id) {
            int z = int(id[0]), y = int(id[1]), x = int(id[2]);
            int idx = idx3(x, y, z, n);
            float best = cur[idx], orig = best;
            if (!sol[idx]) { nxt[idx] = best; return; }
            for (int dz = -1; dz <= 1; ++dz) {
              int nz = z + dz; if (nz < 0 || nz >= n) continue;
              for (int dy = -1; dy <= 1; ++dy) {
                int ny = y + dy; if (ny < 0 || ny >= n) continue;
                for (int dx = -1; dx <= 1; ++dx) {
                  if (!dx && !dy && !dz) continue;
                  int nx = x + dx; if (nx < 0 || nx >= n) continue;
                  int nidx = idx3(nx, ny, nz, n);
                  if (!sol[nidx]) continue;
                  int manh = sycl::abs(dx) + sycl::abs(dy) + sycl::abs(dz);
                  if (manh > 1) {
                    bool br = (dx && sol[idx3(nx, y, z, n)]) || (dy && sol[idx3(x, ny, z, n)]) || (dz && sol[idx3(x, y, nz, n)]);
                    if (!br) continue;
                  }
                  float step = (manh == 1) ? vs : ((manh == 2) ? (vs * 1.41421356f) : (vs * 1.73205081f));
                  float cand = cur[nidx] + step;
                  if (cand < best) best = cand;
                }
              }
            }
            nxt[idx] = best;
            if (best + 1e-6f < orig) {
              sycl::atomic_ref<uint32_t, sycl::memory_order::relaxed, sycl::memory_scope::device> a(*chg);
              if (a.load() == 0u) a.store(1u);
            }
          });
          std::swap(cur, nxt);
        }
        uint32_t hchg = 0;
        st.q->memcpy(&hchg, chg, sizeof(uint32_t)).wait();
        if (hchg == 0u) break;
      }
      st.q->memcpy(hdist.data(), cur, size_t(n3) * sizeof(float)).wait();
      for (int v = 0; v < nv; ++v) {
        float gd = hdist[vert_vox[v]];
        raw_w[size_t(v) * size_t(nb) + size_t(b)] = (gd < 1e10f) ? (1.0f / std::pow(gd + vs * 0.25f, pwr)) : 0.0f;
      }
    }
    for (int v = 0; v < nv; ++v) {
      float s = 0.0f;
      for (int b = 0; b < nb; ++b) s += raw_w[size_t(v) * size_t(nb) + size_t(b)];
      float inv_s = (s > 1e-12f) ? (1.0f / s) : 0.0f;
      for (int b = 0; b < nb; ++b) out_weights[size_t(v) * size_t(nb) + size_t(b)] = raw_w[size_t(v) * size_t(nb) + size_t(b)] * inv_s;
    }
    return ANGELO_GPUSIM_BACKEND_ONEAPI;
  }
  catch (...) {
    return -32;
  }
}

static int32_t oneapi_retopo_smooth(const AngeloRetopoSmoothDesc *d, const int32_t *csr_row_ptr,
                                    const int32_t *csr_nbrs, const int32_t *color_offsets,
                                    const int32_t *color_verts, const float *normals,
                                    const uint8_t *fixed_mask, float *inout_orient, float *inout_pos)
{
  OneApiState &st = get_oneapi();
  if (!st.ready || !st.q) return -30;
  std::lock_guard<std::mutex> lk(st.mtx);
  try {
    const int nv = d->num_verts, ne = csr_row_ptr[nv], ncv = color_offsets[d->num_colors];
    ScopedUsm<int32_t> brow(st, size_t(nv + 1)), bnbr(st, size_t(std::max(1, ne))), bcv(st, size_t(std::max(1, ncv)));
    ScopedUsm<float> bnrm(st, size_t(nv) * 3), bori(st, size_t(nv) * 3), bpos(st, d->mode == 1 ? size_t(nv) * 3 : 4);
    ScopedUsm<uint8_t> bfix(st, size_t(nv));
    st.q->memcpy(brow.ptr, csr_row_ptr, size_t(nv + 1) * sizeof(int32_t));
    if (ne > 0) st.q->memcpy(bnbr.ptr, csr_nbrs, size_t(ne) * sizeof(int32_t));
    if (ncv > 0) st.q->memcpy(bcv.ptr, color_verts, size_t(ncv) * sizeof(int32_t));
    st.q->memcpy(bnrm.ptr, normals, size_t(nv) * 3 * sizeof(float));
    st.q->memcpy(bori.ptr, inout_orient, size_t(nv) * 3 * sizeof(float));
    if (d->mode == 1) st.q->memcpy(bpos.ptr, inout_pos, size_t(nv) * 3 * sizeof(float));
    if (fixed_mask) st.q->memcpy(bfix.ptr, fixed_mask, size_t(nv));
    else st.q->memset(bfix.ptr, 0, size_t(nv));
    int32_t *row = brow.ptr, *nbr = bnbr.ptr, *cv = bcv.ptr;
    float *nrm = bnrm.ptr, *ori = bori.ptr, *pos = bpos.ptr;
    uint8_t *fix = bfix.ptr;
    const float sc = std::max(1e-6f, d->scale), isc = d->inv_scale > 0.0f ? d->inv_scale : (1.0f / sc);
    const float damp = std::clamp(d->damping, 0.1f, 1.0f);
    for (int it = 0; it < d->iterations; ++it) {
      for (int c = 0; c < d->num_colors; ++c) {
        int c0 = color_offsets[c], cnt = color_offsets[c + 1] - c0;
        if (cnt <= 0) continue;
        if (d->mode == 0) {
          st.q->parallel_for(sycl::range<1>(size_t(cnt)), [=](sycl::id<1> tid) {
            int v = cv[c0 + int(tid[0])];
            if (v < 0 || v >= nv || fix[v]) return;
            int r0 = row[v], r1 = row[v + 1]; if (r1 <= r0) return;
            float nx = nrm[v * 3], ny = nrm[v * 3 + 1], nz = nrm[v * 3 + 2];
            float rx = ori[v * 3], ry = ori[v * 3 + 1], rz = ori[v * 3 + 2];
            float ax = rx * (1.0f - damp), ay = ry * (1.0f - damp), az = rz * (1.0f - damp);
            float wn = damp / float(r1 - r0);
            for (int e = r0; e < r1; ++e) {
              int nb = nbr[e];
              float ox = ori[nb * 3], oy = ori[nb * 3 + 1], oz = ori[nb * 3 + 2];
              float dn = ox * nx + oy * ny + oz * nz;
              float c0x = ox - nx * dn, c0y = oy - ny * dn, c0z = oz - nz * dn;
              float l0 = sycl::sqrt(c0x * c0x + c0y * c0y + c0z * c0z);
              if (l0 > 1e-7f) { c0x /= l0; c0y /= l0; c0z /= l0; } else { c0x = rx; c0y = ry; c0z = rz; }
              float c1x = ny * c0z - nz * c0y, c1y = nz * c0x - nx * c0z, c1z = nx * c0y - ny * c0x;
              float d0 = rx * c0x + ry * c0y + rz * c0z, d1 = rx * c1x + ry * c1y + rz * c1z;
              if (sycl::fabs(d0) >= sycl::fabs(d1)) {
                float s = (d0 >= 0.0f) ? wn : -wn; ax += c0x * s; ay += c0y * s; az += c0z * s;
              } else {
                float s = (d1 >= 0.0f) ? wn : -wn; ax += c1x * s; ay += c1y * s; az += c1z * s;
              }
            }
            float dn = ax * nx + ay * ny + az * nz;
            ax -= nx * dn; ay -= ny * dn; az -= nz * dn;
            float len = sycl::sqrt(ax * ax + ay * ay + az * az);
            if (len > 1e-7f) { ori[v * 3] = ax / len; ori[v * 3 + 1] = ay / len; ori[v * 3 + 2] = az / len; }
          });
        } else {
          st.q->parallel_for(sycl::range<1>(size_t(cnt)), [=](sycl::id<1> tid) {
            int v = cv[c0 + int(tid[0])];
            if (v < 0 || v >= nv || fix[v]) return;
            int r0 = row[v], r1 = row[v + 1]; if (r1 <= r0) return;
            float nx = nrm[v * 3], ny = nrm[v * 3 + 1], nz = nrm[v * 3 + 2];
            float ox = ori[v * 3], oy = ori[v * 3 + 1], oz = ori[v * 3 + 2];
            float tx = ny * oz - nz * oy, ty = nz * ox - nx * oz, tz = nx * oy - ny * ox;
            float px = pos[v * 3], py = pos[v * 3 + 1], pz = pos[v * 3 + 2];
            float ax = 0.0f, ay = 0.0f, az = 0.0f;
            for (int e = r0; e < r1; ++e) {
              int nb = nbr[e];
              float pnx = pos[nb * 3], pny = pos[nb * 3 + 1], pnz = pos[nb * 3 + 2];
              float dx = px - pnx, dy = py - pny, dz = pz - pnz;
              float ku = sycl::rint((dx * ox + dy * oy + dz * oz) * isc);
              float kv = sycl::rint((dx * tx + dy * ty + dz * tz) * isc);
              ax += pnx + (ku * ox + kv * tx) * sc;
              ay += pny + (ku * oy + kv * ty) * sc;
              az += pnz + (ku * oz + kv * tz) * sc;
            }
            float inv_u = 1.0f / float(r1 - r0);
            float ddx = (ax * inv_u - px) * damp, ddy = (ay * inv_u - py) * damp, ddz = (az * inv_u - pz) * damp;
            float dn = ddx * nx + ddy * ny + ddz * nz;
            pos[v * 3] = px + ddx - nx * dn; pos[v * 3 + 1] = py + ddy - ny * dn; pos[v * 3 + 2] = pz + ddz - nz * dn;
          });
        }
      }
    }
    if (d->mode == 0) st.q->memcpy(inout_orient, ori, size_t(nv) * 3 * sizeof(float));
    else st.q->memcpy(inout_pos, pos, size_t(nv) * 3 * sizeof(float));
    st.q->wait();
    return ANGELO_GPUSIM_BACKEND_ONEAPI;
  }
  catch (...) {
    return -32;
  }
}

static int32_t oneapi_proc_dag(const AngeloProcDagOpDesc *d, const float *in_a, const float *in_b, float *out_buf)
{
  OneApiState &st = get_oneapi();
  if (!st.ready || !st.q) return -30;
  if ((d->op_kind == ANGELO_PROCDAG_WARP || d->op_kind == ANGELO_PROCDAG_SLOPE_BLUR) && (!in_a || !in_b)) {
    return -2;
  }
  if ((d->op_kind == ANGELO_PROCDAG_LEVELS || d->op_kind == ANGELO_PROCDAG_HISTOGRAM_SCAN ||
       d->op_kind == ANGELO_PROCDAG_HEIGHT_TO_NORMAL || d->op_kind == ANGELO_PROCDAG_HEIGHT_TO_AO) &&
      !in_a)
  {
    return -2;
  }
  std::lock_guard<std::mutex> lk(st.mtx);
  try {
    const int res = d->resolution;
    const size_t n2 = size_t(res) * size_t(res);
    const size_t out_n = (d->op_kind == ANGELO_PROCDAG_HEIGHT_TO_NORMAL) ? (n2 * 3) : n2;
    const bool has_a = (in_a != nullptr), has_b = (in_b != nullptr);
    ScopedUsm<float> ba(st, has_a ? n2 : 4), bb(st, has_b ? n2 : 4), bout(st, out_n);
    if (has_a) st.q->memcpy(ba.ptr, in_a, n2 * sizeof(float));
    else st.q->memset(ba.ptr, 0, 4 * sizeof(float));
    if (has_b) st.q->memcpy(bb.ptr, in_b, n2 * sizeof(float));
    else st.q->memset(bb.ptr, 0, 4 * sizeof(float));
    const float *a = ba.ptr, *b = bb.ptr;
    float *out = bout.ptr;
    const AngeloProcDagOpDesc P = *d;
    const uint32_t seed = uint32_t(P.seed);
    auto sample_wrap = [](const float *img, int r, float su, float sv) -> float {
      float fx = (su - sycl::floor(su)) * float(r), fy = (sv - sycl::floor(sv)) * float(r);
      int x0 = int(sycl::floor(fx)) % r, y0 = int(sycl::floor(fy)) % r;
      if (x0 < 0) x0 += r;
      if (y0 < 0) y0 += r;
      int x1 = (x0 + 1) % r, y1 = (y0 + 1) % r;
      float tx = fx - sycl::floor(fx), ty = fy - sycl::floor(fy);
      float c0 = img[y0 * r + x0] * (1.0f - tx) + img[y0 * r + x1] * tx;
      float c1 = img[y1 * r + x0] * (1.0f - tx) + img[y1 * r + x1] * tx;
      return c0 * (1.0f - ty) + c1 * ty;
    };
    st.q->parallel_for(sycl::range<2>(size_t(res), size_t(res)), [=](sycl::id<2> id) {
      int y = int(id[0]), x = int(id[1]), idx = y * res + x;
      float inv_r = 1.0f / float(res), u = float(x) * inv_r, v = float(y) * inv_r;
      if (P.op_kind == 0) {
        int oct = sycl::clamp(P.octaves, 1, 8);
        float pers = sycl::clamp(P.param0 > 0.0f ? P.param0 : 0.5f, 0.1f, 0.95f);
        float lac = sycl::clamp(P.param1 > 0.0f ? P.param1 : 2.0f, 1.2f, 4.0f);
        int per = sycl::max(2, int(sycl::rint(sycl::max(1.0f, P.scale))));
        float amp = 1.0f, norm = 0.0f, acc = 0.0f;
        for (int o = 0; o < oct; ++o) {
          acc += amp * oa_tnoise(u, v, per, seed + uint32_t(o) * 97u);
          norm += amp; amp *= pers; per = sycl::max(per + 1, int(sycl::rint(float(per) * lac)));
        }
        out[idx] = sycl::clamp(acc / sycl::max(1e-6f, norm), 0.0f, 1.0f);
      } else if (P.op_kind == 1) {
        int cells = sycl::max(2, int(sycl::rint(sycl::max(1.0f, P.scale))));
        float jit = sycl::clamp(P.param3 > 0.0f ? P.param3 : 0.85f, 0.0f, 1.0f);
        float gx = u * float(cells), gy = v * float(cells);
        int cx = int(sycl::floor(gx)), cy = int(sycl::floor(gy));
        float d1 = 1e9f, d2 = 1e9f;
        for (int oy = -1; oy <= 1; ++oy)
          for (int ox = -1; ox <= 1; ++ox) {
            int nx = ((cx + ox) % cells + cells) % cells, ny = ((cy + oy) % cells + cells) % cells;
            float px = float(cx + ox) + 0.5f + (oa_h2f(nx, ny, seed) - 0.5f) * jit;
            float py = float(cy + oy) + 0.5f + (oa_h2f(nx, ny, seed + 19937u) - 0.5f) * jit;
            float dist = sycl::sqrt((gx - px) * (gx - px) + (gy - py) * (gy - py));
            if (dist < d1) { d2 = d1; d1 = dist; } else if (dist < d2) { d2 = dist; }
          }
        out[idx] = sycl::clamp((P.param0 >= 0.5f) ? (d2 - d1) : d1, 0.0f, 1.0f);
      } else if (P.op_kind == 2) {
        int xp = (x + 1) % res, xm = (x + res - 1) % res;
        int yp = (y + 1) % res, ym = (y + res - 1) % res;
        float gx = (b[y * res + xp] - b[y * res + xm]) * 0.5f;
        float gy = (b[yp * res + x] - b[ym * res + x]) * 0.5f;
        out[idx] = sycl::clamp(sample_wrap(a, res, u + gx * P.param0 * 0.1f, v + gy * P.param0 * 0.1f), 0.0f, 1.0f);
      } else if (P.op_kind == 3) {
        float intensity = P.param0 * 0.02f;
        int samples = sycl::clamp(int(sycl::rint(P.param2)), 2, 16);
        float cu = u, cv = v, acc = a[idx];
        for (int s = 1; s < samples; ++s) {
          float fu = cu - sycl::floor(cu), fv = cv - sycl::floor(cv);
          int ix = int(sycl::floor(fu * float(res))) % res;
          int iy = int(sycl::floor(fv * float(res))) % res;
          float gx = (b[iy * res + ((ix + 1) % res)] - b[iy * res + ((ix + res - 1) % res)]) * 0.5f;
          float gy = (b[((iy + 1) % res) * res + ix] - b[((iy + res - 1) % res) * res + ix]) * 0.5f;
          cu += gx * intensity; cv += gy * intensity;
          acc += sample_wrap(a, res, cu, cv);
        }
        out[idx] = sycl::clamp(acc / float(samples), 0.0f, 1.0f);
      } else if (P.op_kind == 4) {
        float t = sycl::clamp((a[idx] - P.param0) / sycl::max(1e-5f, P.param1 - P.param0), 0.0f, 1.0f);
        t = sycl::pow(t, 1.0f / sycl::clamp(P.param2 > 0.0f ? P.param2 : 1.0f, 0.05f, 10.0f));
        out[idx] = sycl::clamp(P.param3 + t * (P.param4 - P.param3), 0.0f, 1.0f);
      } else if (P.op_kind == 5) {
        float hw = sycl::max(1e-4f, (1.0f - sycl::clamp(P.param1, 0.0f, 0.999f)) * 0.5f);
        out[idx] = sycl::clamp((a[idx] - (P.param0 - hw)) / sycl::max(1e-5f, 2.0f * hw), 0.0f, 1.0f);
      } else if (P.op_kind == 6) {
        float av = has_a ? a[idx] : 0.0f, bv = has_b ? b[idx] : 0.0f;
        float f = sycl::clamp(P.param2, 0.0f, 1.0f), rv = bv;
        if (P.blend_mode == 1) rv = av + bv;
        else if (P.blend_mode == 2) rv = av * bv;
        else if (P.blend_mode == 3) rv = 1.0f - (1.0f - av) * (1.0f - bv);
        else if (P.blend_mode == 4) rv = sycl::max(av, bv);
        else if (P.blend_mode == 5) rv = sycl::min(av, bv);
        else if (P.blend_mode == 6) rv = (av < 0.5f) ? (2.0f * av * bv) : (1.0f - 2.0f * (1.0f - av) * (1.0f - bv));
        out[idx] = sycl::clamp(av * (1.0f - f) + rv * f, 0.0f, 1.0f);
      } else if (P.op_kind == 7) {
        float str = (P.param0 > 0.0f) ? P.param0 : 2.4f;
        int xp = (x + 1) % res, xm = (x + res - 1) % res, yp = (y + 1) % res, ym = (y + res - 1) % res;
        float dhx = (a[y * res + xp] - a[y * res + xm]) * str;
        float dhy = (a[yp * res + x] - a[ym * res + x]) * str;
        float il = sycl::rsqrt(dhx * dhx + dhy * dhy + 1.0f);
        out[idx * 3 + 0] = 0.5f * (-dhx * il) + 0.5f;
        out[idx * 3 + 1] = 0.5f * (-dhy * il) + 0.5f;
        out[idx * 3 + 2] = 0.5f * il + 0.5f;
      } else if (P.op_kind == 8) {
        float str = (P.param0 > 0.0f) ? P.param0 : 1.0f;
        int rad = sycl::clamp(int(sycl::rint(P.param1 > 0.0f ? P.param1 : 8.0f)), 1, 32);
        float h0 = a[idx], occ = 0.0f;
        for (int dir = 0; dir < 8; ++dir) {
          float ang = float(dir) * (2.0f * kPi / 8.0f);
          float dx = sycl::cos(ang), dy = sycl::sin(ang), ms = 0.0f;
          for (int step = 1; step <= rad; ++step) {
            int sx = ((x + int(sycl::rint(dx * float(step)))) % res + res) % res;
            int sy = ((y + int(sycl::rint(dy * float(step)))) % res + res) % res;
            float sl = (a[sy * res + sx] - h0) / (float(step) * inv_r * 8.0f + 1e-4f);
            if (sl > ms) ms = sl;
          }
          occ += ms * sycl::rsqrt(1.0f + ms * ms);
        }
        out[idx] = sycl::clamp(1.0f - (occ * 0.125f) * str, 0.0f, 1.0f);
      } else {
        out[idx] = a[idx];
      }
    });
    st.q->memcpy(out_buf, out, out_n * sizeof(float)).wait();
    return ANGELO_GPUSIM_BACKEND_ONEAPI;
  }
  catch (...) {
    return -32;
  }
}

static int32_t oneapi_liquid(const AngeloLiquidDesc * /*d*/, float * /*inout_pos*/, float * /*inout_vel*/,
                             const float * /*tris*/, int32_t /*ntris*/, int32_t * /*out_hits*/)
{
  /* Full PBF density + mesh-collider parity is not yet ported to SYCL; return -1 so dispatcher
   * cleanly falls back to the full-physics multi-threaded CPU solver instead of skipping collisions. */
  return -1;
}

static int32_t oneapi_xpbd_strands(const AngeloXpbdStrandsDesc *d, float *inout_pos, float *inout_vel,
                                   const float *rest_lens, const float *spheres, int32_t nsph)
{
  OneApiState &st = get_oneapi();
  if (!st.ready || !st.q) return -30;
  std::lock_guard<std::mutex> lk(st.mtx);
  try {
    const int ns = d->num_strands, np = d->pts_per_strand;
    const size_t cnt3 = size_t(ns) * size_t(np) * 3;
    const size_t cntr = size_t(ns) * size_t(np - 1);
    ScopedUsm<float> bpos(st, cnt3), bvel(st, cnt3), bold(st, cnt3), brl(st, cntr);
    ScopedUsm<float> bsph(st, size_t(std::max(1, nsph)) * 4);
    st.q->memcpy(bpos.ptr, inout_pos, cnt3 * sizeof(float));
    st.q->memcpy(bvel.ptr, inout_vel, cnt3 * sizeof(float));
    st.q->memcpy(brl.ptr, rest_lens, cntr * sizeof(float));
    if (spheres && nsph > 0) st.q->memcpy(bsph.ptr, spheres, size_t(nsph) * 4 * sizeof(float));
    float *pos = bpos.ptr, *vel = bvel.ptr, *old_pos = bold.ptr, *rl = brl.ptr, *sph = bsph.ptr;
    const float sdt = d->dt / float(d->substeps), inv_dt = 1.0f / std::max(1e-6f, sdt);
    const float damp = std::exp(-std::max(0.0f, d->damping) * sdt);
    const float as = d->compliance_stretch / (sdt * sdt), ab = d->compliance_bend / (sdt * sdt);
    const int iters = d->iters, nsc = (spheres && nsph > 0) ? nsph : 0;
    const float fz = d->floor_z, gx = d->gravity[0] + d->wind[0], gy = d->gravity[1] + d->wind[1], gz = d->gravity[2] + d->wind[2];
    for (int s = 0; s < d->frames * d->substeps; ++s) {
      st.q->parallel_for(sycl::range<1>(size_t(ns)), [=](sycl::id<1> id) {
        int si = int(id[0]), base = si * np * 3, rbase = si * (np - 1);
        for (int i = 0; i < np; ++i) {
          int ii = base + i * 3;
          old_pos[ii] = pos[ii]; old_pos[ii + 1] = pos[ii + 1]; old_pos[ii + 2] = pos[ii + 2];
          if (i > 0) {
            pos[ii] += (vel[ii] + gx * sdt) * damp * sdt;
            pos[ii + 1] += (vel[ii + 1] + gy * sdt) * damp * sdt;
            pos[ii + 2] += (vel[ii + 2] + gz * sdt) * damp * sdt;
          }
        }
        for (int it = 0; it < iters; ++it) {
          for (int i = 0; i < np - 1; ++i) {
            float w0 = (i == 0) ? 0.0f : 1.0f;
            int i0 = base + i * 3, i1 = base + (i + 1) * 3;
            float dx = pos[i1] - pos[i0], dy = pos[i1 + 1] - pos[i0 + 1], dz = pos[i1 + 2] - pos[i0 + 2];
            float len = sycl::sqrt(dx * dx + dy * dy + dz * dz);
            if (len > 1e-6f) {
              float err = (len - rl[rbase + i]) / ((w0 + 1.0f + as) * len);
              pos[i0] += w0 * err * dx; pos[i0 + 1] += w0 * err * dy; pos[i0 + 2] += w0 * err * dz;
              pos[i1] -= err * dx; pos[i1 + 1] -= err * dy; pos[i1 + 2] -= err * dz;
            }
          }
          for (int i = 0; i < np - 2; ++i) {
            float w0 = (i == 0) ? 0.0f : 1.0f;
            int i0 = base + i * 3, i2 = base + (i + 2) * 3;
            float rest2 = rl[rbase + i] + rl[rbase + i + 1];
            float dx = pos[i2] - pos[i0], dy = pos[i2 + 1] - pos[i0 + 1], dz = pos[i2 + 2] - pos[i0 + 2];
            float len = sycl::sqrt(dx * dx + dy * dy + dz * dz);
            if (len > 1e-6f && len < rest2) {
              float err = (len - rest2) / ((w0 + 1.0f + ab) * len);
              pos[i0] += w0 * err * dx; pos[i0 + 1] += w0 * err * dy; pos[i0 + 2] += w0 * err * dz;
              pos[i2] -= err * dx; pos[i2 + 1] -= err * dy; pos[i2 + 2] -= err * dz;
            }
          }
          for (int i = 1; i < np; ++i) {
            int ii = base + i * 3;
            if (pos[ii + 2] < fz) pos[ii + 2] = fz;
            for (int k = 0; k < nsc; ++k) {
              float cx = sph[k * 4], cy = sph[k * 4 + 1], cz = sph[k * 4 + 2], cr = sph[k * 4 + 3];
              float rx = pos[ii] - cx, ry = pos[ii + 1] - cy, rz = pos[ii + 2] - cz;
              float dist = sycl::sqrt(rx * rx + ry * ry + rz * rz);
              if (dist < cr && dist > 1e-6f) {
                float sc = cr / dist;
                pos[ii] = cx + rx * sc; pos[ii + 1] = cy + ry * sc; pos[ii + 2] = cz + rz * sc;
              }
            }
          }
        }
        for (int i = 1; i < np; ++i) {
          int ii = base + i * 3;
          vel[ii] = sycl::clamp((pos[ii] - old_pos[ii]) * inv_dt, -25.0f, 25.0f);
          vel[ii + 1] = sycl::clamp((pos[ii + 1] - old_pos[ii + 1]) * inv_dt, -25.0f, 25.0f);
          vel[ii + 2] = sycl::clamp((pos[ii + 2] - old_pos[ii + 2]) * inv_dt, -25.0f, 25.0f);
        }
      });
    }
    st.q->memcpy(inout_pos, pos, cnt3 * sizeof(float));
    st.q->memcpy(inout_vel, vel, cnt3 * sizeof(float));
    st.q->wait();
    return ANGELO_GPUSIM_BACKEND_ONEAPI;
  }
  catch (...) {
    return -32;
  }
}

static int32_t oneapi_crowd_rvo(const AngeloCrowdRvoDesc *d, float *inout_pos, float *inout_vel,
                                const float *goals, const float *obs, float *out_traj, int32_t *out_viol)
{
  OneApiState &st = get_oneapi();
  if (!st.ready || !st.q) return -30;
  std::lock_guard<std::mutex> lk(st.mtx);
  try {
    const int na = d->agent_count, no = (obs && d->obstacle_count > 0) ? d->obstacle_count : 0;
    ScopedUsm<float> bp0(st, size_t(na) * 2), bv0(st, size_t(na) * 2), bp1(st, size_t(na) * 2), bv1(st, size_t(na) * 2);
    ScopedUsm<float> bg(st, size_t(na) * 2), bo(st, size_t(std::max(1, no)) * 3);
    ScopedUsm<float> btr(st, out_traj ? size_t(d->frames) * size_t(na) * 2 : 4);
    ScopedUsm<int32_t> bvc(st, 1);
    st.q->memcpy(bp0.ptr, inout_pos, size_t(na) * 2 * sizeof(float));
    st.q->memcpy(bv0.ptr, inout_vel, size_t(na) * 2 * sizeof(float));
    st.q->memcpy(bg.ptr, goals, size_t(na) * 2 * sizeof(float));
    if (no > 0) st.q->memcpy(bo.ptr, obs, size_t(no) * 3 * sizeof(float));
    st.q->memset(bvc.ptr, 0, sizeof(int32_t));
    float *p0 = bp0.ptr, *v0 = bv0.ptr, *p1 = bp1.ptr, *v1 = bv1.ptr, *g = bg.ptr, *o = bo.ptr, *tr = btr.ptr;
    int32_t *vc = bvc.ptr;
    const AngeloCrowdRvoDesc P = *d;
    const int write_tr = out_traj ? 1 : 0;
    for (int f = 0; f < d->frames; ++f) {
      st.q->parallel_for(sycl::range<1>(size_t(na)), [=](sycl::id<1> id) {
        int i = int(id[0]);
        float px = p0[i * 2], py = p0[i * 2 + 1], vx = v0[i * 2], vy = v0[i * 2 + 1];
        float gx = g[i * 2] - px, gy = g[i * 2 + 1] - py, gd = sycl::sqrt(gx * gx + gy * gy);
        float pvx = (gd > 1e-4f) ? (gx / gd) * sycl::min(P.max_speed, gd / sycl::max(0.05f, P.dt)) : 0.0f;
        float pvy = (gd > 1e-4f) ? (gy / gd) * sycl::min(P.max_speed, gd / sycl::max(0.05f, P.dt)) : 0.0f;
        float avx = pvx, avy = pvy, nd2 = P.neighbor_dist * P.neighbor_dist;
        float r2_min = (2.0f * P.radius) * (2.0f * P.radius), inv_tau = 1.0f / sycl::max(0.05f, P.time_horizon);
        float comb_r = 2.0f * P.radius * 1.12f;
        for (int j = 0; j < na; ++j) {
          if (j == i) continue;
          float rx = p0[j * 2] - px, ry = p0[j * 2 + 1] - py, d2 = rx * rx + ry * ry;
          if (d2 > nd2) continue;
          if (d2 < r2_min * 0.85f && i < j) {
            sycl::atomic_ref<int32_t, sycl::memory_order::relaxed, sycl::memory_scope::device> a(*vc);
            a.fetch_add(1);
          }
          if (d2 < 1e-9f) continue;
          float dist = sycl::sqrt(d2), nx = rx / dist, ny = ry / dist;
          float app = (vx - v0[j * 2]) * nx + (vy - v0[j * 2 + 1]) * ny;
          if (dist < comb_r) { float push = (comb_r - dist) * inv_tau * 1.4f; avx -= nx * push; avy -= ny * push; }
          else if (app > 0.0f) {
            float ttc = (dist - comb_r) / sycl::max(1e-4f, app);
            if (ttc < P.time_horizon) {
              float w = 0.5f * (P.time_horizon - ttc) * inv_tau * P.max_speed;
              avx += (-nx * 0.7f - ny * 0.7f) * w; avy += (-ny * 0.7f + nx * 0.7f) * w;
            }
          }
        }
        for (int k = 0; k < no; ++k) {
          float ox = o[k * 3] - px, oy = o[k * 3 + 1] - py, orad = o[k * 3 + 2] + P.radius * 1.15f;
          float dist = sycl::sqrt(ox * ox + oy * oy);
          if (dist < orad + P.radius && dist > 1e-5f) {
            float nx = ox / dist, ny = oy / dist, push = sycl::max(0.0f, orad + P.radius - dist) * inv_tau * 2.0f;
            avx += (-nx * 0.85f - ny * 0.52f) * push; avy += (-ny * 0.85f + nx * 0.52f) * push;
          }
        }
        float nvx = vx * 0.35f + avx * 0.65f, nvy = vy * 0.35f + avy * 0.65f, sp = sycl::sqrt(nvx * nvx + nvy * nvy);
        if (sp > P.max_speed && sp > 1e-6f) { nvx *= P.max_speed / sp; nvy *= P.max_speed / sp; }
        float npx = px + nvx * P.dt, npy = py + nvy * P.dt;
        v1[i * 2] = nvx; v1[i * 2 + 1] = nvy; p1[i * 2] = npx; p1[i * 2 + 1] = npy;
        if (write_tr) { tr[(f * na + i) * 2] = npx; tr[(f * na + i) * 2 + 1] = npy; }
      });
      std::swap(p0, p1); std::swap(v0, v1);
    }
    st.q->memcpy(inout_pos, p0, size_t(na) * 2 * sizeof(float));
    st.q->memcpy(inout_vel, v0, size_t(na) * 2 * sizeof(float));
    if (out_traj) st.q->memcpy(out_traj, tr, size_t(d->frames) * size_t(na) * 2 * sizeof(float));
    if (out_viol) st.q->memcpy(out_viol, vc, sizeof(int32_t));
    st.q->wait();
    return ANGELO_GPUSIM_BACKEND_ONEAPI;
  }
  catch (...) {
    return -32;
  }
}

static int32_t oneapi_whitewater(const AngeloWhitewaterDesc *d,
                                 const float *liq_pos,
                                 const float *liq_vel,
                                 float *out_ww_pos,
                                 float *out_ww_vel,
                                 int32_t *out_ww_type,
                                 float *out_ww_life,
                                 int32_t *out_ww_count)
{
  OneApiState &st = get_oneapi();
  if (!st.ready || !st.q) return -30;
  std::lock_guard<std::mutex> lk(st.mtx);
  try {
    const int32_t np = d->num_liquid;
    const float h = std::max(0.02f, d->h);
    const float inv_h = 1.0f / h;
    const float h2 = h * h;
    constexpr uint32_t kHS = 16384u;
    std::vector<int32_t> head(kHS, -1), next_p(static_cast<size_t>(np), -1);
    auto safe_cell = [](float v, float ih) -> int32_t {
      if (!std::isfinite(v) || !std::isfinite(ih)) return 0;
      float s = v * ih;
      if (!std::isfinite(s)) return 0;
      return static_cast<int32_t>(std::max(-100000.0f, std::min(100000.0f, std::floor(s))));
    };
    for (int32_t i = 0; i < np; ++i) {
      int32_t cx = safe_cell(liq_pos[i * 3 + 0], inv_h);
      int32_t cy = safe_cell(liq_pos[i * 3 + 1], inv_h);
      int32_t cz = safe_cell(liq_pos[i * 3 + 2], inv_h);
      uint32_t b = (uint32_t(cx) * 73856093u ^ uint32_t(cy) * 19349663u ^ uint32_t(cz) * 83492791u) & (kHS - 1u);
      next_p[i] = head[b];
      head[b] = i;
    }
    const size_t p3b = static_cast<size_t>(np) * 3 * sizeof(float);
    const size_t f1b = static_cast<size_t>(np) * sizeof(float);
    const size_t i1b = static_cast<size_t>(np) * sizeof(int32_t);
    const size_t hb = kHS * sizeof(int32_t);
    ScopedUsm<float> dpos(st, static_cast<size_t>(np) * 3), dvel(st, static_cast<size_t>(np) * 3), dscore(st, static_cast<size_t>(np)), dnrm(st, static_cast<size_t>(np) * 3);
    ScopedUsm<int32_t> dhead(st, kHS), dnext(st, static_cast<size_t>(np)), dkind(st, static_cast<size_t>(np));
    if (!dpos.ptr || !dvel.ptr || !dhead.ptr || !dnext.ptr || !dscore.ptr || !dkind.ptr || !dnrm.ptr) return -31;
    st.q->memcpy(dpos.ptr, liq_pos, p3b);
    st.q->memcpy(dvel.ptr, liq_vel, p3b);
    st.q->memcpy(dhead.ptr, head.data(), hb);
    st.q->memcpy(dnext.ptr, next_p.data(), i1b);
    st.q->wait();
    const float ta_lo = std::max(0.05f, d->trapped_air_thresh), ta_hi = ta_lo * 2.6f;
    const float wc_lo = std::max(0.05f, d->wave_crest_thresh), wc_hi = wc_lo * 2.5f;
    const float ke_lo = std::max(0.05f, d->kinetic_thresh), ke_hi = ke_lo * 3.0f;
    const float *p_d = static_cast<const float *>(dpos.ptr);
    const float *v_d = static_cast<const float *>(dvel.ptr);
    const int32_t *h_d = static_cast<const int32_t *>(dhead.ptr);
    const int32_t *n_d = static_cast<const int32_t *>(dnext.ptr);
    float *sc_d = static_cast<float *>(dscore.ptr);
    int32_t *kd_d = static_cast<int32_t *>(dkind.ptr);
    float *nr_d = static_cast<float *>(dnrm.ptr);
    st.q->parallel_for(sycl::range<1>(static_cast<size_t>(np)), [=](sycl::id<1> id) {
      int32_t i = static_cast<int32_t>(id[0]);
      float px = p_d[i * 3 + 0], py = p_d[i * 3 + 1], pz = p_d[i * 3 + 2];
      float vx = v_d[i * 3 + 0], vy = v_d[i * 3 + 1], vz = v_d[i * 3 + 2];
      float speed2 = vx * vx + vy * vy + vz * vz;
      auto ramp = [](float val, float lo, float hi) {
        return sycl::clamp((val - lo) / sycl::max(1e-5f, hi - lo), 0.0f, 1.0f);
      };
      float ke_pot = ramp(speed2, ke_lo, ke_hi);
      int32_t cx0 = static_cast<int32_t>(sycl::clamp(sycl::floor(px * inv_h), -100000.0f, 100000.0f));
      int32_t cy0 = static_cast<int32_t>(sycl::clamp(sycl::floor(py * inv_h), -100000.0f, 100000.0f));
      int32_t cz0 = static_cast<int32_t>(sycl::clamp(sycl::floor(pz * inv_h), -100000.0f, 100000.0f));
      float vdiff_sum = 0.0f, nx = 0.0f, ny = 0.0f, nz = 0.0f, curv_sum = 0.0f;
      int32_t nbr_count = 0;
      for (int32_t dz = -1; dz <= 1; ++dz) {
        for (int32_t dy = -1; dy <= 1; ++dy) {
          for (int32_t dx = -1; dx <= 1; ++dx) {
            uint32_t b = (uint32_t(cx0 + dx) * 73856093u ^ uint32_t(cy0 + dy) * 19349663u ^ uint32_t(cz0 + dz) * 83492791u) & (kHS - 1u);
            int32_t j = h_d[b];
            for (int32_t g = 0; j >= 0 && g < 48; ++g, j = n_d[j]) {
              if (j == i) continue;
              float rx = px - p_d[j * 3 + 0], ry = py - p_d[j * 3 + 1], rz = pz - p_d[j * 3 + 2];
              float r2 = rx * rx + ry * ry + rz * rz;
              if (r2 > 1e-10f && r2 < h2) {
                float r = sycl::sqrt(r2), w = 1.0f - r * inv_h, inv_r = 1.0f / r;
                float dvx = vx - v_d[j * 3 + 0], dvy = vy - v_d[j * 3 + 1], dvz = vz - v_d[j * 3 + 2];
                float dvm = sycl::sqrt(dvx * dvx + dvy * dvy + dvz * dvz);
                float align = (dvm > 1e-5f) ? ((dvx * rx + dvy * ry + dvz * rz) / (dvm * r)) : 0.0f;
                vdiff_sum += dvm * (1.0f - align) * w;
                nx += rx * inv_r * w; ny += ry * inv_r * w; nz += rz * inv_r * w;
                curv_sum += w;
                ++nbr_count;
              }
            }
          }
        }
      }
      float nlen = sycl::sqrt(nx * nx + ny * ny + nz * nz);
      if (nlen > 1e-5f) { nx /= nlen; ny /= nlen; nz /= nlen; } else { nx = 0.0f; ny = 0.0f; nz = 1.0f; }
      nr_d[i * 3 + 0] = nx; nr_d[i * 3 + 1] = ny; nr_d[i * 3 + 2] = nz;
      float ta_pot = ramp(vdiff_sum, ta_lo, ta_hi);
      float vlen = sycl::sqrt(speed2);
      float crest = (vlen > 1e-5f && ((vx * nx + vy * ny + vz * nz) / vlen) > 0.15f) ? sycl::max(0.0f, 1.0f - curv_sum * 0.12f) : 0.0f;
      float wc_pot = ramp(crest, wc_lo, wc_hi);
      sc_d[i] = ke_pot * (ta_pot + wc_pot);
      kd_d[i] = (nbr_count <= 5 && (vz > 0.25f || speed2 > ke_hi)) ? 1 : (nbr_count >= 16 ? 2 : 0);
    });
    std::vector<float> scores(static_cast<size_t>(np)), nrms(static_cast<size_t>(np) * 3);
    std::vector<int32_t> kinds(static_cast<size_t>(np));
    st.q->memcpy(scores.data(), dscore.ptr, f1b);
    st.q->memcpy(kinds.data(), dkind.ptr, i1b);
    st.q->memcpy(nrms.data(), dnrm.ptr, p3b);
    st.q->wait();
    int32_t count = 0;
    const int32_t max_ww = d->max_whitewater;
    const float dt = std::max(1e-4f, d->dt);
    const int32_t steps = std::max(1, std::min(16, d->advect_steps));
    const float drag = std::max(0.0f, std::min(1.0f, d->drag));
    const float buoy = std::max(0.0f, d->foam_buoyancy);
    for (int32_t i = 0; i < np && count < max_ww; ++i) {
      float sc = scores[i];
      if (sc < 0.08f) continue;
      int32_t n_emit = std::min(max_ww - count, std::max(1, static_cast<int32_t>(std::round(sc * 3.0f))));
      for (int32_t k = 0; k < n_emit; ++k) {
        uint32_t hs = uint32_t(i * 2654435761u) ^ uint32_t((k + 1) * 2246822519u);
        float px = liq_pos[i * 3 + 0] + ((float(hs & 1023u) / 1023.0f) - 0.5f) * h * 0.45f + nrms[i * 3 + 0] * (h * 0.12f);
        float py = liq_pos[i * 3 + 1] + ((float((hs >> 10) & 1023u) / 1023.0f) - 0.5f) * h * 0.45f + nrms[i * 3 + 1] * (h * 0.12f);
        float pz = liq_pos[i * 3 + 2] + ((float((hs >> 20) & 1023u) / 1023.0f) - 0.5f) * h * 0.35f + nrms[i * 3 + 2] * (h * 0.12f);
        float vx = liq_vel[i * 3 + 0] + nrms[i * 3 + 0] * (0.25f * sc);
        float vy = liq_vel[i * 3 + 1] + nrms[i * 3 + 1] * (0.25f * sc);
        float vz = liq_vel[i * 3 + 2] + nrms[i * 3 + 2] * (0.35f * sc);
        int32_t kind = kinds[i];
        for (int32_t s = 0; s < steps; ++s) {
          if (kind == 1) { vz -= 9.81f * dt; vx *= (1.0f - drag * 0.15f); vy *= (1.0f - drag * 0.15f); }
          else if (kind == 2) { vz += buoy * 4.5f * dt; vx *= (1.0f - drag * 0.45f); vy *= (1.0f - drag * 0.45f); }
          else { vx *= (1.0f - drag * 0.35f); vy *= (1.0f - drag * 0.35f); vz *= (1.0f - drag * 0.65f); }
          px = std::max(d->domain_min[0], std::min(d->domain_max[0], px + vx * dt));
          py = std::max(d->domain_min[1], std::min(d->domain_max[1], py + vy * dt));
          pz = std::max(d->domain_min[2], std::min(d->domain_max[2], pz + vz * dt));
        }
        out_ww_pos[count * 3 + 0] = px; out_ww_pos[count * 3 + 1] = py; out_ww_pos[count * 3 + 2] = pz;
        out_ww_vel[count * 3 + 0] = vx; out_ww_vel[count * 3 + 1] = vy; out_ww_vel[count * 3 + 2] = vz;
        out_ww_type[count] = kind;
        out_ww_life[count] = std::max(0.0f, std::min(1.0f, 0.35f + 0.65f * sc));
        ++count;
      }
    }
    *out_ww_count = count;
    return ANGELO_GPUSIM_BACKEND_ONEAPI;
  }
  catch (...) {
    return -32;
  }
}

static int32_t oneapi_pbr_dirty_tiles(const AngeloPbrDirtyTilesDesc *d,
                                      const int32_t *dirty_tiles,
                                      const AngeloPbrLayerDesc *layers,
                                      const float *curv_map,
                                      const float *ao_map,
                                      const float *thick_map,
                                      const float *world_up_map,
                                      const float *paint_rgba_stack,
                                      const float *paint_rmh_stack,
                                      float *inout_color_rgb,
                                      float *inout_rough,
                                      float *inout_metal,
                                      float *inout_height,
                                      float *inout_normal_rgb)
{
  OneApiState &st = get_oneapi();
  if (!st.ready || !st.q) return -30;
  std::lock_guard<std::mutex> lk(st.mtx);
  try {
    const int32_t res = d->resolution;
    const int32_t ts = std::max(16, d->tile_size);
    const int32_t tiles_per_side = (res + ts - 1) / ts;
    std::vector<uint8_t> d_seen(static_cast<size_t>(tiles_per_side) * tiles_per_side, 0);
    std::vector<uint8_t> n_seen(static_cast<size_t>(tiles_per_side) * tiles_per_side, 0);
    std::vector<int32_t> valid_dt, norm_dt;
    for (int32_t i = 0; i < d->num_dirty_tiles; ++i) {
      int32_t tx = dirty_tiles[i * 2 + 0], ty = dirty_tiles[i * 2 + 1];
      if (tx < 0 || ty < 0 || tx >= tiles_per_side || ty >= tiles_per_side) continue;
      size_t k = static_cast<size_t>(ty) * tiles_per_side + tx;
      if (!d_seen[k]) {
        d_seen[k] = 1;
        valid_dt.push_back(tx); valid_dt.push_back(ty);
        for (int32_t oy = -1; oy <= 1; ++oy) {
          for (int32_t ox = -1; ox <= 1; ++ox) {
            int32_t nx = tx + ox, ny = ty + oy;
            if (nx < 0 || ny < 0 || nx >= tiles_per_side || ny >= tiles_per_side) continue;
            size_t nk = static_cast<size_t>(ny) * tiles_per_side + nx;
            if (!n_seen[nk]) { n_seen[nk] = 1; norm_dt.push_back(nx); norm_dt.push_back(ny); }
          }
        }
      }
    }
    const int32_t n_tiles = static_cast<int32_t>(valid_dt.size() / 2);
    const int32_t n_norm = static_cast<int32_t>(norm_dt.size() / 2);
    if (n_tiles < 1) return ANGELO_GPUSIM_BACKEND_ONEAPI;
    const size_t n_px = static_cast<size_t>(res) * res;
    const size_t sb = n_px * sizeof(float), rb = n_px * 3 * sizeof(float);
    const size_t dtb = static_cast<size_t>(n_tiles) * 2 * sizeof(int32_t);
    const size_t ntb = static_cast<size_t>(std::max(1, n_norm)) * 2 * sizeof(int32_t);
    const size_t lb = static_cast<size_t>(d->num_layers) * sizeof(AngeloPbrLayerDesc);
    const size_t p_cnt = (d->num_paint_slots > 0) ? (static_cast<size_t>(d->num_paint_slots) * n_px * 4) : 0;
    const size_t pb = p_cnt * sizeof(float);

    ScopedUsm<int32_t> b_dt(st, static_cast<size_t>(n_tiles) * 2), b_nt(st, static_cast<size_t>(std::max(1, n_norm)) * 2);
    ScopedUsm<AngeloPbrLayerDesc> b_lay(st, static_cast<size_t>(std::max(1, d->num_layers)));
    ScopedUsm<float> b_col(st, n_px * 3), b_rgh(st, n_px), b_mtl(st, n_px), b_hgt(st, n_px);
    ScopedUsm<float> b_nrm(st, inout_normal_rgb ? n_px * 3 : 4);
    ScopedUsm<float> b_c(st, curv_map ? n_px : 4), b_ao(st, ao_map ? n_px : 4), b_th(st, thick_map ? n_px : 4), b_wu(st, world_up_map ? n_px : 4);
    ScopedUsm<float> b_pr(st, (paint_rgba_stack && p_cnt) ? p_cnt : 4), b_pm(st, (paint_rmh_stack && p_cnt) ? p_cnt : 4);
    if (!b_dt.ptr || !b_nt.ptr || !b_lay.ptr || !b_col.ptr || !b_rgh.ptr || !b_mtl.ptr || !b_hgt.ptr ||
        (inout_normal_rgb && !b_nrm.ptr) || (curv_map && !b_c.ptr) || (ao_map && !b_ao.ptr) ||
        (thick_map && !b_th.ptr) || (world_up_map && !b_wu.ptr) ||
        (paint_rgba_stack && pb && !b_pr.ptr) || (paint_rmh_stack && pb && !b_pm.ptr))
    {
      return -31;
    }
    st.q->memcpy(b_dt.ptr, valid_dt.data(), dtb);
    if (inout_normal_rgb && n_norm > 0) st.q->memcpy(b_nt.ptr, norm_dt.data(), static_cast<size_t>(n_norm) * 2 * sizeof(int32_t));
    st.q->memcpy(b_lay.ptr, layers, lb);
    st.q->memcpy(b_col.ptr, inout_color_rgb, rb);
    st.q->memcpy(b_rgh.ptr, inout_rough, sb);
    st.q->memcpy(b_mtl.ptr, inout_metal, sb);
    st.q->memcpy(b_hgt.ptr, inout_height, sb);
    if (inout_normal_rgb) st.q->memcpy(b_nrm.ptr, inout_normal_rgb, rb);
    if (curv_map) st.q->memcpy(b_c.ptr, curv_map, sb);
    if (ao_map) st.q->memcpy(b_ao.ptr, ao_map, sb);
    if (thick_map) st.q->memcpy(b_th.ptr, thick_map, sb);
    if (world_up_map) st.q->memcpy(b_wu.ptr, world_up_map, sb);
    if (paint_rgba_stack && pb) st.q->memcpy(b_pr.ptr, paint_rgba_stack, pb);
    if (paint_rmh_stack && pb) st.q->memcpy(b_pm.ptr, paint_rmh_stack, pb);
    st.q->wait();

    const int32_t *dt_d = static_cast<const int32_t *>(b_dt.ptr);
    const AngeloPbrLayerDesc *lay_d = static_cast<const AngeloPbrLayerDesc *>(b_lay.ptr);
    const float *c_d = curv_map ? static_cast<const float *>(b_c.ptr) : nullptr;
    const float *ao_d = ao_map ? static_cast<const float *>(b_ao.ptr) : nullptr;
    const float *th_d = thick_map ? static_cast<const float *>(b_th.ptr) : nullptr;
    const float *wu_d = world_up_map ? static_cast<const float *>(b_wu.ptr) : nullptr;
    const float *pr_d = (paint_rgba_stack && pb) ? static_cast<const float *>(b_pr.ptr) : nullptr;
    const float *pm_d = (paint_rmh_stack && pb) ? static_cast<const float *>(b_pm.ptr) : nullptr;
    float *col_d = static_cast<float *>(b_col.ptr);
    float *rgh_d = static_cast<float *>(b_rgh.ptr);
    float *mtl_d = static_cast<float *>(b_mtl.ptr);
    float *hgt_d = static_cast<float *>(b_hgt.ptr);
    const int32_t n_lay = d->num_layers, n_slots = d->num_paint_slots;
    const float br = d->base_rgb[0], bg = d->base_rgb[1], bb = d->base_rgb[2];
    const float brgh = d->base_rough, bmtl = d->base_metal, bhgt = d->base_height;

    st.q->parallel_for(sycl::range<3>(static_cast<size_t>(n_tiles), static_cast<size_t>(ts), static_cast<size_t>(ts)), [=](sycl::id<3> id) {
      int32_t ti = static_cast<int32_t>(id[0]), ly = static_cast<int32_t>(id[1]), lx = static_cast<int32_t>(id[2]);
      int32_t x = dt_d[ti * 2 + 0] * ts + lx, y = dt_d[ti * 2 + 1] * ts + ly;
      if (x < 0 || y < 0 || x >= res || y >= res) return;
      size_t idx = static_cast<size_t>(y) * res + x;
      float v_norm = float(y) / float(sycl::max(1, res - 1));
      float cr = br, cg = bg, cb = bb, rgh = brgh, mtl = bmtl, hgt = bhgt;
      auto blend = [](float dst, float src, int32_t mode) {
        if (mode == 1) return dst * src;
        if (mode == 2) return sycl::clamp(dst + src, 0.0f, 1.0f);
        if (mode == 3) return 1.0f - (1.0f - dst) * (1.0f - src);
        if (mode == 4) return (dst < 0.5f) ? (2.0f * dst * src) : (1.0f - 2.0f * (1.0f - dst) * (1.0f - src));
        return src;
      };
      for (int32_t li = 0; li < n_lay; ++li) {
        AngeloPbrLayerDesc L = lay_d[li];
        float mask = 1.0f, thr = sycl::clamp(L.mask_threshold, 0.0f, 1.0f), ctr = sycl::max(0.05f, L.mask_contrast);
        if (L.mask_kind == 1 && c_d) mask = sycl::clamp(((c_d[idx] - thr) / sycl::max(0.05f, 1.0f - thr)) * ctr, 0.0f, 1.0f);
        else if (L.mask_kind == 2 && ao_d) mask = sycl::clamp(((thr - ao_d[idx]) / sycl::max(0.05f, thr)) * ctr, 0.0f, 1.0f);
        else if (L.mask_kind == 3 && th_d) mask = sycl::clamp(th_d[idx] * ctr, 0.0f, 1.0f);
        else if (L.mask_kind == 4 && wu_d) mask = sycl::clamp(((wu_d[idx] - thr) / sycl::max(0.05f, 1.0f - thr)) * ctr, 0.0f, 1.0f);
        else if (L.mask_kind == 5 && c_d) {
          float streak = 0.5f + 0.5f * sycl::sin(float(x) * 0.23f + float(li) * 1.7f);
          mask = sycl::clamp(((c_d[idx] - thr * 0.85f) * (1.0f - 0.35f * v_norm) * (0.65f + 0.35f * streak)) * ctr, 0.0f, 1.0f);
        }
        if (L.mask_invert) mask = 1.0f - mask;
        float sr = L.base_rgb[0], sg = L.base_rgb[1], sb_v = L.base_rgb[2], s_rgh = L.roughness, s_mtl = L.metallic, s_hgt = L.height_val;
        if (L.has_paint_rgba && pr_d && L.paint_slot >= 0 && L.paint_slot < n_slots) {
          size_t base = (static_cast<size_t>(L.paint_slot) * n_px + idx) * 4u;
          sr = pr_d[base + 0]; sg = pr_d[base + 1]; sb_v = pr_d[base + 2]; mask *= sycl::clamp(pr_d[base + 3], 0.0f, 1.0f);
        }
        if (L.has_paint_rmh && pm_d && L.paint_slot >= 0 && L.paint_slot < n_slots) {
          size_t base = (static_cast<size_t>(L.paint_slot) * n_px + idx) * 4u;
          s_rgh = pm_d[base + 0]; s_mtl = pm_d[base + 1]; s_hgt = pm_d[base + 2];
        }
        float alpha = sycl::clamp(mask * L.opacity, 0.0f, 1.0f);
        if (L.blend_mode == 5) {
          float band = sycl::max(0.01f, L.height_blend_contrast), hs = s_hgt + alpha, hd = hgt + (1.0f - alpha);
          float mh = sycl::max(hs, hd) - band, ws = sycl::max(0.0f, hs - mh), wd = sycl::max(0.0f, hd - mh);
          alpha = (ws + wd > 1e-6f) ? (ws / (ws + wd)) : alpha;
        }
        if (alpha <= 1e-6f) continue;
        float inv_a = 1.0f - alpha;
        cr = sycl::clamp(cr * inv_a + blend(cr, sr, L.blend_mode) * alpha, 0.0f, 1.0f);
        cg = sycl::clamp(cg * inv_a + blend(cg, sg, L.blend_mode) * alpha, 0.0f, 1.0f);
        cb = sycl::clamp(cb * inv_a + blend(cb, sb_v, L.blend_mode) * alpha, 0.0f, 1.0f);
        rgh = sycl::clamp(rgh * inv_a + blend(rgh, s_rgh, L.blend_mode) * alpha, 0.0f, 1.0f);
        mtl = sycl::clamp(mtl * inv_a + blend(mtl, s_mtl, L.blend_mode) * alpha, 0.0f, 1.0f);
        hgt = sycl::clamp(hgt * inv_a + blend(hgt, s_hgt, L.blend_mode) * alpha, 0.0f, 1.0f);
      }
      col_d[idx * 3 + 0] = cr; col_d[idx * 3 + 1] = cg; col_d[idx * 3 + 2] = cb;
      rgh_d[idx] = rgh; mtl_d[idx] = mtl; hgt_d[idx] = hgt;
    });
    if (inout_normal_rgb && n_norm > 0) {
      const int32_t *nt_d = static_cast<const int32_t *>(b_nt.ptr);
      float *nrm_d = static_cast<float *>(b_nrm.ptr);
      const float nstr = (d->normal_strength > 0.0f) ? d->normal_strength : 2.4f;
      st.q->parallel_for(sycl::range<3>(static_cast<size_t>(n_norm), static_cast<size_t>(ts), static_cast<size_t>(ts)), [=](sycl::id<3> id) {
        int32_t ti = static_cast<int32_t>(id[0]), ly = static_cast<int32_t>(id[1]), lx = static_cast<int32_t>(id[2]);
        int32_t x = nt_d[ti * 2 + 0] * ts + lx, y = nt_d[ti * 2 + 1] * ts + ly;
        if (x < 0 || y < 0 || x >= res || y >= res) return;
        int32_t xm = sycl::max(0, x - 1), xp = sycl::min(res - 1, x + 1);
        int32_t ym = sycl::max(0, y - 1), yp = sycl::min(res - 1, y + 1);
        float dhx = (hgt_d[static_cast<size_t>(y) * res + xp] - hgt_d[static_cast<size_t>(y) * res + xm]) * nstr;
        float dhy = (hgt_d[static_cast<size_t>(yp) * res + x] - hgt_d[static_cast<size_t>(ym) * res + x]) * nstr;
        float inv_l = sycl::rsqrt(dhx * dhx + dhy * dhy + 1.0f);
        size_t idx = static_cast<size_t>(y) * res + x;
        nrm_d[idx * 3 + 0] = sycl::clamp(0.5f * (-dhx * inv_l) + 0.5f, 0.0f, 1.0f);
        nrm_d[idx * 3 + 1] = sycl::clamp(0.5f * (-dhy * inv_l) + 0.5f, 0.0f, 1.0f);
        nrm_d[idx * 3 + 2] = sycl::clamp(0.5f * inv_l + 0.5f, 0.0f, 1.0f);
      });
    }
    st.q->memcpy(inout_color_rgb, b_col.ptr, rb);
    st.q->memcpy(inout_rough, b_rgh.ptr, sb);
    st.q->memcpy(inout_metal, b_mtl.ptr, sb);
    st.q->memcpy(inout_height, b_hgt.ptr, sb);
    if (inout_normal_rgb) st.q->memcpy(inout_normal_rgb, b_nrm.ptr, rb);
    st.q->wait();
    return ANGELO_GPUSIM_BACKEND_ONEAPI;
  }
  catch (...) {
    return -32;
  }
}

static int32_t oneapi_snow_tracks(const AngeloSnowTracksDesc *d,
                                  const int32_t *dirty_tiles,
                                  const AngeloSnowStamp *stamps,
                                  const float *base_height,
                                  float *inout_state_rgba)
{
  if (!d || !inout_state_rgba || d->res < 16 || d->res > 4096) return -1;
  auto &st = get_oneapi();
  if (!st.ready || !st.q) return -30;
  std::lock_guard<std::mutex> lk(st.mtx);
  try {
    const int32_t res = d->res;
    const int32_t ts = std::max(8, std::min(128, d->tile_size > 0 ? d->tile_size : 32));
    const int32_t grid_tiles = (res + ts - 1) / ts;
    std::vector<int32_t> valid_dt;
    if (dirty_tiles && d->num_dirty_tiles > 0) {
      std::vector<uint8_t> seen(size_t(grid_tiles) * size_t(grid_tiles), 0u);
      for (int32_t i = 0; i < d->num_dirty_tiles; ++i) {
        int32_t tx = dirty_tiles[i * 2 + 0], ty = dirty_tiles[i * 2 + 1];
        if (tx < 0 || ty < 0 || tx >= grid_tiles || ty >= grid_tiles) continue;
        size_t k = size_t(ty) * size_t(grid_tiles) + size_t(tx);
        if (!seen[k]) { seen[k] = 1u; valid_dt.push_back(tx); valid_dt.push_back(ty); }
      }
    } else {
      for (int32_t ty = 0; ty < grid_tiles; ++ty)
        for (int32_t tx = 0; tx < grid_tiles; ++tx) { valid_dt.push_back(tx); valid_dt.push_back(ty); }
    }
    const int32_t n_tiles = int32_t(valid_dt.size() / 2u);
    if (n_tiles < 1) return ANGELO_GPUSIM_BACKEND_ONEAPI;
    if (d->num_stamps > 256) return -2;
    const int32_t n_stamps = (stamps && d->num_stamps > 0) ? d->num_stamps : 0;
    const size_t n_px = size_t(res) * size_t(res);
    const size_t st_b = n_px * 4u * sizeof(float), dt_b = size_t(n_tiles) * 2u * sizeof(int32_t);
    ScopedUsm<int32_t> b_dt(st, size_t(n_tiles) * 2u);
    ScopedUsm<AngeloSnowStamp> b_sp(st, std::max<size_t>(1u, size_t(n_stamps)));
    ScopedUsm<float> b_a(st, n_px * 4u), b_b(st, n_px * 4u);
    ScopedUsm<float> b_bh(st, base_height ? n_px : 4u);
    if (!b_dt.ptr || !b_sp.ptr || !b_a.ptr || !b_b.ptr || !b_bh.ptr) return -31;
    st.q->memcpy(b_dt.ptr, valid_dt.data(), dt_b);
    if (n_stamps > 0) st.q->memcpy(b_sp.ptr, stamps, size_t(n_stamps) * sizeof(AngeloSnowStamp));
    if (base_height) st.q->memcpy(b_bh.ptr, base_height, n_px * sizeof(float));
    st.q->memcpy(b_a.ptr, inout_state_rgba, st_b);
    st.q->memcpy(b_b.ptr, inout_state_rgba, st_b);
    st.q->wait_and_throw();

    const int32_t *dt_d = b_dt.ptr;
    const AngeloSnowStamp *sp_d = b_sp.ptr;
    const float *bh_d = base_height ? b_bh.ptr : nullptr;
    float *cur = b_a.ptr, *nxt = b_b.ptr;
    const float cx = d->area_center_xy[0], cy = d->area_center_xy[1], area = std::max(0.1f, d->area_size_m);
    const float wet_amb = std::max(0.0f, std::min(1.0f, d->snow_wetness));
    const float repose = std::max(0.4f, std::min(2.5f, d->repose_scale > 0.0f ? d->repose_scale : 1.0f));
    const float refill = std::max(0.0f, std::min(1.0f, d->refill_amount));
    const int32_t slump_steps = std::max(0, std::min(8, d->slump_steps));
    float wx = d->wind_xy[0], wy = d->wind_xy[1], wl = std::sqrt(wx * wx + wy * wy);
    if (wl < 1e-5f) { wx = 0.93f; wy = 0.37f; wl = 1.0f; }
    wx /= wl; wy /= wl;

    auto ss = [](float a, float b, float x) {
      float t = sycl::clamp((x - a) / (b - a), 0.0f, 1.0f);
      return t * t * (3.0f - 2.0f * t);
    };
    auto hash2 = [](int32_t x, int32_t y) {
      uint32_t h = uint32_t(x) * 374761393u + uint32_t(y) * 668265263u;
      h = (h ^ (h >> 13u)) * 1274126177u;
      return float((h ^ (h >> 16u)) & 0x00FFFFFFu) / 16777216.0f;
    };
    auto wave = [=](float px, float py) {
      int32_t ix = int32_t(sycl::floor(px)), iy = int32_t(sycl::floor(py));
      float fx = px - float(ix), fy = py - float(iy);
      float ux = fx * fx * (3.0f - 2.0f * fx), uy = fy * fy * (3.0f - 2.0f * fy);
      float a = hash2(ix, iy), b = hash2(ix + 1, iy), c = hash2(ix, iy + 1), d0 = hash2(ix + 1, iy + 1);
      return ((a + (b - a) * ux) + ((c + (d0 - c) * ux) - (a + (b - a) * ux)) * uy) * 2.0f - 1.0f;
    };
    auto layered = [=](float px, float py, int32_t oct) {
      float sum = 0.0f, amp = 0.5f, freq = 1.0f;
      for (int32_t i = 0; i < oct; ++i) {
        sum += amp * wave(px * freq + 17.3f * float(i), py * freq + 31.7f * float(i));
        freq *= 2.03f; amp *= 0.5f;
      }
      return sum;
    };

    sycl::range<3> rng(static_cast<size_t>(n_tiles), static_cast<size_t>(ts), static_cast<size_t>(ts));
    if (n_stamps > 0) {
      st.q->parallel_for(rng, [=](sycl::id<3> id) {
        int32_t ti = int32_t(id[0]), ly = int32_t(id[1]), lx = int32_t(id[2]);
        int32_t x = dt_d[ti * 2 + 0] * ts + lx, y = dt_d[ti * 2 + 1] * ts + ly;
        if (x < 0 || y < 0 || x >= res || y >= res) return;
        size_t idx = size_t(y) * size_t(res) + size_t(x);
        float px = ((float(x) + 0.5f) / float(res) - 0.5f) * area + cx;
        float py = ((float(y) + 0.5f) / float(res) - 0.5f) * area + cy;
        float base = bh_d ? bh_d[idx] : 0.0f;
        float height = base + cur[idx * 4 + 0], comp = cur[idx * 4 + 1], loose = cur[idx * 4 + 2], wet = cur[idx * 4 + 3];
        float rough = 0.30f + 1.15f * ss(-0.5f, 0.6f, layered(px * 3.6f, py * 3.6f, 3)) + 0.30f * layered(px * 11.0f, py * 11.0f, 3);
        for (int32_t si = 0; si < n_stamps; ++si) {
          AngeloSnowStamp S = sp_d[si];
          float radius = S.radius, pres = sycl::clamp(S.pressure > 0.0f ? S.pressure : 1.0f, 0.1f, 4.0f);
          if (radius < 0.0f) {
            float cs = sycl::cos(S.yaw_rad), sn = sycl::sin(S.yaw_rad);
            float dx = px - S.start_xyz[0], dy = py - S.start_xyz[1];
            float qx = cs * dx + sn * dy, qy = -sn * dx + cs * dy;
            if (radius < -1.5f) qx = -qx;
            float tx = qx - 0.006f * (1.0f - qy * 6.0f), ty = sycl::max(0.0f, sycl::fabs(qy - 0.062f) - 0.045f);
            float sole = sycl::min(sycl::min(sycl::sqrt(tx * tx + ty * ty) - 0.048f,
                                             sycl::sqrt(qx * qx + sycl::max(0.0f, sycl::fabs(qy + 0.098f) - 0.018f) *
                                                                  sycl::max(0.0f, sycl::fabs(qy + 0.098f) - 0.018f)) - 0.036f),
                                   sycl::max(sycl::fabs(qx) - 0.027f, sycl::fabs(qy + 0.03f) - 0.06f));
            float edge = sole + 0.006f * wave(px * 13.0f, py * 13.0f) + 0.0012f * wave(px * 41.0f, py * 41.0f);
            float ahead = ss(0.0f, 0.16f, qy);
            float tread = 0.006f * ss(0.0f, 0.5f, sycl::sin(qy * 260.0f + 2.2f * sycl::fabs(qx) * 60.0f)) * ss(0.0f, -0.010f, edge);
            float floor1 = S.start_xyz[2] + tread + 0.05f * qy - 0.015f * (pres - 1.0f);
            if (edge < 0.0f && height > floor1) {
              float sink = height - floor1;
              comp = sycl::max(comp, ss(0.0f, 0.05f, sink) * sycl::clamp(pres, 0.5f, 1.5f));
              height = height + (floor1 - height) * ss(0.0f, -0.016f, edge);
              wet = sycl::max(wet, sycl::clamp(wet_amb + 0.25f * sink * 10.0f, 0.0f, 1.0f));
            } else if (edge < 0.13f && edge > 0.0f) {
              float outward = edge / (0.026f + 0.022f * ahead);
              float ragged = (0.25f + 0.55f * sycl::min(1.7f, rough * rough) + 0.7f * sycl::max(0.0f, layered(px * 34.0f, py * 34.0f, 2))) *
                             ss(0.13f, 0.035f, edge + 0.03f * layered(px * 9.0f, py * 9.0f, 2));
              height += (0.007f + 0.009f * ahead) * outward * sycl::exp(1.0f - outward) * ragged * pres;
              loose = sycl::min(1.0f, loose + 0.60f * sycl::exp(-outward * 0.7f) * ragged);
            }
            continue;
          }
          float sx = S.end_xyz[0] - S.start_xyz[0], sy = S.end_xyz[1] - S.start_xyz[1], wl2 = sx * sx + sy * sy;
          float along = sycl::clamp(((px - S.start_xyz[0]) * sx + (py - S.start_xyz[1]) * sy) / sycl::max(wl2, 1e-9f), 0.0f, 1.0f);
          float mx = S.start_xyz[0] + sx * along, my = S.start_xyz[1] + sy * along, mz = S.start_xyz[2] + (S.end_xyz[2] - S.start_xyz[2]) * along;
          float dist = sycl::sqrt((px - mx) * (px - mx) + (py - my) * (py - my));
          dist += 0.06f * layered(px * 3.1f, py * 3.1f, 3) * ss(0.45f, 0.95f, dist / sycl::max(radius, 1e-4f));
          float moved = sycl::sqrt(wl2), dropped = sycl::max(0.0f, S.start_xyz[2] - S.end_xyz[2]);
          float deep = sycl::max(0.0f, base - (S.end_xyz[2] - radius)) * pres, rd = sycl::max(0.0f, radius - deep);
          float mouth = sycl::sqrt(sycl::max(1e-6f, radius * radius - rd * rd));
          if (dist < radius) {
            float under = mz - sycl::sqrt(sycl::max(0.0f, radius * radius - dist * dist));
            if (height > under) {
              float sink = height - under;
              comp = sycl::max(comp, 0.35f * ss(0.0f, 0.06f, sink) * pres);
              loose *= 0.82f; height = under;
              wet = sycl::max(wet, sycl::clamp(wet_amb + 0.18f * sink * 10.0f, 0.0f, 1.0f));
            }
          }
          float outward = (dist - mouth * 0.96f) / (0.012f + mouth * 0.54f);
          if (outward > 0.0f && outward < 6.0f && deep > 0.002f) {
            float pile = outward * sycl::exp(1.0f - outward) * sycl::max(0.0f, rough);
            float share = deep * moved / (2.0f * mouth) * 0.17f + dropped * 0.26f;
            height += pile * share;
            loose = sycl::min(1.0f, loose + pile * share * 40.0f);
          }
        }
        cur[idx * 4 + 0] = height - base;
        cur[idx * 4 + 1] = sycl::clamp(comp, 0.0f, 1.0f);
        cur[idx * 4 + 2] = sycl::clamp(loose, 0.0f, 1.0f);
        cur[idx * 4 + 3] = sycl::clamp(wet, 0.0f, 1.0f);
      });
      st.q->wait_and_throw();
      if (slump_steps > 0 || refill > 1e-6f) { st.q->memcpy(nxt, cur, st_b); st.q->wait_and_throw(); }
    }
    for (int32_t s = 0; s < slump_steps; ++s) {
      const float *in_s = cur; float *out_s = nxt;
      st.q->parallel_for(rng, [=](sycl::id<3> id) {
        int32_t ti = int32_t(id[0]), ly = int32_t(id[1]), lx = int32_t(id[2]);
        int32_t x = dt_d[ti * 2 + 0] * ts + lx, y = dt_d[ti * 2 + 1] * ts + ly;
        if (x < 0 || y < 0 || x >= res || y >= res) return;
        size_t idx = size_t(y) * size_t(res) + size_t(x);
        float cell = area / float(res);
        float px = ((float(x) + 0.5f) / float(res) - 0.5f) * area + cx;
        float py = ((float(y) + 0.5f) / float(res) - 0.5f) * area + cy;
        float h_here = (bh_d ? bh_d[idx] : 0.0f) + in_s[idx * 4 + 0], c_here = in_s[idx * 4 + 1], l_here = in_s[idx * 4 + 2];
        const int32_t dx[8] = {1, -1, 0, 0, 1, -1, 1, -1}, dy[8] = {0, 0, 1, -1, 1, -1, -1, 1};
        const float ds[8] = {1.0f, 1.0f, 1.0f, 1.0f, 1.41421356f, 1.41421356f, 1.41421356f, 1.41421356f};
        float gained = 0.0f;
        for (int32_t k = 0; k < 8; ++k) {
          int32_t nx = sycl::clamp(x + dx[k], 0, res - 1), ny = sycl::clamp(y + dy[k], 0, res - 1);
          size_t nidx = size_t(ny) * size_t(res) + size_t(nx);
          float drop = ((bh_d ? bh_d[nidx] : 0.0f) + in_s[nidx * 4 + 0]) - h_here;
          float firm = sycl::max(c_here, in_s[nidx * 4 + 1]);
          float loose = ss(0.15f, 0.7f, sycl::max(l_here, in_s[nidx * 4 + 2])) * (1.0f - firm);
          float holds = 0.8f + 0.55f * ss(-0.4f, 0.4f, layered((px + float(dx[k]) * cell * 0.5f) * 3.5f + 9.0f,
                                                               (py + float(dy[k]) * cell * 0.5f) * 3.5f + 9.0f, 3));
          float lim = ((holds + 2.2f * firm * firm) * (1.0f - loose) + 0.72f * loose) * repose * cell * ds[k];
          float slides = sycl::max(0.0f, sycl::fabs(drop) - lim) * 0.12f;
          gained += (drop >= 0.0f ? slides : -slides);
        }
        out_s[idx * 4 + 0] = in_s[idx * 4 + 0] + gained;
        out_s[idx * 4 + 1] = c_here;
        out_s[idx * 4 + 2] = sycl::clamp(l_here + sycl::fabs(gained) * 90.0f, 0.0f, 1.0f);
        out_s[idx * 4 + 3] = in_s[idx * 4 + 3];
      });
      st.q->wait_and_throw();
      std::swap(cur, nxt);
    }
    if (refill > 1e-6f) {
      const float *in_s = cur; float *out_s = nxt;
      st.q->parallel_for(rng, [=](sycl::id<3> id) {
        int32_t ti = int32_t(id[0]), ly = int32_t(id[1]), lx = int32_t(id[2]);
        int32_t x = dt_d[ti * 2 + 0] * ts + lx, y = dt_d[ti * 2 + 1] * ts + ly;
        if (x < 0 || y < 0 || x >= res || y >= res) return;
        size_t idx = size_t(y) * size_t(res) + size_t(x);
        float cell = area / float(res);
        float px = ((float(x) + 0.5f) / float(res) - 0.5f) * area + cx;
        float py = ((float(y) + 0.5f) / float(res) - 0.5f) * area + cy;
        float tr = in_s[idx * 4 + 0], tg = in_s[idx * 4 + 1], tb = in_s[idx * 4 + 2], ta = in_s[idx * 4 + 3];
        float around = 0.0f;
        for (int32_t k = 0; k < 8; ++k) {
          float a = float(k) * 0.78539816f;
          int32_t nx = sycl::clamp(int32_t(sycl::rint(float(x) + sycl::cos(a) * 3.0f)), 0, res - 1);
          int32_t ny = sycl::clamp(int32_t(sycl::rint(float(y) + sycl::sin(a) * 3.0f)), 0, res - 1);
          around += in_s[(size_t(ny) * size_t(res) + size_t(nx)) * 4 + 0] * 0.125f;
        }
        float shelter = 0.0f;
        for (int32_t s = 1; s <= 5; ++s) {
          float dp = (float(s) * 0.035f) / cell;
          int32_t nx = sycl::clamp(int32_t(sycl::rint(float(x) - wx * dp)), 0, res - 1);
          int32_t ny = sycl::clamp(int32_t(sycl::rint(float(y) - wy * dp)), 0, res - 1);
          shelter = sycl::max(shelter, in_s[(size_t(ny) * size_t(res) + size_t(nx)) * 4 + 0] - tr);
        }
        float fill = refill * (0.35f + 5.0f * ss(0.0f, 0.09f, shelter)) * (1.0f + 0.6f * wave(px * 5.0f, py * 5.0f));
        tr = tr + (around - tr) * sycl::min(0.6f, refill * 2.4f);
        tr += (tr < 0.0f) ? sycl::min(-tr, fill * 0.085f) : -sycl::min(tr, refill * tr * 0.55f);
        out_s[idx * 4 + 0] = tr;
        out_s[idx * 4 + 1] = sycl::max(0.0f, tg - refill * 1.4f);
        out_s[idx * 4 + 2] = sycl::max(0.0f, tb - refill * 1.5f);
        out_s[idx * 4 + 3] = sycl::max(wet_amb, ta - refill * 0.8f);
      });
      st.q->wait_and_throw();
      std::swap(cur, nxt);
    }
    st.q->memcpy(inout_state_rgba, cur, st_b);
    st.q->wait_and_throw();
    return ANGELO_GPUSIM_BACKEND_ONEAPI;
  }
  catch (...) {
    return -32;
  }
}

/* ── Intel oneAPI / SYCL 2020 Coupled Airflow Backend (v3 parity with CPU/Metal/CUDA/HIP) ── */

struct OneApiAirParams {
  int32_t nx, ny, nz;
  int32_t use_bfecc;
  int32_t color;
  int32_t axis;
  float dt, dx, inv_dx, inv_2dx, rho, vorticity, visc_alpha, omega;
  float amb_x, amb_y, amb_z;
  int32_t project_only;
};

static inline float sycl_air_clamp(float v, float lo, float hi)
{
  if (!sycl::isfinite(v)) return lo;
  return v < lo ? lo : (v > hi ? hi : v);
}

static inline float sycl_air_sample(const float *f, int nx, int ny, int nz,
                                    float gx, float gy, float gz)
{
  gx = sycl_air_clamp(gx, 0.0f, float(nx - 1) - 1e-4f);
  gy = sycl_air_clamp(gy, 0.0f, float(ny - 1) - 1e-4f);
  gz = sycl_air_clamp(gz, 0.0f, float(nz - 1) - 1e-4f);
  int i0 = int(gx), j0 = int(gy), k0 = int(gz);
  int i1 = (i0 + 1 < nx) ? (i0 + 1) : (nx - 1);
  int j1 = (j0 + 1 < ny) ? (j0 + 1) : (ny - 1);
  int k1 = (k0 + 1 < nz) ? (k0 + 1) : (nz - 1);
  float tx = gx - float(i0), ty = gy - float(j0), tz = gz - float(k0);
  int sy = nx, sz = nx * ny;
  float c000 = f[k0 * sz + j0 * sy + i0], c100 = f[k0 * sz + j0 * sy + i1];
  float c010 = f[k0 * sz + j1 * sy + i0], c110 = f[k0 * sz + j1 * sy + i1];
  float c001 = f[k1 * sz + j0 * sy + i0], c101 = f[k1 * sz + j0 * sy + i1];
  float c011 = f[k1 * sz + j1 * sy + i0], c111 = f[k1 * sz + j1 * sy + i1];
  float c00 = c000 + (c100 - c000) * tx, c10 = c010 + (c110 - c010) * tx;
  float c01 = c001 + (c101 - c001) * tx, c11 = c011 + (c111 - c011) * tx;
  return (c00 + (c10 - c00) * ty) * (1.0f - tz) + (c01 + (c11 - c01) * ty) * tz;
}

static inline void sycl_air_minmax(const float *f, int nx, int ny, int nz,
                                   float gx, float gy, float gz, float &lo, float &hi)
{
  gx = sycl_air_clamp(gx, 0.0f, float(nx - 1) - 1e-4f);
  gy = sycl_air_clamp(gy, 0.0f, float(ny - 1) - 1e-4f);
  gz = sycl_air_clamp(gz, 0.0f, float(nz - 1) - 1e-4f);
  int i0 = int(gx), j0 = int(gy), k0 = int(gz);
  int i1 = (i0 + 1 < nx) ? (i0 + 1) : (nx - 1);
  int j1 = (j0 + 1 < ny) ? (j0 + 1) : (ny - 1);
  int k1 = (k0 + 1 < nz) ? (k0 + 1) : (nz - 1);
  int sy = nx, sz = nx * ny;
  float v0 = f[k0 * sz + j0 * sy + i0], v1 = f[k0 * sz + j0 * sy + i1];
  float v2 = f[k0 * sz + j1 * sy + i0], v3 = f[k0 * sz + j1 * sy + i1];
  float v4 = f[k1 * sz + j0 * sy + i0], v5 = f[k1 * sz + j0 * sy + i1];
  float v6 = f[k1 * sz + j1 * sy + i0], v7 = f[k1 * sz + j1 * sy + i1];
  lo = sycl::fmin(sycl::fmin(sycl::fmin(v0, v1), sycl::fmin(v2, v3)),
                  sycl::fmin(sycl::fmin(v4, v5), sycl::fmin(v6, v7)));
  hi = sycl::fmax(sycl::fmax(sycl::fmax(v0, v1), sycl::fmax(v2, v3)),
                  sycl::fmax(sycl::fmax(v4, v5), sycl::fmax(v6, v7)));
}

static inline bool sycl_face_solid(const uint8_t *solid, int nx, int ny, int nz,
                                   int i, int j, int k, int axis)
{
  (void)nz;
  int sy = nx, sz = nx * ny;
  int idx = k * sz + j * sy + i;
  if (solid[idx]) return true;
  if (axis == 0 && i > 0 && solid[idx - 1]) return true;
  if (axis == 1 && j > 0 && solid[idx - sy]) return true;
  if (axis == 2 && k > 0 && solid[idx - sz]) return true;
  return false;
}

struct OneApiAirflowContext {
  AngeloAirflowDesc desc{};
  size_t n3 = 0;
  float *d_u = nullptr, *d_v = nullptr, *d_w = nullptr;
  float *d_u2 = nullptr, *d_v2 = nullptr, *d_w2 = nullptr;
  float *d_fwd = nullptr, *d_bwd = nullptr;
  float *d_div = nullptr, *d_p = nullptr;
  float *d_wx = nullptr, *d_wy = nullptr, *d_wz = nullptr, *d_omag = nullptr;
  uint8_t *d_solid = nullptr;
  float *d_su = nullptr, *d_sv = nullptr, *d_sw = nullptr;
  float *d_fox = nullptr, *d_foy = nullptr, *d_foz = nullptr;
  float *d_fvx = nullptr, *d_fvy = nullptr, *d_fvz = nullptr;
  float *d_nw = nullptr, *d_nu = nullptr, *d_nv = nullptr, *d_nwz = nullptr;
  std::vector<uint8_t> h_solid;
  std::vector<float> h_div;
};

static void oneapi_air_free_ctx(OneApiAirflowContext *c)
{
  if (!c) return;
  OneApiState &st = get_oneapi();
  if (st.ready && st.q) {
    auto uf = [&](void *p) { if (p) { try { sycl::free(p, *st.q); } catch (...) {} } };
    uf(c->d_u); uf(c->d_v); uf(c->d_w);
    uf(c->d_u2); uf(c->d_v2); uf(c->d_w2);
    uf(c->d_fwd); uf(c->d_bwd); uf(c->d_div); uf(c->d_p);
    uf(c->d_wx); uf(c->d_wy); uf(c->d_wz); uf(c->d_omag);
    uf(c->d_solid); uf(c->d_su); uf(c->d_sv); uf(c->d_sw);
    uf(c->d_fox); uf(c->d_foy); uf(c->d_foz);
    uf(c->d_fvx); uf(c->d_fvy); uf(c->d_fvz);
    uf(c->d_nw); uf(c->d_nu); uf(c->d_nv); uf(c->d_nwz);
  }
  delete c;
}

static AngeloAirflowGpuContext *oneapi_airflow_create(const AngeloAirflowDesc *desc)
{
  OneApiState &st = get_oneapi();
  if (!st.ready || !st.q || !desc) return nullptr;
  std::unique_ptr<OneApiAirflowContext, decltype(&oneapi_air_free_ctx)> guard(
      new (std::nothrow) OneApiAirflowContext(), &oneapi_air_free_ctx);
  if (!guard) return nullptr;
  OneApiAirflowContext *c = guard.get();
  try {
    c->desc = *desc;
    c->n3 = size_t(desc->nx) * size_t(desc->ny) * size_t(desc->nz);
    auto af = [&]() -> float * { return sycl::malloc_device<float>(c->n3, *st.q); };
    c->d_u = af(); c->d_v = af(); c->d_w = af();
    c->d_u2 = af(); c->d_v2 = af(); c->d_w2 = af();
    c->d_fwd = af(); c->d_bwd = af(); c->d_div = af(); c->d_p = af();
    c->d_wx = af(); c->d_wy = af(); c->d_wz = af(); c->d_omag = af();
    c->d_solid = sycl::malloc_device<uint8_t>(c->n3, *st.q);
    c->d_su = af(); c->d_sv = af(); c->d_sw = af();
    c->d_fox = af(); c->d_foy = af(); c->d_foz = af();
    c->d_fvx = af(); c->d_fvy = af(); c->d_fvz = af();
    c->d_nw = af(); c->d_nu = af(); c->d_nv = af(); c->d_nwz = af();
    c->h_solid.resize(c->n3, 0u);
    c->h_div.resize(c->n3, 0.0f);
    const bool ok = (c->d_u && c->d_v && c->d_w && c->d_u2 && c->d_v2 && c->d_w2 &&
                     c->d_fwd && c->d_bwd && c->d_div && c->d_p &&
                     c->d_wx && c->d_wy && c->d_wz && c->d_omag &&
                     c->d_solid && c->d_su && c->d_sv && c->d_sw &&
                     c->d_fox && c->d_foy && c->d_foz &&
                     c->d_fvx && c->d_fvy && c->d_fvz &&
                     c->d_nw && c->d_nu && c->d_nv && c->d_nwz);
    if (!ok) {
      return nullptr;
    }
    return reinterpret_cast<AngeloAirflowGpuContext *>(guard.release());
  }
  catch (...) {
    return nullptr;
  }
}

static void oneapi_airflow_destroy(AngeloAirflowGpuContext *gctx)
{
  oneapi_air_free_ctx(reinterpret_cast<OneApiAirflowContext *>(gctx));
}

static int32_t oneapi_airflow_upload_state(AngeloAirflowGpuContext *gctx,
                                           const float *u, const float *v, const float *w,
                                           const float *p, const uint8_t *solid,
                                           const float *su, const float *sv, const float *sw,
                                           const float *fox, const float *foy, const float *foz,
                                           const float *fvx, const float *fvy, const float *fvz,
                                           const float *noz_w, const float *noz_u,
                                           const float *noz_v, const float *noz_wz,
                                           int32_t num_cells)
{
  auto *c = reinterpret_cast<OneApiAirflowContext *>(gctx);
  OneApiState &st = get_oneapi();
  if (!c || !st.ready || !st.q || size_t(num_cells) != c->n3) return -1;
  std::lock_guard<std::mutex> lk(st.mtx);
  try {
    const size_t fb = c->n3 * sizeof(float);
    std::memcpy(c->h_solid.data(), solid, c->n3);
    st.q->memcpy(c->d_u, u, fb); st.q->memcpy(c->d_v, v, fb); st.q->memcpy(c->d_w, w, fb);
    st.q->memcpy(c->d_p, p, fb); st.q->memcpy(c->d_solid, solid, c->n3);
    st.q->memcpy(c->d_su, su, fb); st.q->memcpy(c->d_sv, sv, fb); st.q->memcpy(c->d_sw, sw, fb);
    st.q->memcpy(c->d_fox, fox, fb); st.q->memcpy(c->d_foy, foy, fb); st.q->memcpy(c->d_foz, foz, fb);
    st.q->memcpy(c->d_fvx, fvx, fb); st.q->memcpy(c->d_fvy, fvy, fb); st.q->memcpy(c->d_fvz, fvz, fb);
    st.q->memcpy(c->d_nw, noz_w, fb); st.q->memcpy(c->d_nu, noz_u, fb);
    st.q->memcpy(c->d_nv, noz_v, fb); st.q->memcpy(c->d_nwz, noz_wz, fb);
    st.q->wait_and_throw();
    return 0;
  }
  catch (...) {
    try { st.q->wait(); } catch (...) {}
    return -11;
  }
}

static int32_t oneapi_airflow_step_fluid(AngeloAirflowGpuContext *gctx,
                                         const AngeloAirflowGpuStepArgs *args,
                                         float *out_u, float *out_v, float *out_w, float *out_p,
                                         float *out_max_div, float *out_residual)
{
  auto *c = reinterpret_cast<OneApiAirflowContext *>(gctx);
  OneApiState &st = get_oneapi();
  if (!c || !st.ready || !st.q || !args ||
      args->struct_size != uint32_t(sizeof(AngeloAirflowGpuStepArgs)) ||
      !out_u || !out_v || !out_w || !out_p)
  {
    return -10;
  }
  std::lock_guard<std::mutex> lk(st.mtx);
  try {
    const int32_t nx = c->desc.nx, ny = c->desc.ny, nz = c->desc.nz;
    const float inv_dx = 1.0f / std::max(1e-5f, args->dx);
    OneApiAirParams P{};
    P.nx = nx; P.ny = ny; P.nz = nz;
    P.use_bfecc = args->use_bfecc ? 1 : 0;
    P.color = 0; P.axis = 0;
    P.dt = args->dt; P.dx = args->dx; P.inv_dx = inv_dx; P.inv_2dx = 0.5f * inv_dx;
    P.rho = std::max(1e-4f, args->rho);
    P.vorticity = args->vorticity;
    P.visc_alpha = std::max(0.0f, args->viscosity) * args->dt * inv_dx * inv_dx;
    P.omega = 1.65f;
    P.amb_x = args->ambient_wind[0]; P.amb_y = args->ambient_wind[1]; P.amb_z = args->ambient_wind[2];
    P.project_only = args->project_only ? 1 : 0;

    sycl::range<3> r3{size_t(nz), size_t(ny), size_t(nx)};

    auto advect_one = [&](const float *src, float *dst, float amb_val, int32_t axis) {
      OneApiAirParams Pa = P;
      Pa.axis = axis;
      const float *du = c->d_u, *dv = c->d_v, *dw = c->d_w;
      const uint8_t *dsol = c->d_solid;
      float *dfwd = Pa.use_bfecc ? c->d_fwd : dst;
      st.q->parallel_for(r3, [=](sycl::id<3> tid) {
        int k = int(tid[0]), j = int(tid[1]), i = int(tid[2]);
        int idx = (k * Pa.ny + j) * Pa.nx + i;
        if (sycl_face_solid(dsol, Pa.nx, Pa.ny, Pa.nz, i, j, k, Pa.axis)) { dfwd[idx] = src[idx]; return; }
        float ox = (Pa.axis == 0) ? 0.0f : 0.5f, oy = (Pa.axis == 1) ? 0.0f : 0.5f, oz = (Pa.axis == 2) ? 0.0f : 0.5f;
        float fx = float(i) + ox, fy = float(j) + oy, fz = float(k) + oz;
        float u0 = sycl_air_sample(du, Pa.nx, Pa.ny, Pa.nz, fx, fy - 0.5f, fz - 0.5f);
        float v0 = sycl_air_sample(dv, Pa.nx, Pa.ny, Pa.nz, fx - 0.5f, fy, fz - 0.5f);
        float w0 = sycl_air_sample(dw, Pa.nx, Pa.ny, Pa.nz, fx - 0.5f, fy - 0.5f, fz);
        float mx = fx - 0.5f * Pa.dt * Pa.inv_dx * u0;
        float my = fy - 0.5f * Pa.dt * Pa.inv_dx * v0;
        float mz = fz - 0.5f * Pa.dt * Pa.inv_dx * w0;
        float um = sycl_air_sample(du, Pa.nx, Pa.ny, Pa.nz, mx, my - 0.5f, mz - 0.5f);
        float vm = sycl_air_sample(dv, Pa.nx, Pa.ny, Pa.nz, mx - 0.5f, my, mz - 0.5f);
        float wm = sycl_air_sample(dw, Pa.nx, Pa.ny, Pa.nz, mx - 0.5f, my - 0.5f, mz);
        float bx = fx - Pa.dt * Pa.inv_dx * um - ox;
        float by = fy - Pa.dt * Pa.inv_dx * vm - oy;
        float bz = fz - Pa.dt * Pa.inv_dx * wm - oz;
        if (bx < 0.0f || by < 0.0f || bz < 0.0f || bx > float(Pa.nx - 1) || by > float(Pa.ny - 1) || bz > float(Pa.nz - 1)) {
          dfwd[idx] = amb_val;
        } else {
          dfwd[idx] = sycl_air_sample(src, Pa.nx, Pa.ny, Pa.nz, bx, by, bz);
        }
      });
      if (Pa.use_bfecc) {
        float *dbwd = c->d_bwd;
        const float *cfwd = c->d_fwd;
        st.q->parallel_for(r3, [=](sycl::id<3> tid) {
          int k = int(tid[0]), j = int(tid[1]), i = int(tid[2]);
          int idx = (k * Pa.ny + j) * Pa.nx + i;
          if (sycl_face_solid(dsol, Pa.nx, Pa.ny, Pa.nz, i, j, k, Pa.axis)) { dbwd[idx] = cfwd[idx]; return; }
          float ox = (Pa.axis == 0) ? 0.0f : 0.5f, oy = (Pa.axis == 1) ? 0.0f : 0.5f, oz = (Pa.axis == 2) ? 0.0f : 0.5f;
          float fx = float(i) + ox, fy = float(j) + oy, fz = float(k) + oz;
          float u0 = sycl_air_sample(du, Pa.nx, Pa.ny, Pa.nz, fx, fy - 0.5f, fz - 0.5f);
          float v0 = sycl_air_sample(dv, Pa.nx, Pa.ny, Pa.nz, fx - 0.5f, fy, fz - 0.5f);
          float w0 = sycl_air_sample(dw, Pa.nx, Pa.ny, Pa.nz, fx - 0.5f, fy - 0.5f, fz);
          float mx = fx + 0.5f * Pa.dt * Pa.inv_dx * u0;
          float my = fy + 0.5f * Pa.dt * Pa.inv_dx * v0;
          float mz = fz + 0.5f * Pa.dt * Pa.inv_dx * w0;
          float um = sycl_air_sample(du, Pa.nx, Pa.ny, Pa.nz, mx, my - 0.5f, mz - 0.5f);
          float vm = sycl_air_sample(dv, Pa.nx, Pa.ny, Pa.nz, mx - 0.5f, my, mz - 0.5f);
          float wm = sycl_air_sample(dw, Pa.nx, Pa.ny, Pa.nz, mx - 0.5f, my - 0.5f, mz);
          dbwd[idx] = sycl_air_sample(cfwd, Pa.nx, Pa.ny, Pa.nz,
                                      fx + Pa.dt * Pa.inv_dx * um - ox,
                                      fy + Pa.dt * Pa.inv_dx * vm - oy,
                                      fz + Pa.dt * Pa.inv_dx * wm - oz);
        });
        st.q->parallel_for(r3, [=](sycl::id<3> tid) {
          int k = int(tid[0]), j = int(tid[1]), i = int(tid[2]);
          int idx = (k * Pa.ny + j) * Pa.nx + i;
          if (sycl_face_solid(dsol, Pa.nx, Pa.ny, Pa.nz, i, j, k, Pa.axis)) { dst[idx] = src[idx]; return; }
          float ox = (Pa.axis == 0) ? 0.0f : 0.5f, oy = (Pa.axis == 1) ? 0.0f : 0.5f, oz = (Pa.axis == 2) ? 0.0f : 0.5f;
          float fx = float(i) + ox, fy = float(j) + oy, fz = float(k) + oz;
          float u0 = sycl_air_sample(du, Pa.nx, Pa.ny, Pa.nz, fx, fy - 0.5f, fz - 0.5f);
          float v0 = sycl_air_sample(dv, Pa.nx, Pa.ny, Pa.nz, fx - 0.5f, fy, fz - 0.5f);
          float w0 = sycl_air_sample(dw, Pa.nx, Pa.ny, Pa.nz, fx - 0.5f, fy - 0.5f, fz);
          float mx = fx - 0.5f * Pa.dt * Pa.inv_dx * u0;
          float my = fy - 0.5f * Pa.dt * Pa.inv_dx * v0;
          float mz = fz - 0.5f * Pa.dt * Pa.inv_dx * w0;
          float um = sycl_air_sample(du, Pa.nx, Pa.ny, Pa.nz, mx, my - 0.5f, mz - 0.5f);
          float vm = sycl_air_sample(dv, Pa.nx, Pa.ny, Pa.nz, mx - 0.5f, my, mz - 0.5f);
          float wm = sycl_air_sample(dw, Pa.nx, Pa.ny, Pa.nz, mx - 0.5f, my - 0.5f, mz);
          float bx = fx - Pa.dt * Pa.inv_dx * um - ox;
          float by = fy - Pa.dt * Pa.inv_dx * vm - oy;
          float bz = fz - Pa.dt * Pa.inv_dx * wm - oz;
          if (bx < 0.0f || by < 0.0f || bz < 0.0f || bx > float(Pa.nx - 1) || by > float(Pa.ny - 1) || bz > float(Pa.nz - 1)) {
            dst[idx] = cfwd[idx];
            return;
          }
          float lo = 0.0f, hi = 0.0f;
          sycl_air_minmax(src, Pa.nx, Pa.ny, Pa.nz, bx, by, bz, lo, hi);
          dst[idx] = sycl_air_clamp(cfwd[idx] + 0.5f * (src[idx] - dbwd[idx]), lo, hi);
        });
      }
    };

    auto diffuse_one = [&](float *&vel, float *&tmp, int32_t axis) {
      OneApiAirParams Pa = P;
      Pa.axis = axis;
      const float *rhs = vel;
      float *cur = vel, *dst = tmp;
      const uint8_t *dsol = c->d_solid;
      for (int it = 0; it < 6; ++it) {
        const float *ccur = cur;
        float *cdst = dst;
        st.q->parallel_for(r3, [=](sycl::id<3> tid) {
          int k = int(tid[0]), j = int(tid[1]), i = int(tid[2]);
          int sy = Pa.nx, sz = Pa.nx * Pa.ny, idx = k * sz + j * sy + i;
          if (i <= 0 || j <= 0 || k <= 0 || i >= Pa.nx - 1 || j >= Pa.ny - 1 || k >= Pa.nz - 1 ||
              sycl_face_solid(dsol, Pa.nx, Pa.ny, Pa.nz, i, j, k, Pa.axis)) {
            cdst[idx] = ccur[idx];
            return;
          }
          float sum_n = 0.0f, cnt = 0.0f;
          if (!sycl_face_solid(dsol, Pa.nx, Pa.ny, Pa.nz, i + 1, j, k, Pa.axis)) { sum_n += ccur[idx + 1]; cnt += 1.0f; }
          if (!sycl_face_solid(dsol, Pa.nx, Pa.ny, Pa.nz, i - 1, j, k, Pa.axis)) { sum_n += ccur[idx - 1]; cnt += 1.0f; }
          if (!sycl_face_solid(dsol, Pa.nx, Pa.ny, Pa.nz, i, j + 1, k, Pa.axis)) { sum_n += ccur[idx + sy]; cnt += 1.0f; }
          if (!sycl_face_solid(dsol, Pa.nx, Pa.ny, Pa.nz, i, j - 1, k, Pa.axis)) { sum_n += ccur[idx - sy]; cnt += 1.0f; }
          if (!sycl_face_solid(dsol, Pa.nx, Pa.ny, Pa.nz, i, j, k + 1, Pa.axis)) { sum_n += ccur[idx + sz]; cnt += 1.0f; }
          if (!sycl_face_solid(dsol, Pa.nx, Pa.ny, Pa.nz, i, j, k - 1, Pa.axis)) { sum_n += ccur[idx - sz]; cnt += 1.0f; }
          cdst[idx] = (rhs[idx] + Pa.visc_alpha * sum_n) / (1.0f + Pa.visc_alpha * cnt);
        });
        if (it == 0) { cur = dst; dst = c->d_fwd; }
        else { std::swap(cur, dst); }
      }
      if (cur != vel) {
        if (cur == tmp) std::swap(vel, tmp);
        else std::swap(vel, c->d_fwd);
      }
    };

    const int32_t subs = P.project_only ? 1 : std::max(1, std::min(128, args->substeps));
    const int32_t piters = std::max(8, std::min(120, args->pressure_iters));
    for (int32_t sub = 0; sub < subs; ++sub) {
      if (!P.project_only) {
        advect_one(c->d_u, c->d_u2, P.amb_x, 0);
        advect_one(c->d_v, c->d_v2, P.amb_y, 1);
        advect_one(c->d_w, c->d_w2, P.amb_z, 2);
        std::swap(c->d_u, c->d_u2); std::swap(c->d_v, c->d_v2); std::swap(c->d_w, c->d_w2);
        if (P.visc_alpha > 1e-8f) {
          diffuse_one(c->d_u, c->d_u2, 0);
          diffuse_one(c->d_v, c->d_v2, 1);
          diffuse_one(c->d_w, c->d_w2, 2);
        }
      }
      {
        float *du = c->d_u, *dv = c->d_v, *dw = c->d_w;
        const uint8_t *dsol = c->d_solid;
        const float *su = c->d_su, *sv = c->d_sv, *sw = c->d_sw;
        const float *fox = c->d_fox, *foy = c->d_foy, *foz = c->d_foz;
        const float *fvx = c->d_fvx, *fvy = c->d_fvy, *fvz = c->d_fvz;
        const float *nw = c->d_nw, *nu = c->d_nu, *nv = c->d_nv, *nwz = c->d_nwz;
        st.q->parallel_for(r3, [=](sycl::id<3> tid) {
          int k = int(tid[0]), j = int(tid[1]), i = int(tid[2]);
          int sy = P.nx, sz = P.nx * P.ny, idx = k * sz + j * sy + i;
          if (dsol[idx]) { du[idx] = su[idx]; dv[idx] = sv[idx]; dw[idx] = sw[idx]; return; }
          if (P.project_only == 0) {
            if (i == 0 || j == 0 || k == 0 || i == P.nx - 1 || j == P.ny - 1 || k == P.nz - 1) {
              du[idx] = P.amb_x + (du[idx] - P.amb_x) * 0.85f;
              dv[idx] = P.amb_y + (dv[idx] - P.amb_y) * 0.85f;
              dw[idx] = P.amb_z + (dw[idx] - P.amb_z) * 0.85f;
            }
            if (nw[idx] > 1e-6f) {
              float a = sycl_air_clamp(nw[idx], 0.0f, 1.0f);
              du[idx] += a * (nu[idx] - du[idx]);
              dv[idx] += a * (nv[idx] - dv[idx]);
              dw[idx] += a * (nwz[idx] - dw[idx]);
            }
          }
          if (i > 0 && dsol[idx - 1]) du[idx] = su[idx - 1];
          else { float ox = sycl_air_clamp(fox[idx], 0.0f, 1.0f); if (ox < 0.9999f) du[idx] = ox * du[idx] + (1.0f - ox) * fvx[idx]; }
          if (j > 0 && dsol[idx - sy]) dv[idx] = sv[idx - sy];
          else { float oy = sycl_air_clamp(foy[idx], 0.0f, 1.0f); if (oy < 0.9999f) dv[idx] = oy * dv[idx] + (1.0f - oy) * fvy[idx]; }
          if (k > 0 && dsol[idx - sz]) dw[idx] = sw[idx - sz];
          else { float oz = sycl_air_clamp(foz[idx], 0.0f, 1.0f); if (oz < 0.9999f) dw[idx] = oz * dw[idx] + (1.0f - oz) * fvz[idx]; }
        });
      }
      if (!P.project_only && P.vorticity > 1e-5f) {
        float *du = c->d_u, *dv = c->d_v, *dw = c->d_w;
        const uint8_t *dsol = c->d_solid;
        const float *fox = c->d_fox, *foy = c->d_foy, *foz = c->d_foz;
        float *wx = c->d_wx, *wy = c->d_wy, *wz = c->d_wz, *omag = c->d_omag;
        st.q->parallel_for(r3, [=](sycl::id<3> tid) {
          int k = int(tid[0]), j = int(tid[1]), i = int(tid[2]);
          int sy = P.nx, sz = P.nx * P.ny, idx = k * sz + j * sy + i;
          if (i <= 0 || j <= 0 || k <= 0 || i >= P.nx - 1 || j >= P.ny - 1 || k >= P.nz - 1 || dsol[idx]) {
            wx[idx] = wy[idx] = wz[idx] = omag[idx] = 0.0f; return;
          }
          auto uc = [&](int q) { return 0.5f * (du[q] + du[q + 1]); };
          auto vc = [&](int q) { return 0.5f * (dv[q] + dv[q + sy]); };
          auto wc = [&](int q) { return 0.5f * (dw[q] + dw[q + sz]); };
          float ox = P.inv_2dx * ((wc(idx + sy) - wc(idx - sy)) - (vc(idx + sz) - vc(idx - sz)));
          float oy = P.inv_2dx * ((uc(idx + sz) - uc(idx - sz)) - (wc(idx + 1) - wc(idx - 1)));
          float oz = P.inv_2dx * ((vc(idx + 1) - vc(idx - 1)) - (uc(idx + sy) - uc(idx - sy)));
          wx[idx] = ox; wy[idx] = oy; wz[idx] = oz;
          omag[idx] = sycl::sqrt(ox * ox + oy * oy + oz * oz);
        });
        st.q->parallel_for(r3, [=](sycl::id<3> tid) {
          int k = int(tid[0]), j = int(tid[1]), i = int(tid[2]);
          if (i <= 1 || j <= 1 || k <= 1 || i >= P.nx - 2 || j >= P.ny - 2 || k >= P.nz - 2) return;
          int sy = P.nx, sz = P.nx * P.ny, idx = k * sz + j * sy + i;
          if (dsol[idx]) return;
          float gx = P.inv_2dx * (omag[idx + 1] - omag[idx - 1]);
          float gy = P.inv_2dx * (omag[idx + sy] - omag[idx - sy]);
          float gz = P.inv_2dx * (omag[idx + sz] - omag[idx - sz]);
          float gl = sycl::sqrt(gx * gx + gy * gy + gz * gz) + 1e-6f;
          float nxv = gx / gl, nyv = gy / gl, nzv = gz / gl, eps = P.vorticity * P.dx * P.dt;
          if (!dsol[idx - 1] && fox[idx] > 0.05f) du[idx] += fox[idx] * sycl_air_clamp(eps * (nyv * wz[idx] - nzv * wy[idx]), -8.0f, 8.0f);
          if (!dsol[idx - sy] && foy[idx] > 0.05f) dv[idx] += foy[idx] * sycl_air_clamp(eps * (nzv * wx[idx] - nxv * wz[idx]), -8.0f, 8.0f);
          if (!dsol[idx - sz] && foz[idx] > 0.05f) dw[idx] += foz[idx] * sycl_air_clamp(eps * (nxv * wy[idx] - nyv * wx[idx]), -8.0f, 8.0f);
        });
      }
      {
        const float *du = c->d_u, *dv = c->d_v, *dw = c->d_w;
        const uint8_t *dsol = c->d_solid;
        float *ddiv = c->d_div, *dp = c->d_p;
        st.q->parallel_for(r3, [=](sycl::id<3> tid) {
          int k = int(tid[0]), j = int(tid[1]), i = int(tid[2]);
          int sy = P.nx, sz = P.nx * P.ny, idx = k * sz + j * sy + i;
          if (i <= 0 || j <= 0 || k <= 0 || i >= P.nx - 1 || j >= P.ny - 1 || k >= P.nz - 1 || dsol[idx]) {
            ddiv[idx] = 0.0f; dp[idx] = 0.0f; return;
          }
          ddiv[idx] = P.inv_dx * ((du[idx + 1] - du[idx]) + (dv[idx + sy] - dv[idx]) + (dw[idx + sz] - dw[idx]));
        });
      }
      const float *ddiv = c->d_div;
      const uint8_t *dsol = c->d_solid;
      const float *fox = c->d_fox, *foy = c->d_foy, *foz = c->d_foz;
      float *dp = c->d_p;
      const float rhs_scale = (P.rho * P.dx * P.dx) / std::max(1e-6f, P.dt);
      for (int32_t it = 0; it < piters; ++it) {
        for (int32_t col = 0; col < 2; ++col) {
          st.q->parallel_for(r3, [=](sycl::id<3> tid) {
            int k = int(tid[0]), j = int(tid[1]), i = int(tid[2]);
            if (i <= 0 || j <= 0 || k <= 0 || i >= P.nx - 1 || j >= P.ny - 1 || k >= P.nz - 1) return;
            if (((i + j + k) & 1) != col) return;
            int sy = P.nx, sz = P.nx * P.ny, idx = k * sz + j * sy + i;
            if (dsol[idx]) { dp[idx] = 0.0f; return; }
            float wxp = dsol[idx + 1] ? 0.0f : sycl_air_clamp(fox[idx + 1], 0.0f, 1.0f);
            float wxm = dsol[idx - 1] ? 0.0f : sycl_air_clamp(fox[idx], 0.0f, 1.0f);
            float wyp = dsol[idx + sy] ? 0.0f : sycl_air_clamp(foy[idx + sy], 0.0f, 1.0f);
            float wym = dsol[idx - sy] ? 0.0f : sycl_air_clamp(foy[idx], 0.0f, 1.0f);
            float wzp = dsol[idx + sz] ? 0.0f : sycl_air_clamp(foz[idx + sz], 0.0f, 1.0f);
            float wzm = dsol[idx - sz] ? 0.0f : sycl_air_clamp(foz[idx], 0.0f, 1.0f);
            float wsum = wxp + wxm + wyp + wym + wzp + wzm;
            if (wsum < 1e-6f) { dp[idx] = 0.0f; return; }
            float psum = wxp * dp[idx + 1] + wxm * dp[idx - 1] +
                         wyp * dp[idx + sy] + wym * dp[idx - sy] +
                         wzp * dp[idx + sz] + wzm * dp[idx - sz];
            float p_gs = (psum - ddiv[idx] * rhs_scale) / wsum;
            dp[idx] = dp[idx] + P.omega * (p_gs - dp[idx]);
          });
        }
      }
      {
        float *du = c->d_u, *dv = c->d_v, *dw = c->d_w;
        const float *su = c->d_su, *sv = c->d_sv, *sw = c->d_sw;
        const float *fvx = c->d_fvx, *fvy = c->d_fvy, *fvz = c->d_fvz;
        const float grad_scale = P.dt / std::max(1e-6f, P.rho * P.dx);
        st.q->parallel_for(r3, [=](sycl::id<3> tid) {
          int k = int(tid[0]), j = int(tid[1]), i = int(tid[2]);
          if (i <= 0 || j <= 0 || k <= 0) return;
          int sy = P.nx, sz = P.nx * P.ny, idx = k * sz + j * sy + i;
          if (dsol[idx]) { du[idx] = su[idx]; dv[idx] = sv[idx]; dw[idx] = sw[idx]; return; }
          if (j < P.ny - 1 && k < P.nz - 1) {
            if (!dsol[idx - 1]) {
              float wx = sycl_air_clamp(fox[idx], 0.0f, 1.0f);
              if (wx <= 1e-6f) du[idx] = fvx[idx];
              else du[idx] -= wx * grad_scale * (dp[idx] - dp[idx - 1]);
            } else du[idx] = su[idx - 1];
          }
          if (i < P.nx - 1 && k < P.nz - 1) {
            if (!dsol[idx - sy]) {
              float wy = sycl_air_clamp(foy[idx], 0.0f, 1.0f);
              if (wy <= 1e-6f) dv[idx] = fvy[idx];
              else dv[idx] -= wy * grad_scale * (dp[idx] - dp[idx - sy]);
            } else dv[idx] = sv[idx - sy];
          }
          if (i < P.nx - 1 && j < P.ny - 1) {
            if (!dsol[idx - sz]) {
              float wz = sycl_air_clamp(foz[idx], 0.0f, 1.0f);
              if (wz <= 1e-6f) dw[idx] = fvz[idx];
              else dw[idx] -= wz * grad_scale * (dp[idx] - dp[idx - sz]);
            } else dw[idx] = sw[idx - sz];
          }
        });
      }
    }

    const size_t fb = c->n3 * sizeof(float);
    st.q->memcpy(out_u, c->d_u, fb);
    st.q->memcpy(out_v, c->d_v, fb);
    st.q->memcpy(out_w, c->d_w, fb);
    st.q->memcpy(out_p, c->d_p, fb);
    st.q->memcpy(c->h_div.data(), c->d_div, fb);
    st.q->wait_and_throw();

    const size_t sy = size_t(nx), sz = size_t(nx) * size_t(ny);
    float max_d = 0.0f;
    double rhs2 = 0.0, res2 = 0.0;
    for (int32_t k = 1; k < nz - 1; ++k) {
      for (int32_t j = 1; j < ny - 1; ++j) {
        for (int32_t i = 1; i < nx - 1; ++i) {
          const size_t idx = size_t(k) * sz + size_t(j) * sy + size_t(i);
          if (c->h_solid[idx]) continue;
          const float pd = P.inv_dx * ((out_u[idx + 1] - out_u[idx]) +
                                       (out_v[idx + sy] - out_v[idx]) +
                                       (out_w[idx + sz] - out_w[idx]));
          const float ad = std::fabs(pd);
          if (ad > max_d) max_d = ad;
          rhs2 += double(c->h_div[idx]) * double(c->h_div[idx]);
          res2 += double(pd) * double(pd);
        }
      }
    }
    if (out_max_div) *out_max_div = max_d;
    if (out_residual) {
      *out_residual = (rhs2 > 1e-12) ? float(std::sqrt(res2 / rhs2))
                                     : (max_d > 1e-5f ? float(std::sqrt(res2)) : 0.0f);
    }
    return 0;
  }
  catch (...) {
    try { st.q->wait(); } catch (...) {}
    return -14;
  }
}

static const AngeloAirflowBackendVTable kOneApiAirflowVTable = {
    ANGELO_AIRFLOW_VTABLE_ABI_VERSION,
    uint32_t(sizeof(AngeloAirflowBackendVTable)),
    ANGELO_GPUSIM_BACKEND_ONEAPI,
    oneapi_airflow_create,
    oneapi_airflow_destroy,
    oneapi_airflow_upload_state,
    oneapi_airflow_step_fluid,
};

}  // namespace

extern "C" {

static const AngeloGpuSimBackendVTable kOneApiVTable = {
    ANGELO_GPUSIM_VTABLE_ABI_VERSION,
    static_cast<uint32_t>(sizeof(AngeloGpuSimBackendVTable)),
    oneapi_available,
    oneapi_purge_pool,
    oneapi_pool_stats,
    oneapi_smoke,
    oneapi_liquid,
    oneapi_erosion,
    oneapi_proctex,
    nullptr, /* mpm falls back to multi-core CPU when not overridden */
    oneapi_xpbd_strands,
    oneapi_crowd_rvo,
    oneapi_geodesic_voxel,
    oneapi_retopo_smooth,
    nullptr, /* uv_pack falls back to parallel 64-bit bitmask CPU */
    oneapi_proc_dag,
    oneapi_whitewater,
    oneapi_pbr_dirty_tiles,
    oneapi_snow_tracks,
};

ANGELO_GPUSIM_API const AngeloGpuSimBackendVTable *angelo_gpu_sim_oneapi_get_vtable_v3(void)
{
  return &kOneApiVTable;
}

/* Sparse APIC & BFECC Steam are not yet implemented in SYCL; return nullptr so
 * plugin loader & angelo_apic_backend_caps report truthful CPU fallback on Intel oneAPI. */
ANGELO_GPUSIM_API const AngeloApicBackendVTable *angelo_gpu_sim_oneapi_get_apic_vtable_v1(void)
{
  return nullptr;
}

/* Intel oneAPI / SYCL 2020 Coupled Airflow backend vtable (v3 parity). */
ANGELO_GPUSIM_API const AngeloAirflowBackendVTable *angelo_gpu_sim_oneapi_get_airflow_vtable_v3(void)
{
  return get_oneapi().ready ? &kOneApiAirflowVTable : nullptr;
}

}  // extern "C"

#endif  /* ANGELO_GPUSIM_HAS_ONEAPI */
