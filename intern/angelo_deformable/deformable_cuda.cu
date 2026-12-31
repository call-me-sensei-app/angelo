/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 * SPDX-License-Identifier: GPL-2.0-or-later
 *
 * Full native NVIDIA CUDA backend for Angelo deformable physics, 113K learned
 * neural optimizer, moving-body BVH + DAT projection, and clean-room GPU
 * meshlet-knn VT+EE broadphase (MIT-licensed algorithm by
 * LuckyIYI/fast-collision-detection; see THIRD_PARTY_NOTICES.md). */

#include "deformable_internal.h"

#include <cuda_fp16.h>
#include <cuda_runtime.h>
#include <mma.h>

#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <new>

namespace angelo_def {

namespace {

struct __align__(16) CudaBox16 {
  __half minx, miny, minz, pad0;
  __half maxx, maxy, maxz, pad1;
};

struct CudaMeshletParams {
  int32_t num_verts, num_tris, num_edges;
  int32_t num_meshlets, num_superboxes, num_edge_meshlets, num_edge_superboxes;
  int32_t max_vt_pairs, max_ee_pairs, force_rebuild;
  float radius, broad_r, cfl_thresh2;
};

struct CudaStepParams {
  int32_t num_verts, num_tris, num_hinges, num_edges, num_stitches, num_tets;
  int32_t col_num_tris, col_bvh_nodes, max_vt_pairs, max_ee_pairs;
  int32_t init_mode, soft_attach, self_collision, enable_dat, has_floor, joint_body_dat, has_prev_col;
  float sub_dt, inv_dt2, damp;
  float tri_ke, tri_ka, bend_k, tet_mu, tet_lam, stitch_k, attach_k;
  float gx, gy, gz, wx, wy, wz;
  float body_thickness, body_stiffness, body_friction;
  float self_thickness, self_stiffness, dat_gamma, floor_z, max_log_scale, inv_substeps;
  int32_t use_tri_ortho;
  float bend_nonlinear;
  float self_friction;
  float attach_max_force;
  float chebyshev_omega;
  float strain_limit;
  int32_t grab_count;
  float grab_tx, grab_ty, grab_tz;
  float grab_k, grab_max_f;
  int32_t has_anchor_weights;
  float settle_damping;
  float vel_sleep_eps;
};

template<typename T>
inline T *cu_alloc(size_t count, const T *init = nullptr) {
  T *ptr = nullptr;
  size_t bytes = std::max<size_t>(16, count * sizeof(T));
  if (cudaMalloc(&ptr, bytes) != cudaSuccess) return nullptr;
  if (init && count > 0) {
    if (cudaMemcpy(ptr, init, count * sizeof(T), cudaMemcpyHostToDevice) != cudaSuccess) {
      cudaFree(ptr);
      return nullptr;
    }
  } else {
    if (cudaMemset(ptr, 0, bytes) != cudaSuccess) {
      cudaFree(ptr);
      return nullptr;
    }
  }
  return ptr;
}

__device__ inline float3 ld3(const float *p, int i) {
  int b = i * 3;
  return make_float3(p[b], p[b + 1], p[b + 2]);
}

__device__ inline void st3(float *p, int i, float3 v) {
  int b = i * 3;
  p[b] = v.x; p[b + 1] = v.y; p[b + 2] = v.z;
}

__device__ inline float dot3d(float3 a, float3 b) { return a.x * b.x + a.y * b.y + a.z * b.z; }
__device__ inline float3 sub3d(float3 a, float3 b) { return make_float3(a.x - b.x, a.y - b.y, a.z - b.z); }
__device__ inline float3 add3d(float3 a, float3 b) { return make_float3(a.x + b.x, a.y + b.y, a.z + b.z); }
__device__ inline float3 mul3d(float3 a, float s) { return make_float3(a.x * s, a.y * s, a.z * s); }
__device__ inline float3 neg3d(float3 a) { return make_float3(-a.x, -a.y, -a.z); }
__device__ inline float len3d(float3 a) { return sqrtf(dot3d(a, a)); }
__device__ inline float3 cross3d(float3 a, float3 b) {
  return make_float3(a.y * b.z - a.z * b.y, a.z * b.x - a.x * b.z, a.x * b.y - a.y * b.x);
}

__device__ inline void atomic_add_v3d(float *grad, int vid, float3 v) {
  int b = vid * 3;
  atomicAdd(&grad[b + 0], v.x);
  atomicAdd(&grad[b + 1], v.y);
  atomicAdd(&grad[b + 2], v.z);
}

__device__ inline void atomic_min_nonneg_f(uint32_t *addr, float val) {
  atomicMin(addr, __float_as_uint(fmaxf(val, 0.0f)));
}

__device__ inline float3 to_yup(float3 v) { return make_float3(v.x, v.z, -v.y); }
__device__ inline float3 from_yup(float3 v) { return make_float3(v.x, -v.z, v.y); }
__device__ inline float clampf(float v, float lo, float hi) { return fminf(hi, fmaxf(lo, v)); }
__device__ inline float soft_clip(float x) { return 10.0f * tanhf(clampf(x * 0.1f, -15.0f, 15.0f)); }
__device__ inline float silu_f(float x) { return x / (1.0f + expf(-clampf(x, -40.0f, 40.0f))); }
__device__ inline float gelu_f(float x) { return 0.5f * x * (1.0f + erff(x * 0.7071067811865475f)); }

__device__ inline float3 closest_point_trid(float3 a, float3 b, float3 c, float3 p, float3 &bary) {
  float3 ab = sub3d(b, a), ac = sub3d(c, a), bc = sub3d(c, b);
  float l_ab = dot3d(ab, ab), l_ac = dot3d(ac, ac), l_bc = dot3d(bc, bc);
  float max_e2 = fmaxf(l_ab, fmaxf(l_ac, l_bc));
  if (max_e2 <= 1e-24f) { bary = make_float3(1.0f, 0.0f, 0.0f); return a; }
  float3 cr = cross3d(ab, ac);
  if (dot3d(cr, cr) <= 1e-12f * max_e2 * max_e2) {
    if (l_ab >= l_ac && l_ab >= l_bc) {
      float t = clampf(dot3d(sub3d(p, a), ab) / l_ab, 0.0f, 1.0f);
      bary = make_float3(1.0f - t, t, 0.0f);
      return add3d(a, mul3d(ab, t));
    }
    if (l_ac >= l_bc) {
      float t = clampf(dot3d(sub3d(p, a), ac) / l_ac, 0.0f, 1.0f);
      bary = make_float3(1.0f - t, 0.0f, t);
      return add3d(a, mul3d(ac, t));
    }
    float t = clampf(dot3d(sub3d(p, b), bc) / l_bc, 0.0f, 1.0f);
    bary = make_float3(0.0f, 1.0f - t, t);
    return add3d(b, mul3d(bc, t));
  }
  float3 ap = sub3d(p, a);
  float d1 = dot3d(ab, ap), d2 = dot3d(ac, ap);
  if (d1 <= 0.0f && d2 <= 0.0f) { bary = make_float3(1.0f, 0.0f, 0.0f); return a; }
  float3 bp = sub3d(p, b);
  float d3 = dot3d(ab, bp), d4 = dot3d(ac, bp);
  if (d3 >= 0.0f && d4 <= d3) { bary = make_float3(0.0f, 1.0f, 0.0f); return b; }
  float vc = d1 * d4 - d3 * d2;
  if (vc <= 0.0f && d1 >= 0.0f && d3 <= 0.0f) {
    float v = d1 / fmaxf(d1 - d3, 1e-30f);
    bary = make_float3(1.0f - v, v, 0.0f);
    return add3d(a, mul3d(ab, v));
  }
  float3 cp = sub3d(p, c);
  float d5 = dot3d(ab, cp), d6 = dot3d(ac, cp);
  if (d6 >= 0.0f && d5 <= d6) { bary = make_float3(0.0f, 0.0f, 1.0f); return c; }
  float vb = d5 * d2 - d1 * d6;
  if (vb <= 0.0f && d2 >= 0.0f && d6 <= 0.0f) {
    float w = d2 / fmaxf(d2 - d6, 1e-30f);
    bary = make_float3(1.0f - w, 0.0f, w);
    return add3d(a, mul3d(ac, w));
  }
  float va = d3 * d6 - d5 * d4;
  if (va <= 0.0f && (d4 - d3) >= 0.0f && (d5 - d6) >= 0.0f) {
    float w = (d4 - d3) / fmaxf((d4 - d3) + (d5 - d6), 1e-30f);
    bary = make_float3(0.0f, 1.0f - w, w);
    return add3d(b, mul3d(bc, w));
  }
  float denom = 1.0f / fmaxf(va + vb + vc, 1e-30f);
  float v = vb * denom, w = vc * denom;
  bary = make_float3(1.0f - v - w, v, w);
  return add3d(add3d(a, mul3d(ab, v)), mul3d(ac, w));
}

__device__ inline void closest_ee_d(float3 a, float3 b, float3 c, float3 d, float &s, float &t) {
  float3 d1 = sub3d(b, a), d2 = sub3d(d, c), r = sub3d(a, c);
  float e1 = dot3d(d1, d1), e2 = dot3d(d2, d2), f = dot3d(d2, r);
  if (e1 <= 1e-18f && e2 <= 1e-18f) { s = 0.0f; t = 0.0f; return; }
  if (e1 <= 1e-18f) { s = 0.0f; t = clampf(f / e2, 0.0f, 1.0f); return; }
  float cv = dot3d(d1, r);
  if (e2 <= 1e-18f) { t = 0.0f; s = clampf(-cv / e1, 0.0f, 1.0f); return; }
  float bv = dot3d(d1, d2);
  float denom = e1 * e2 - bv * bv;
  s = (denom > 1e-7f * e1 * e2) ? clampf((bv * f - cv * e2) / denom, 0.0f, 1.0f) : 0.0f;
  t = (bv * s + f) / e2;
  if (t < 0.0f) { t = 0.0f; s = clampf(-cv / e1, 0.0f, 1.0f); }
  else if (t > 1.0f) { t = 1.0f; s = clampf((bv - cv) / e1, 0.0f, 1.0f); }
}

__device__ inline float box_dist_sq_cu(const BvhNode &nd, float3 p) {
  float dx = fmaxf(0.0f, fmaxf(nd.bmin[0] - p.x, p.x - nd.bmax[0]));
  float dy = fmaxf(0.0f, fmaxf(nd.bmin[1] - p.y, p.y - nd.bmax[1]));
  float dz = fmaxf(0.0f, fmaxf(nd.bmin[2] - p.z, p.z - nd.bmax[2]));
  return dx * dx + dy * dy + dz * dz;
}

__device__ inline float contact_load_cu(float dist, float radius, float stiffness) {
  float pen = fmaxf(radius - dist, 0.0f);
  return (pen > 0.0f) ? (stiffness * (pen / fmaxf(radius, 1e-6f)) * pen) : 0.0f;
}

__device__ inline float3 friction_grad_cu(float3 rel, float3 normal, float load, float eps) {
  float3 tang = sub3d(rel, mul3d(normal, dot3d(rel, normal)));
  float d = len3d(tang);
  if (d <= 1e-10f || load <= 0.0f) return make_float3(0.0f, 0.0f, 0.0f);
  float ratio = fminf(d / fmaxf(eps, 1e-6f), 1.0f);
  float deriv = (d < eps) ? (load * ratio * (2.0f - ratio)) : load;
  float3 g = mul3d(tang, deriv / d);
  return sub3d(g, mul3d(normal, dot3d(g, normal)));
}

__device__ inline float plane_truncation_cu(float3 pos, float3 delta, float3 normal, float3 plane_pt, float gamma, float eps) {
  float dn = dot3d(delta, normal);
  if (dn >= -1e-12f) return 1.0f;
  float gap = dot3d(sub3d(pos, plane_pt), normal);
  if (gap <= eps) return 0.0f;
  return clampf(gamma * (gap - eps) / (-dn), 0.0f, 1.0f);
}

__device__ inline __half h_min(float v) {
  float c = clampf(v, -65504.0f, 65504.0f);
  return __float2half_rd(c);
}

__device__ inline __half h_max(float v) {
  float c = clampf(v, -65504.0f, 65504.0f);
  return __float2half_ru(c);
}

__device__ inline bool box16_contains_pt(CudaBox16 b, float3 p) {
  return p.x >= __half2float(b.minx) && p.x <= __half2float(b.maxx) &&
         p.y >= __half2float(b.miny) && p.y <= __half2float(b.maxy) &&
         p.z >= __half2float(b.minz) && p.z <= __half2float(b.maxz);
}

__device__ inline bool box16_overlaps_seg(CudaBox16 b, float3 pa, float3 pb) {
  float3 slo = make_float3(fminf(pa.x, pb.x), fminf(pa.y, pb.y), fminf(pa.z, pb.z));
  float3 shi = make_float3(fmaxf(pa.x, pb.x), fmaxf(pa.y, pb.y), fmaxf(pa.z, pb.z));
  return !(shi.x < __half2float(b.minx) || slo.x > __half2float(b.maxx) ||
           shi.y < __half2float(b.miny) || slo.y > __half2float(b.maxy) ||
           shi.z < __half2float(b.minz) || slo.z > __half2float(b.maxz));
}

__device__ inline bool is_excluded_cu(int idx, int cand, const int32_t *excl_off, const int32_t *excl_ids) {
  int beg = excl_off[idx], end = excl_off[idx + 1];
  for (int k = beg; k < end; ++k) {
    if (excl_ids[k] == cand) return true;
  }
  return false;
}

__device__ inline void cu_insert_topk4(int idx, float d2, int best_id[4], float best_d2[4]) {
  for (int i = 0; i < 4; ++i) {
    if (best_id[i] == idx) {
      if (d2 < best_d2[i]) best_d2[i] = d2;
      return;
    }
  }
  if (d2 > best_d2[3] + 1e-10f) return;
  if (fabsf(d2 - best_d2[3]) <= 1e-10f && (best_id[3] >= 0 && idx >= best_id[3])) return;
  int p = 3;
  while (p > 0) {
    bool better = (d2 < best_d2[p - 1] - 1e-10f) ||
                  (fabsf(d2 - best_d2[p - 1]) <= 1e-10f && (best_id[p - 1] < 0 || idx < best_id[p - 1]));
    if (!better) break;
    best_d2[p] = best_d2[p - 1];
    best_id[p] = best_id[p - 1];
    --p;
  }
  best_d2[p] = d2;
  best_id[p] = idx;
}

/* ==================== 1. Predict & Body BVH ==================== */

__global__ void cu_predict_step(
    CudaStepParams u, const float *x, float *x_prev_sub, float *x_inert,
    const float *vel, const float *prev_vel, const uint8_t *pinned, const float *pin_targets,
    float *x_cand) {
  int i = blockIdx.x * blockDim.x + threadIdx.x;
  if (i >= u.num_verts) return;
  float3 xi = ld3(x, i);
  st3(x_prev_sub, i, xi);
  float3 vi = mul3d(ld3(vel, i), u.damp);
  float3 pv = ld3(prev_vel, i);
  float3 inert = add3d(xi, mul3d(vi, u.sub_dt));
  float3 target = inert;
  if (u.init_mode == 2) {
    target = add3d(inert, mul3d(make_float3(u.gx, u.gy, u.gz), u.sub_dt * u.sub_dt));
  } else if (u.init_mode == 1 || u.init_mode == 3) {
    float gstep = fabsf(u.gz) * u.sub_dt * u.sub_dt;
    float dz = clampf((pv.z - vi.z) * u.sub_dt, 0.0f, gstep);
    target.z = (u.init_mode == 3) ? (inert.z + 0.5f * (u.gz * u.sub_dt * u.sub_dt - dz)) : (inert.z - dz);
  }
  if (u.soft_attach == 0 && pinned[i] != 0) {
    float3 pt = ld3(pin_targets, i);
    inert = pt;
    target = pt;
  } else if (u.has_floor != 0 && target.z < u.floor_z) {
    target.z = u.floor_z;
  }
  st3(x_inert, i, inert);
  st3(x_cand, i, target);
}

__global__ void cu_body_bvh_query(
    CudaStepParams u, const float *pos, const BvhNode *nodes, const int32_t *tri_order,
    const int32_t *col_tris, const float *col_verts, const float *col_prev_verts,
    float *body_pts, float *body_nrm, float *body_disp, uint8_t *body_valid) {
  int vi = blockIdx.x * blockDim.x + threadIdx.x;
  if (vi >= u.num_verts) return;
  body_valid[vi] = 0;
  if (u.col_bvh_nodes <= 0 || u.col_num_tris <= 0) return;

  float3 p = ld3(pos, vi);
  float max_r = fmaxf(u.body_thickness * 3.0f, 0.02f);
  float best_d2 = max_r * max_r;
  int best_tri = -1;
  float3 best_pt = make_float3(0.0f, 0.0f, 0.0f);
  float3 best_bary = make_float3(1.0f, 0.0f, 0.0f);

  int stack[128];
  int sp = 0;
  stack[sp++] = 0;
  while (sp > 0) {
    BvhNode nd = nodes[stack[--sp]];
    if (box_dist_sq_cu(nd, p) >= best_d2) continue;
    if (nd.right < 0) {
      int start = nd.left;
      int cnt = -nd.right;
      for (int k = 0; k < cnt; ++k) {
        int ti = tri_order[start + k];
        float3 a = ld3(col_verts, col_tris[ti * 3 + 0]);
        float3 b = ld3(col_verts, col_tris[ti * 3 + 1]);
        float3 c = ld3(col_verts, col_tris[ti * 3 + 2]);
        float3 bary;
        float3 cp = closest_point_trid(a, b, c, p, bary);
        float3 diff = sub3d(p, cp);
        float d2 = dot3d(diff, diff);
        if (d2 < best_d2) {
          best_d2 = d2;
          best_tri = ti;
          best_pt = cp;
          best_bary = bary;
        }
      }
    } else {
      float dl = box_dist_sq_cu(nodes[nd.left], p);
      float dr = box_dist_sq_cu(nodes[nd.right], p);
      if (dl < dr) {
        if (dr < best_d2 && sp < 127) stack[sp++] = nd.right;
        if (dl < best_d2 && sp < 127) stack[sp++] = nd.left;
      } else {
        if (dl < best_d2 && sp < 127) stack[sp++] = nd.left;
        if (dr < best_d2 && sp < 127) stack[sp++] = nd.right;
      }
    }
  }
  if (best_tri >= 0) {
    int i0 = col_tris[best_tri * 3 + 0];
    int i1 = col_tris[best_tri * 3 + 1];
    int i2 = col_tris[best_tri * 3 + 2];
    float3 a = ld3(col_verts, i0);
    float3 b = ld3(col_verts, i1);
    float3 c = ld3(col_verts, i2);
    float3 fn = cross3d(sub3d(b, a), sub3d(c, a));
    float fl = len3d(fn);
    float3 nrm = (fl > 1e-8f) ? mul3d(fn, 1.0f / fl) : make_float3(0.0f, 0.0f, 1.0f);
    float3 sep = sub3d(p, best_pt);
    float sl = len3d(sep);
    if (sl > 1e-7f && dot3d(sep, nrm) > 0.0f) nrm = mul3d(sep, 1.0f / sl);
    float3 disp = make_float3(0.0f, 0.0f, 0.0f);
    if (u.has_prev_col != 0) {
      float3 pa = ld3(col_prev_verts, i0);
      float3 pb = ld3(col_prev_verts, i1);
      float3 pc = ld3(col_prev_verts, i2);
      float3 prev_pt = add3d(add3d(mul3d(pa, best_bary.x), mul3d(pb, best_bary.y)), mul3d(pc, best_bary.z));
      /* Scale to per-substep displacement at contact generation (parity with CPU & Metal). */
      disp = mul3d(sub3d(best_pt, prev_pt), u.inv_substeps);
    }
    st3(body_pts, vi, best_pt);
    st3(body_nrm, vi, nrm);
    st3(body_disp, vi, disp);
    body_valid[vi] = 1;
  }
}

/* ==================== 2. Meshlet-KNN VT+EE Broadphase ==================== */

__global__ void cu_cfl_init(CudaMeshletParams m, uint32_t *cfl_state) {
  if (threadIdx.x != 0 || blockIdx.x != 0) return;
  cfl_state[0] = 0u;
  cfl_state[1] = 0u;
  uint32_t age = cfl_state[3];
  cfl_state[2] = (m.force_rebuild != 0 || age == 0u || age >= 6u) ? 1u : 0u;
}

__global__ void cu_cfl_check(CudaMeshletParams m, const float *pos, const float *snap, uint32_t *cfl_state) {
  int i = blockIdx.x * blockDim.x + threadIdx.x;
  if (i >= m.num_verts) return;
  float3 d = sub3d(ld3(pos, i), ld3(snap, i));
  if (dot3d(d, d) > m.cfl_thresh2) atomicExch(&cfl_state[2], 1u);
}

__global__ void cu_tri_boxes(
    CudaMeshletParams m, const float *pos, const int32_t *tris,
    const int32_t *ml_off, const int32_t *ml_cnt, const int32_t *ml_tris,
    const uint32_t *cfl_state, CudaBox16 *out_boxes) {
  int mi = blockIdx.x * blockDim.x + threadIdx.x;
  if (mi >= m.num_meshlets || cfl_state[2] == 0u) return;
  float3 bmin = make_float3(1e30f, 1e30f, 1e30f), bmax = make_float3(-1e30f, -1e30f, -1e30f);
  int off = ml_off[mi], cnt = ml_cnt[mi];
  for (int k = 0; k < cnt; ++k) {
    int f = ml_tris[off + k];
    for (int c = 0; c < 3; ++c) {
      float3 p = ld3(pos, tris[f * 3 + c]);
      bmin.x = fminf(bmin.x, p.x); bmin.y = fminf(bmin.y, p.y); bmin.z = fminf(bmin.z, p.z);
      bmax.x = fmaxf(bmax.x, p.x); bmax.y = fmaxf(bmax.y, p.y); bmax.z = fmaxf(bmax.z, p.z);
    }
  }
  out_boxes[mi] = {h_min(bmin.x - m.broad_r), h_min(bmin.y - m.broad_r), h_min(bmin.z - m.broad_r), __float2half(0.0f),
                   h_max(bmax.x + m.broad_r), h_max(bmax.y + m.broad_r), h_max(bmax.z + m.broad_r), __float2half(0.0f)};
}

__global__ void cu_edge_boxes(
    CudaMeshletParams m, const float *pos, const int32_t *edges,
    const int32_t *ml_e_off, const int32_t *ml_e_cnt, const int32_t *ml_edges,
    const uint32_t *cfl_state, CudaBox16 *out_boxes) {
  int mi = blockIdx.x * blockDim.x + threadIdx.x;
  if (mi >= m.num_edge_meshlets || cfl_state[2] == 0u) return;
  float3 bmin = make_float3(1e30f, 1e30f, 1e30f), bmax = make_float3(-1e30f, -1e30f, -1e30f);
  int off = ml_e_off[mi], cnt = ml_e_cnt[mi];
  for (int k = 0; k < cnt; ++k) {
    int e = ml_edges[off + k];
    float3 pa = ld3(pos, edges[e * 2 + 0]);
    float3 pb = ld3(pos, edges[e * 2 + 1]);
    bmin.x = fminf(bmin.x, fminf(pa.x, pb.x));
    bmin.y = fminf(bmin.y, fminf(pa.y, pb.y));
    bmin.z = fminf(bmin.z, fminf(pa.z, pb.z));
    bmax.x = fmaxf(bmax.x, fmaxf(pa.x, pb.x));
    bmax.y = fmaxf(bmax.y, fmaxf(pa.y, pb.y));
    bmax.z = fmaxf(bmax.z, fmaxf(pa.z, pb.z));
  }
  out_boxes[mi] = {h_min(bmin.x - m.broad_r), h_min(bmin.y - m.broad_r), h_min(bmin.z - m.broad_r), __float2half(0.0f),
                   h_max(bmax.x + m.broad_r), h_max(bmax.y + m.broad_r), h_max(bmax.z + m.broad_r), __float2half(0.0f)};
}

__global__ void cu_superboxes(
    int num_sb, int total_ml, const CudaBox16 *ml_boxes, const uint32_t *cfl_state, CudaBox16 *sb_boxes) {
  int sb = blockIdx.x * blockDim.x + threadIdx.x;
  if (sb >= num_sb || cfl_state[2] == 0u) return;
  int m0 = sb * 32, m1 = min(total_ml, m0 + 32);
  float3 bmin = make_float3(1e30f, 1e30f, 1e30f), bmax = make_float3(-1e30f, -1e30f, -1e30f);
  for (int m = m0; m < m1; ++m) {
    CudaBox16 b = ml_boxes[m];
    bmin.x = fminf(bmin.x, __half2float(b.minx)); bmin.y = fminf(bmin.y, __half2float(b.miny)); bmin.z = fminf(bmin.z, __half2float(b.minz));
    bmax.x = fmaxf(bmax.x, __half2float(b.maxx)); bmax.y = fmaxf(bmax.y, __half2float(b.maxy)); bmax.z = fmaxf(bmax.z, __half2float(b.maxz));
  }
  sb_boxes[sb] = {h_min(bmin.x), h_min(bmin.y), h_min(bmin.z), __float2half(0.0f),
                  h_max(bmax.x), h_max(bmax.y), h_max(bmax.z), __float2half(0.0f)};
}

__global__ void cu_vt_knn(
    CudaMeshletParams m, const float *pos, const int32_t *tris,
    const int32_t *ml_off, const int32_t *ml_cnt, const int32_t *ml_tris,
    const CudaBox16 *ml_boxes, const CudaBox16 *sb_boxes,
    const int32_t *vert_graph8, const int32_t *face_adj4,
    const int32_t *excl_off, const int32_t *excl_tris,
    const int32_t *vt_knn_in, int32_t *vt_knn_out, int32_t *vt_pairs, uint32_t *cfl_state,
    const uint8_t *torn_faces) {
  int vi = blockIdx.x * blockDim.x + threadIdx.x;
  if (vi >= m.num_verts || m.num_tris <= 0) return;
  float3 pv = ld3(pos, vi);
  float broad_r2 = m.broad_r * m.broad_r;
  float r2 = m.radius * m.radius;
  uint32_t rebuild = cfl_state[2];
  int best_id[4] = {-1, -1, -1, -1};
  float best_d2[4] = {1e30f, 1e30f, 1e30f, 1e30f};

  auto check_f = [&](int fi) {
    if (fi < 0 || fi >= m.num_tris) return;
    if (torn_faces && torn_faces[fi] != 0) return;
    int t0 = tris[fi * 3 + 0], t1 = tris[fi * 3 + 1], t2 = tris[fi * 3 + 2];
    if (vi == t0 || vi == t1 || vi == t2) return;
    if (is_excluded_cu(vi, fi, excl_off, excl_tris)) return;
    float3 bary;
    float3 cp = closest_point_trid(ld3(pos, t0), ld3(pos, t1), ld3(pos, t2), pv, bary);
    float3 sep = sub3d(pv, cp);
    float d2 = dot3d(sep, sep);
    if (d2 < broad_r2) cu_insert_topk4(fi, d2, best_id, best_d2);
  };

  for (int s = 0; s < 4; ++s) {
    int pf = vt_knn_in[vi * 4 + s];
    if (pf >= 0) {
      check_f(pf);
      for (int a = 0; a < 4; ++a) check_f(face_adj4[pf * 4 + a]);
    }
  }
  for (int s = 0; s < 8; ++s) {
    int nb = vert_graph8[vi * 8 + s];
    if (nb < 0) break;
    check_f(vt_knn_in[nb * 4 + 0]);
  }
  if (rebuild != 0u) {
    for (int sb = 0; sb < m.num_superboxes; ++sb) {
      if (!box16_contains_pt(sb_boxes[sb], pv)) continue;
      int m0 = sb * 32, m1 = min(m.num_meshlets, m0 + 32);
      for (int mi = m0; mi < m1; ++mi) {
        if (!box16_contains_pt(ml_boxes[mi], pv)) continue;
        int off = ml_off[mi], cnt = ml_cnt[mi];
        for (int k = 0; k < cnt; ++k) check_f(ml_tris[off + k]);
      }
    }
  }
  for (int s = 0; s < 4; ++s) {
    vt_knn_out[vi * 4 + s] = best_id[s];
    if (best_id[s] >= 0 && best_d2[s] < r2) {
      uint32_t idx = atomicAdd(&cfl_state[0], 1u);
      if (idx < static_cast<uint32_t>(m.max_vt_pairs)) {
        vt_pairs[idx * 2 + 0] = vi;
        vt_pairs[idx * 2 + 1] = best_id[s];
      }
    }
  }
}

__global__ void cu_ee_knn(
    CudaMeshletParams m, const float *pos, const int32_t *edges,
    const int32_t *ml_e_off, const int32_t *ml_e_cnt, const int32_t *ml_edges,
    const CudaBox16 *ml_e_boxes, const CudaBox16 *sb_e_boxes,
    const int32_t *edge_adj8, const int32_t *e_excl_off, const int32_t *e_excl_edges,
    const int32_t *ee_knn_in, int32_t *ee_knn_out, int32_t *ee_pairs, uint32_t *cfl_state,
    const uint8_t *edge_dead) {
  int ei = blockIdx.x * blockDim.x + threadIdx.x;
  if (ei >= m.num_edges || m.num_edges <= 0) return;
  if (edge_dead && edge_dead[ei] != 0) {
    for (int s = 0; s < 4; ++s) ee_knn_out[ei * 4 + s] = -1;
    return;
  }
  int a0 = edges[ei * 2 + 0], a1 = edges[ei * 2 + 1];
  float3 pa = ld3(pos, a0), pb = ld3(pos, a1);
  float broad_r2 = m.broad_r * m.broad_r;
  float r2 = m.radius * m.radius;
  uint32_t rebuild = cfl_state[2];
  int best_id[4] = {-1, -1, -1, -1};
  float best_d2[4] = {1e30f, 1e30f, 1e30f, 1e30f};

  auto check_e = [&](int ej) {
    if (ej <= ei || ej >= m.num_edges) return;
    if (edge_dead && edge_dead[ej] != 0) return;
    int b0 = edges[ej * 2 + 0], b1 = edges[ej * 2 + 1];
    if (a0 == b0 || a0 == b1 || a1 == b0 || a1 == b1) return;
    if (is_excluded_cu(ei, ej, e_excl_off, e_excl_edges)) return;
    float3 pc = ld3(pos, b0), pd = ld3(pos, b1);
    float s = 0.0f, t = 0.0f;
    closest_ee_d(pa, pb, pc, pd, s, t);
    float3 p1 = add3d(pa, mul3d(sub3d(pb, pa), s));
    float3 p2 = add3d(pc, mul3d(sub3d(pd, pc), t));
    float3 diff = sub3d(p1, p2);
    float d2 = dot3d(diff, diff);
    if (d2 < broad_r2) cu_insert_topk4(ej, d2, best_id, best_d2);
  };

  for (int s = 0; s < 4; ++s) {
    int pe = ee_knn_in[ei * 4 + s];
    if (pe > ei && pe < m.num_edges) {
      check_e(pe);
      for (int a = 0; a < 8; ++a) check_e(edge_adj8[pe * 8 + a]);
    }
  }
  for (int a = 0; a < 8; ++a) {
    int nbe = edge_adj8[ei * 8 + a];
    if (nbe < 0) break;
    check_e(ee_knn_in[nbe * 4 + 0]);
  }
  if (rebuild != 0u) {
    for (int sb = 0; sb < m.num_edge_superboxes; ++sb) {
      if (!box16_overlaps_seg(sb_e_boxes[sb], pa, pb)) continue;
      int m0 = sb * 32, m1 = min(m.num_edge_meshlets, m0 + 32);
      for (int mi = m0; mi < m1; ++mi) {
        if (!box16_overlaps_seg(ml_e_boxes[mi], pa, pb)) continue;
        int off = ml_e_off[mi], cnt = ml_e_cnt[mi];
        for (int k = 0; k < cnt; ++k) check_e(ml_edges[off + k]);
      }
    }
  }
  for (int s = 0; s < 4; ++s) {
    ee_knn_out[ei * 4 + s] = best_id[s];
    if (best_id[s] > ei && best_d2[s] < r2) {
      uint32_t idx = atomicAdd(&cfl_state[1], 1u);
      if (idx < static_cast<uint32_t>(m.max_ee_pairs)) {
        ee_pairs[idx * 2 + 0] = ei;
        ee_pairs[idx * 2 + 1] = best_id[s];
      }
    }
  }
}

__global__ void cu_ml_snap_pos(CudaMeshletParams m, const float *pos, float *pos_snap, const uint32_t *cfl_state) {
  int i = blockIdx.x * blockDim.x + threadIdx.x;
  if (i >= m.num_verts || cfl_state[2] == 0u) return;
  st3(pos_snap, i, ld3(pos, i));
}

__global__ void cu_ml_finalize(CudaMeshletParams m, uint32_t *cfl_state) {
  if (threadIdx.x != 0 || blockIdx.x != 0) return;
  cfl_state[0] = min(cfl_state[0], static_cast<uint32_t>(m.max_vt_pairs));
  cfl_state[1] = min(cfl_state[1], static_cast<uint32_t>(m.max_ee_pairs));
  cfl_state[3] = (cfl_state[2] != 0u) ? 1u : (cfl_state[3] + 1u);
}

/* ==================== 3. Physics Gradients ==================== */

__global__ void cu_vertex_grad_init(
    CudaStepParams u, const float *x, const float *x_inert, const float *x_prev_sub,
    const float *mass, const uint8_t *pinned, const float *pin_targets,
    const float *anchor_weights, const float *anchor_targets,
    const float *body_pts, const float *body_nrm, const float *body_disp, const uint8_t *body_valid,
    float *grad, float *diag_h) {
  int i = blockIdx.x * blockDim.x + threadIdx.x;
  if (i >= u.num_verts) return;
  float3 xi = ld3(x, i);
  float3 xt = ld3(x_inert, i);
  float m = mass[i];
  float3 g = sub3d(mul3d(sub3d(xi, xt), m * u.inv_dt2), mul3d(make_float3(u.gx, u.gy, u.gz), m));
  float dh = m * u.inv_dt2;

  if (u.soft_attach != 0 && pinned[i] != 0) {
    float3 diff = sub3d(xi, ld3(pin_targets, i));
    float k_eff = u.attach_k;
    if (u.attach_max_force > 0.0f) {
      float dist = len3d(diff);
      if (dist * k_eff > u.attach_max_force && dist > 1e-8f) {
        k_eff = u.attach_max_force / dist;
      }
    }
    g = add3d(g, mul3d(diff, k_eff));
    dh += k_eff;
  } else if (u.has_anchor_weights != 0 && pinned[i] == 0) {
    float aw = anchor_weights[i];
    if (aw > 0.0f && u.attach_k > 0.0f) {
      float3 diff = sub3d(xi, ld3(anchor_targets, i));
      float k_anc = u.attach_k * aw;
      if (u.attach_max_force > 0.0f) {
        float dist = len3d(diff);
        if (dist * k_anc > u.attach_max_force && dist > 1e-8f) {
          k_anc = u.attach_max_force / dist;
        }
      }
      g = add3d(g, mul3d(diff, k_anc));
      dh += k_anc;
    }
  }
  if (body_valid[i] != 0) {
    float3 bp = ld3(body_pts, i);
    float3 bn = ld3(body_nrm, i);
    float gap = dot3d(sub3d(xi, bp), bn);
    float load = contact_load_cu(gap, u.body_thickness, u.body_stiffness);
    if (load > 0.0f) {
      g = sub3d(g, mul3d(bn, load));
      dh += u.body_stiffness;
      if (u.body_friction > 0.0f) {
        float3 xp = ld3(x_prev_sub, i);
        float3 bd = ld3(body_disp, i);
        float3 rel = sub3d(sub3d(xi, xp), bd);
        float mu_load = u.body_friction * load;
        g = add3d(g, friction_grad_cu(rel, bn, mu_load, 1e-3f));
        float3 tang = sub3d(rel, mul3d(bn, dot3d(rel, bn)));
        float t_len = len3d(tang);
        dh += (t_len < 1e-3f) ? (2.0f * mu_load / 1e-3f) : (mu_load / t_len);
      }
    }
  }
  st3(grad, i, g);
  diag_h[i] = dh;
}

__global__ void cu_cloth_stretch_grad(
    CudaStepParams u, const float *x, const int32_t *tris,
    const float *tri_dm_inv, const float *tri_area, const float *stiff_scale,
    const float *tri_ortho, const uint8_t *torn_faces, float *grad, float *diag_h) {
  int ti = blockIdx.x * blockDim.x + threadIdx.x;
  if (ti >= u.num_tris) return;
  if (torn_faces && torn_faces[ti] != 0) return;
  float area = tri_area[ti];
  if (area <= 1e-10f) return;
  int i0 = tris[ti * 3 + 0], i1 = tris[ti * 3 + 1], i2 = tris[ti * 3 + 2];
  float dm00 = tri_dm_inv[ti * 4 + 0], dm01 = tri_dm_inv[ti * 4 + 1];
  float dm10 = tri_dm_inv[ti * 4 + 2], dm11 = tri_dm_inv[ti * 4 + 3];
  float3 p0 = ld3(x, i0), a = sub3d(ld3(x, i1), p0), b = sub3d(ld3(x, i2), p0);
  float s_sc = (stiff_scale[i0] + stiff_scale[i1] + stiff_scale[i2]) / 3.0f;
  float3 f0 = add3d(mul3d(a, dm00), mul3d(b, dm10));
  float3 f1 = add3d(mul3d(a, dm01), mul3d(b, dm11));
  float3 P0, P1;
  float k_diag = 0.0f;
  if (u.use_tri_ortho != 0) {
    float ku = fmaxf(0.0f, tri_ortho[ti * 4 + 0]) * s_sc;
    float kv = fmaxf(0.0f, tri_ortho[ti * 4 + 1]) * s_sc;
    float ks = fmaxf(0.0f, tri_ortho[ti * 4 + 2]) * s_sc;
    float nl = fmaxf(0.0f, tri_ortho[ti * 4 + 3]);
    float c_comp = 1.0f / (1.0f + 0.6f * nl);
    float lu = fmaxf(len3d(f0), 1e-6f);
    float su = lu - 1.0f;
    float du, hu;
    if (su >= 0.0f) {
      float su_c = fminf(su, 0.5f);
      du = ku * su * (1.0f + nl * su_c);
      hu = ku * (1.0f + 2.0f * nl * su_c);
    } else {
      du = ku * c_comp * su;
      hu = ku * c_comp;
    }
    float lv = fmaxf(len3d(f1), 1e-6f);
    float sv = lv - 1.0f;
    float dv, hv;
    if (sv >= 0.0f) {
      float sv_c = fminf(sv, 0.5f);
      dv = kv * sv * (1.0f + nl * sv_c);
      hv = kv * (1.0f + 2.0f * nl * sv_c);
    } else {
      dv = kv * c_comp * sv;
      hv = kv * c_comp;
    }
    float sh = dot3d(f0, f1);
    float sh_c = fminf(fabsf(sh), 0.75f);
    float ds_val = ks * sh * (1.0f + 0.5f * nl * sh_c * sh_c);
    float hs = ks * (1.0f + 1.5f * nl * sh_c * sh_c);
    P0 = mul3d(add3d(mul3d(f0, du / lu), mul3d(f1, ds_val)), area);
    P1 = mul3d(add3d(mul3d(f1, dv / lv), mul3d(f0, ds_val)), area);
    float3 cr = cross3d(f0, f1);
    float det = dot3d(cr, cr);
    float ratio = sqrtf(fmaxf(det, 1e-20f));
    if (ratio < 0.25f) {
      float ka_guard = 0.25f * (ku + kv);
      float gd = ka_guard * (ratio - 0.25f) / fmaxf(ratio, 1e-6f);
      P0 = add3d(P0, mul3d(cross3d(f1, cr), gd * area));
      P1 = add3d(P1, mul3d(cross3d(cr, f0), gd * area));
      k_diag += ka_guard;
    }
    k_diag += hu + hv + hs;
  } else {
    float mu = u.tri_ke * s_sc;
    float bulk = (u.tri_ka + u.tri_ke) * s_sc;
    float slope = (bulk * (1e-10f - 1.0f) - mu) / 2e-10f;
    float3 cr = cross3d(f0, f1);
    float det = dot3d(cr, cr);
    float ratio = sqrtf(fmaxf(det, 1e-20f));
    float deriv = (det < 1e-20f) ? slope : ((bulk * (ratio - 1.0f) - mu) / (2.0f * ratio));
    P0 = mul3d(add3d(mul3d(f0, mu), mul3d(cross3d(f1, cr), 2.0f * deriv)), area);
    P1 = mul3d(add3d(mul3d(f1, mu), mul3d(cross3d(cr, f0), 2.0f * deriv)), area);
    k_diag = mu + bulk;
  }
  float3 g1 = add3d(mul3d(P0, dm00), mul3d(P1, dm01));
  float3 g2 = add3d(mul3d(P0, dm10), mul3d(P1, dm11));
  float3 g0 = neg3d(add3d(g1, g2));
  float3 wind = make_float3(u.wx, u.wy, u.wz);
  if (dot3d(wind, wind) > 0.0f) {
    float3 fn = cross3d(a, b);
    float fl = len3d(fn);
    if (fl > 1e-8f) {
      float3 nrm = mul3d(fn, 1.0f / fl);
      float3 fw = mul3d(nrm, -(0.5f * fl * dot3d(nrm, wind)) / 3.0f);
      g0 = add3d(g0, fw); g1 = add3d(g1, fw); g2 = add3d(g2, fw);
    }
  }
  atomic_add_v3d(grad, i0, g0);
  atomic_add_v3d(grad, i1, g1);
  atomic_add_v3d(grad, i2, g2);
  float kh = k_diag * area * (dm00 * dm00 + dm01 * dm01 + dm10 * dm10 + dm11 * dm11);
  atomicAdd(&diag_h[i0], kh);
  atomicAdd(&diag_h[i1], kh);
  atomicAdd(&diag_h[i2], kh);
}

__global__ void cu_cloth_bend_grad(
    CudaStepParams u, const float *x, const int32_t *hinges,
    const float *hinge_rest, const float *hinge_weight, const float *bend_scale,
    float *grad, float *diag_h) {
  int hi = blockIdx.x * blockDim.x + threadIdx.x;
  if (hi >= u.num_hinges) return;
  float hw = hinge_weight[hi];
  if (hw <= 0.0f) return;
  int i0 = hinges[hi * 4 + 0], i1 = hinges[hi * 4 + 1];
  int i2 = hinges[hi * 4 + 2], i3 = hinges[hi * 4 + 3];
  float3 x0 = ld3(x, i0), x1 = ld3(x, i1), x2 = ld3(x, i2), x3 = ld3(x, i3);
  float3 a = sub3d(x2, x0), b = sub3d(x3, x0), c = sub3d(x3, x1), d = sub3d(x2, x1);
  float3 f1 = cross3d(a, b), f2 = cross3d(c, d), e = sub3d(x3, x2);
  float al = len3d(f1), bl = len3d(f2), el = len3d(e);
  if (al < 1e-6f || bl < 1e-6f || el < 1e-6f) return;
  float3 n1 = mul3d(f1, 1.0f / al), n2 = mul3d(f2, 1.0f / bl), tang = mul3d(e, 1.0f / el);
  float3 cr = cross3d(n1, n2);
  float cs = dot3d(n1, n2), sn = dot3d(tang, cr);
  float angle = atan2f(sn, cs) - hinge_rest[hi];
  angle -= 6.28318530717958647692f * rintf(angle / 6.28318530717958647692f);
  float abs_ang = fminf(fabsf(angle), 1.5f);
  float nl_b = (u.bend_nonlinear > 0.0f) ? (1.0f + u.bend_nonlinear * abs_ang) : 1.0f;
  float nl_h = (u.bend_nonlinear > 0.0f) ? (1.0f + 2.0f * u.bend_nonlinear * abs_ang) : 1.0f;
  float b_base = u.bend_k * hw * 0.5f * (bend_scale[i2] + bend_scale[i3]);
  float wt = b_base * nl_b;
  float sc = wt * angle / fmaxf(cs * cs + sn * sn, 1e-8f);
  float dc = -sn * sc, ds = cs * sc;
  float3 g1_raw = add3d(mul3d(n2, dc), mul3d(cross3d(n2, tang), ds));
  float3 g2_raw = add3d(mul3d(n1, dc), mul3d(cross3d(tang, n1), ds));
  float3 ge_raw = mul3d(cr, ds);
  float3 g1 = mul3d(sub3d(g1_raw, mul3d(n1, dot3d(n1, g1_raw))), 1.0f / al);
  float3 g2 = mul3d(sub3d(g2_raw, mul3d(n2, dot3d(n2, g2_raw))), 1.0f / bl);
  float3 ge = mul3d(sub3d(ge_raw, mul3d(tang, dot3d(tang, ge_raw))), 1.0f / el);
  float3 ga = cross3d(b, g1), gb = cross3d(g1, a), gc = cross3d(d, g2), gd = cross3d(g2, c);
  atomic_add_v3d(grad, i0, neg3d(add3d(ga, gb)));
  atomic_add_v3d(grad, i1, neg3d(add3d(gc, gd)));
  atomic_add_v3d(grad, i2, sub3d(add3d(ga, gd), ge));
  atomic_add_v3d(grad, i3, add3d(add3d(gb, gc), ge));
  float h1 = fminf(el / al, 1e4f);
  float h2 = fminf(el / bl, 1e4f);
  float s_inv = 2.0f * (h1 + h2);
  float b_h = b_base * nl_h;
  float kh0 = b_h * s_inv * h1;
  float kh1 = b_h * s_inv * h2;
  float kh23 = b_h * s_inv * 0.5f * (h1 + h2);
  atomicAdd(&diag_h[i0], kh0); atomicAdd(&diag_h[i1], kh1);
  atomicAdd(&diag_h[i2], kh23); atomicAdd(&diag_h[i3], kh23);
}

__global__ void cu_tet_grad(
    CudaStepParams u, const float *x, const int32_t *tets,
    const float *tet_dm_inv, const float *tet_vol, float *grad, float *diag_h) {
  int ti = blockIdx.x * blockDim.x + threadIdx.x;
  if (ti >= u.num_tets) return;
  int i0 = tets[ti * 4 + 0], i1 = tets[ti * 4 + 1], i2 = tets[ti * 4 + 2], i3 = tets[ti * 4 + 3];
  float3 p0 = ld3(x, i0);
  float3 ds0 = sub3d(ld3(x, i1), p0), ds1 = sub3d(ld3(x, i2), p0), ds2 = sub3d(ld3(x, i3), p0);
  int d0 = ti * 9;
  float D0 = tet_dm_inv[d0 + 0], D1 = tet_dm_inv[d0 + 1], D2 = tet_dm_inv[d0 + 2];
  float D3 = tet_dm_inv[d0 + 3], D4 = tet_dm_inv[d0 + 4], D5 = tet_dm_inv[d0 + 5];
  float D6 = tet_dm_inv[d0 + 6], D7 = tet_dm_inv[d0 + 7], D8 = tet_dm_inv[d0 + 8];
  float3 f0 = add3d(add3d(mul3d(ds0, D0), mul3d(ds1, D3)), mul3d(ds2, D6));
  float3 f1 = add3d(add3d(mul3d(ds0, D1), mul3d(ds1, D4)), mul3d(ds2, D7));
  float3 f2 = add3d(add3d(mul3d(ds0, D2), mul3d(ds1, D5)), mul3d(ds2, D8));
  float3 c0 = cross3d(f1, f2), c1 = cross3d(f2, f0), c2 = cross3d(f0, f1);
  float J = dot3d(f0, c0);
  float alpha_nh = 1.0f + u.tet_mu / fmaxf(u.tet_lam, 1e-6f);
  float s = u.tet_lam * (J - alpha_nh);
  float3 P0 = add3d(mul3d(f0, u.tet_mu), mul3d(c0, s));
  float3 P1 = add3d(mul3d(f1, u.tet_mu), mul3d(c1, s));
  float3 P2 = add3d(mul3d(f2, u.tet_mu), mul3d(c2, s));
  float vol = tet_vol[ti];
  float3 g1 = mul3d(add3d(add3d(mul3d(P0, D0), mul3d(P1, D1)), mul3d(P2, D2)), vol);
  float3 g2 = mul3d(add3d(add3d(mul3d(P0, D3), mul3d(P1, D4)), mul3d(P2, D5)), vol);
  float3 g3 = mul3d(add3d(add3d(mul3d(P0, D6), mul3d(P1, D7)), mul3d(P2, D8)), vol);
  float3 g0 = neg3d(add3d(add3d(g1, g2), g3));
  atomic_add_v3d(grad, i0, g0); atomic_add_v3d(grad, i1, g1);
  atomic_add_v3d(grad, i2, g2); atomic_add_v3d(grad, i3, g3);
  float keff = (u.tet_mu + u.tet_lam) * vol / fmaxf(powf(fmaxf(vol, 1e-9f), 2.0f / 3.0f), 1e-5f);
  atomicAdd(&diag_h[i0], keff); atomicAdd(&diag_h[i1], keff);
  atomicAdd(&diag_h[i2], keff); atomicAdd(&diag_h[i3], keff);
}

__global__ void cu_stitch_grad(
    CudaStepParams u, const float *x, const int32_t *stitches,
    const float *stitch_rest, const float *stitch_scale, float *grad, float *diag_h) {
  int si = blockIdx.x * blockDim.x + threadIdx.x;
  if (si >= u.num_stitches) return;
  float s_sc = stitch_scale[si];
  if (s_sc <= 0.0f) return;
  int a = stitches[si * 2 + 0], b = stitches[si * 2 + 1];
  float3 diff = sub3d(ld3(x, b), ld3(x, a));
  float keff = u.stitch_k * s_sc;
  float s_rest = stitch_rest[si];
  float3 gs;
  if (s_rest <= 1e-6f) {
    gs = mul3d(diff, keff);
  } else {
    float dist = len3d(diff);
    if (dist <= s_rest || dist <= 1e-6f) return;
    gs = mul3d(diff, keff * (dist - s_rest) / dist);
  }
  atomic_add_v3d(grad, a, neg3d(gs));
  atomic_add_v3d(grad, b, gs);
  atomicAdd(&diag_h[a], 2.0f * keff);
  atomicAdd(&diag_h[b], 2.0f * keff);
}

__global__ void cu_grab_grad(
    CudaStepParams u, const float *x, const uint8_t *pinned,
    const int32_t *grab_verts, const float *grab_weights, const float *grab_offsets,
    float *grad, float *diag_h) {
  __shared__ float sh_fmag[256];
  int tid = threadIdx.x;
  float3 fk = make_float3(0.0f, 0.0f, 0.0f);
  float wk = 0.0f;
  int vi = -1;
  if (tid < u.grab_count && u.grab_k > 0.0f) {
    vi = grab_verts[tid];
    if (vi >= 0 && vi < u.num_verts && (u.soft_attach != 0 || pinned[vi] == 0)) {
      wk = grab_weights[tid];
      float3 tgt = add3d(make_float3(u.grab_tx, u.grab_ty, u.grab_tz), ld3(grab_offsets, tid));
      fk = mul3d(sub3d(ld3(x, vi), tgt), wk * u.grab_k);
    } else {
      vi = -1;
    }
  }
  sh_fmag[tid] = (vi >= 0) ? len3d(fk) : 0.0f;
  __syncthreads();
  for (int s = 128; s > 0; s >>= 1) {
    if (tid < s) sh_fmag[tid] += sh_fmag[tid + s];
    __syncthreads();
  }
  float f_sum = sh_fmag[0];
  float scale = (u.grab_max_f > 0.0f && f_sum > u.grab_max_f) ? (u.grab_max_f / f_sum) : 1.0f;
  if (vi >= 0) {
    atomic_add_v3d(grad, vi, mul3d(fk, scale));
    atomicAdd(&diag_h[vi], (wk * u.grab_k) * scale);
  }
}

__global__ void cu_self_vt_grad(
    CudaStepParams u, const float *x, const float *x_prev_sub, const int32_t *tris,
    const int32_t *vt_pairs, const uint32_t *cfl_state, float *grad, float *diag_h) {
  uint32_t n_vt = min(cfl_state[0], static_cast<uint32_t>(u.max_vt_pairs));
  for (uint32_t pi = blockIdx.x * blockDim.x + threadIdx.x; pi < n_vt; pi += gridDim.x * blockDim.x) {
    int vi = vt_pairs[pi * 2 + 0], ti = vt_pairs[pi * 2 + 1];
    int t0 = tris[ti * 3 + 0], t1 = tris[ti * 3 + 1], t2 = tris[ti * 3 + 2];
    float3 pv = ld3(x, vi), a = ld3(x, t0), b = ld3(x, t1), c = ld3(x, t2);
    float3 bary;
    float3 cp = closest_point_trid(a, b, c, pv, bary);
    float3 sep = sub3d(pv, cp);
    float dist = len3d(sep);
    float load = contact_load_cu(dist, u.self_thickness, u.self_stiffness);
    if (load > 0.0f && dist > 1e-8f) {
      float3 n = mul3d(sep, 1.0f / dist);
      float3 gn = mul3d(n, -load);
      float fh = 0.0f;
      if (u.self_friction > 0.0f) {
        float3 dv = sub3d(pv, ld3(x_prev_sub, vi));
        float3 dt0 = sub3d(a, ld3(x_prev_sub, t0));
        float3 dt1 = sub3d(b, ld3(x_prev_sub, t1));
        float3 dt2 = sub3d(c, ld3(x_prev_sub, t2));
        float3 dtri = add3d(add3d(mul3d(dt0, bary.x), mul3d(dt1, bary.y)), mul3d(dt2, bary.z));
        float3 rel = sub3d(dv, dtri);
        float mu_load = u.self_friction * load;
        gn = add3d(gn, friction_grad_cu(rel, n, mu_load, 1e-3f));
        float3 tang = sub3d(rel, mul3d(n, dot3d(rel, n)));
        float t_len = len3d(tang);
        fh = (t_len < 1e-3f) ? (2.0f * mu_load / 1e-3f) : (mu_load / t_len);
      }
      atomic_add_v3d(grad, vi, gn);
      atomic_add_v3d(grad, t0, mul3d(gn, -bary.x));
      atomic_add_v3d(grad, t1, mul3d(gn, -bary.y));
      atomic_add_v3d(grad, t2, mul3d(gn, -bary.z));
      float k_vt = 2.0f * (u.self_stiffness + fh);
      atomicAdd(&diag_h[vi], k_vt);
      atomicAdd(&diag_h[t0], k_vt * bary.x);
      atomicAdd(&diag_h[t1], k_vt * bary.y);
      atomicAdd(&diag_h[t2], k_vt * bary.z);
    }
  }
}

__global__ void cu_self_ee_grad(
    CudaStepParams u, const float *x, const int32_t *edges,
    const int32_t *ee_pairs, const uint32_t *cfl_state, float *grad, float *diag_h) {
  uint32_t n_ee = min(cfl_state[1], static_cast<uint32_t>(u.max_ee_pairs));
  for (uint32_t pi = blockIdx.x * blockDim.x + threadIdx.x; pi < n_ee; pi += gridDim.x * blockDim.x) {
    int ei = ee_pairs[pi * 2 + 0], ej = ee_pairs[pi * 2 + 1];
    int a0 = edges[ei * 2 + 0], a1 = edges[ei * 2 + 1];
    int b0 = edges[ej * 2 + 0], b1 = edges[ej * 2 + 1];
    float3 pa = ld3(x, a0), pb = ld3(x, a1), pc = ld3(x, b0), pd = ld3(x, b1);
    float s = 0.0f, t = 0.0f;
    closest_ee_d(pa, pb, pc, pd, s, t);
    float3 p1 = add3d(pa, mul3d(sub3d(pb, pa), s));
    float3 p2 = add3d(pc, mul3d(sub3d(pd, pc), t));
    float3 sep = sub3d(p1, p2);
    float dist = len3d(sep);
    float load = contact_load_cu(dist, u.self_thickness, u.self_stiffness);
    if (load > 0.0f && dist > 1e-8f) {
      float3 gn = mul3d(sep, -load / dist);
      atomic_add_v3d(grad, a0, mul3d(gn, 1.0f - s));
      atomic_add_v3d(grad, a1, mul3d(gn, s));
      atomic_add_v3d(grad, b0, mul3d(gn, t - 1.0f));
      atomic_add_v3d(grad, b1, mul3d(gn, -t));
      float k_ee = 2.0f * u.self_stiffness;
      atomicAdd(&diag_h[a0], k_ee * (1.0f - s));
      atomicAdd(&diag_h[a1], k_ee * s);
      atomicAdd(&diag_h[b0], k_ee * (1.0f - t));
      atomicAdd(&diag_h[b1], k_ee * t);
    }
  }
}

/* ==================== 4. 113K Learned Neural Optimizer ==================== */

__global__ void cu_nn_rms_reduce(
    int32_t num_verts, int32_t soft_attach, const float *grad_cur, const uint8_t *pinned, float *rms_out) {
  __shared__ float sh_peak[256];
  __shared__ float sh_ssq[256];
  __shared__ uint32_t sh_cnt[256];
  int tid = threadIdx.x;
  float local_peak = 0.0f;
  uint32_t local_cnt = 0u;
  for (int i = tid; i < num_verts; i += 256) {
    if (pinned[i] == 0 || soft_attach != 0) {
      float3 g = to_yup(ld3(grad_cur, i));
      local_peak = fmaxf(local_peak, fmaxf(fabsf(g.x), fmaxf(fabsf(g.y), fabsf(g.z))));
      local_cnt += 1u;
    }
  }
  sh_peak[tid] = local_peak;
  sh_cnt[tid] = local_cnt;
  __syncthreads();
  for (int s = 128; s > 0; s >>= 1) {
    if (tid < s) {
      sh_peak[tid] = fmaxf(sh_peak[tid], sh_peak[tid + s]);
      sh_cnt[tid] += sh_cnt[tid + s];
    }
    __syncthreads();
  }
  float peak = sh_peak[0];
  uint32_t free_cnt = sh_cnt[0];
  float local_ssq = 0.0f;
  if (peak > 0.0f && free_cnt > 0u) {
    float inv_p = 1.0f / peak;
    for (int i = tid; i < num_verts; i += 256) {
      if (pinned[i] == 0 || soft_attach != 0) {
        float3 g = mul3d(to_yup(ld3(grad_cur, i)), inv_p);
        local_ssq += dot3d(g, g);
      }
    }
  }
  sh_ssq[tid] = local_ssq;
  __syncthreads();
  for (int s = 128; s > 0; s >>= 1) {
    if (tid < s) sh_ssq[tid] += sh_ssq[tid + s];
    __syncthreads();
  }
  if (tid == 0) {
    float tiny = 1.17549435e-38f;
    float ms = (free_cnt > 0u) ? (sh_ssq[0] / static_cast<float>(free_cnt * 3u)) : tiny;
    rms_out[0] = fmaxf(peak * sqrtf(fmaxf(ms, tiny)), tiny);
  }
}

__global__ void cu_nn_features_enc0(
    int32_t num_verts, int32_t soft_attach, const float *grad_cur, const float *grad_prev,
    const float *prev_dx, const uint8_t *pinned, const float *rms_buf, const float *log_scale,
    const float *enc0_w, const float *enc0_b, float *h1_out) {
  int i = blockIdx.x * blockDim.x + threadIdx.x;
  if (i >= num_verts) return;
  float f[9];
  if (pinned[i] != 0 && soft_attach == 0) {
    for (int k = 0; k < 9; ++k) f[k] = 0.0f;
  } else {
    float inv_rms = 1.0f / rms_buf[0];
    float tiny = 1.17549435e-38f;
    float usx = fmaxf(expf(clampf(log_scale[0], -20.0f, 2.0f)), tiny);
    float usy = fmaxf(expf(clampf(log_scale[1], -20.0f, 2.0f)), tiny);
    float usz = fmaxf(expf(clampf(log_scale[2], -20.0f, 2.0f)), tiny);
    float3 gc = to_yup(ld3(grad_cur, i));
    float3 gp = to_yup(ld3(grad_prev, i));
    float3 dx = to_yup(ld3(prev_dx, i));
    f[0] = soft_clip(gc.x * inv_rms); f[1] = soft_clip(gc.y * inv_rms); f[2] = soft_clip(gc.z * inv_rms);
    f[3] = soft_clip(gp.x * inv_rms); f[4] = soft_clip(gp.y * inv_rms); f[5] = soft_clip(gp.z * inv_rms);
    f[6] = soft_clip(dx.x / usx);      f[7] = soft_clip(dx.y / usy);      f[8] = soft_clip(dx.z / usz);
  }
  int out_base = i * 96;
  for (int o = 0; o < 96; ++o) {
    int wb = o * 9;
    float acc = enc0_b[o]
        + f[0] * enc0_w[wb + 0] + f[1] * enc0_w[wb + 1] + f[2] * enc0_w[wb + 2]
        + f[3] * enc0_w[wb + 3] + f[4] * enc0_w[wb + 4] + f[5] * enc0_w[wb + 5]
        + f[6] * enc0_w[wb + 6] + f[7] * enc0_w[wb + 7] + f[8] * enc0_w[wb + 8];
    h1_out[out_base + o] = silu_f(acc);
  }
}

/* Shared-memory 32x32 register-tiled SGEMM: C[M, N] = (acc ? C : 0) + A[M, K] @ B[N, K]^T. */
__global__ void cu_gemm_nt(
    int32_t M, int32_t N, int32_t K, int32_t accumulate,
    const float *__restrict__ A, const float *__restrict__ B, float *__restrict__ C) {
  __shared__ float As[32][17];
  __shared__ float Bs[32][17];
  int tx = threadIdx.x, ty = threadIdx.y; /* 16x16 threads -> 32x32 output tile */
  int row0 = blockIdx.y * 32 + ty * 2;
  int col0 = blockIdx.x * 32 + tx * 2;
  float c00 = 0.0f, c01 = 0.0f, c10 = 0.0f, c11 = 0.0f;

  for (int t = 0; t < K; t += 16) {
    int a_row0 = blockIdx.y * 32 + ty;
    int a_row1 = a_row0 + 16;
    int b_row0 = blockIdx.x * 32 + ty;
    int b_row1 = b_row0 + 16;
    int k_idx = t + tx;
    As[ty][tx]      = (a_row0 < M && k_idx < K) ? A[a_row0 * K + k_idx] : 0.0f;
    As[ty + 16][tx] = (a_row1 < M && k_idx < K) ? A[a_row1 * K + k_idx] : 0.0f;
    Bs[ty][tx]      = (b_row0 < N && k_idx < K) ? B[b_row0 * K + k_idx] : 0.0f;
    Bs[ty + 16][tx] = (b_row1 < N && k_idx < K) ? B[b_row1 * K + k_idx] : 0.0f;
    __syncthreads();
#pragma unroll
    for (int k = 0; k < 16; ++k) {
      float a0 = As[ty * 2 + 0][k];
      float a1 = As[ty * 2 + 1][k];
      float b0 = Bs[tx * 2 + 0][k];
      float b1 = Bs[tx * 2 + 1][k];
      c00 = fmaf(a0, b0, c00);
      c01 = fmaf(a0, b1, c01);
      c10 = fmaf(a1, b0, c10);
      c11 = fmaf(a1, b1, c11);
    }
    __syncthreads();
  }
  if (row0 < M && col0 < N)
    C[row0 * N + col0] = accumulate ? (C[row0 * N + col0] + c00) : c00;
  if (row0 < M && (col0 + 1) < N)
    C[row0 * N + col0 + 1] = accumulate ? (C[row0 * N + col0 + 1] + c01) : c01;
  if ((row0 + 1) < M && col0 < N)
    C[(row0 + 1) * N + col0] = accumulate ? (C[(row0 + 1) * N + col0] + c10) : c10;
  if ((row0 + 1) < M && (col0 + 1) < N)
    C[(row0 + 1) * N + col0 + 1] = accumulate ? (C[(row0 + 1) * N + col0 + 1] + c11) : c11;
}

__global__ void cu_add_bias_silu(int32_t V, int32_t C, float *buf, const float *bias) {
  int idx = blockIdx.x * blockDim.x + threadIdx.x;
  if (idx >= V * C) return;
  buf[idx] = silu_f(buf[idx] + bias[idx % C]);
}

__global__ void cu_add_bias_gelu(int32_t V, int32_t C, float *buf, const float *bias) {
  int idx = blockIdx.x * blockDim.x + threadIdx.x;
  if (idx >= V * C) return;
  buf[idx] = gelu_f(buf[idx] + bias[idx % C]);
}

__global__ void cu_add_bias_ln96(
    int32_t num_verts, float *H, const float *bias, const float *ln_w, const float *ln_b, float *ln_out) {
  int v = blockIdx.x * blockDim.x + threadIdx.x;
  if (v >= num_verts) return;
  int base = v * 96;
  float mean = 0.0f;
  for (int c = 0; c < 96; ++c) {
    float val = H[base + c] + bias[c];
    H[base + c] = val;
    mean += val;
  }
  mean /= 96.0f;
  float var = 0.0f;
  for (int c = 0; c < 96; ++c) {
    float d = H[base + c] - mean;
    var += d * d;
  }
  float inv_std = rsqrtf(var / 96.0f + 1e-5f);
  for (int c = 0; c < 96; ++c) {
    ln_out[base + c] = (H[base + c] - mean) * inv_std * ln_w[c] + ln_b[c];
  }
}

__global__ void cu_csr_graph_mean(
    int32_t num_verts, const float *src, const int32_t *row_ptr, const int32_t *nbrs, float *dst) {
  int idx = blockIdx.x * blockDim.x + threadIdx.x;
  if (idx >= num_verts * 96) return;
  int v = idx / 96;
  int c = idx - v * 96;
  int beg = row_ptr[v], end = row_ptr[v + 1];
  float acc = 0.0f;
  for (int e = beg; e < end; ++e) acc += src[nbrs[e] * 96 + c];
  dst[idx] = acc / static_cast<float>(max(1, end - beg));
}

__global__ void cu_pool_mean96(int32_t num_verts, const float *h_out, float *pooled_out) {
  __shared__ float sh[256];
  int c = blockIdx.x;
  int tid = threadIdx.x;
  float acc = 0.0f;
  for (int v = tid; v < num_verts; v += 256) acc += h_out[v * 96 + c];
  sh[tid] = acc;
  __syncthreads();
  for (int s = 128; s > 0; s >>= 1) {
    if (tid < s) sh[tid] += sh[tid + s];
    __syncthreads();
  }
  if (tid == 0) pooled_out[c] = sh[0] / static_cast<float>(max(1, num_verts));
}

__global__ void cu_scale_head_apply(
    float max_log_scale, const float *pooled, const float *scale0_w, const float *scale0_b,
    const float *scale2_w, const float *scale2_b, float *log_scale, float *exp_scale) {
  __shared__ float sh0[96];
  int tid = threadIdx.x;
  if (tid < 96) {
    float acc = scale0_b[tid];
    int row = tid * 96;
    for (int c = 0; c < 96; ++c) acc += pooled[c] * scale0_w[row + c];
    sh0[tid] = silu_f(acc);
  }
  __syncthreads();
  if (tid < 3) {
    float acc = scale2_b[tid];
    int row = tid * 96;
    for (int c = 0; c < 96; ++c) acc += sh0[c] * scale2_w[row + c];
    float ctrl = 2.0f * tanhf(acc * 0.5f) - 1.0f;
    float ls = fmaxf(-20.0f, log_scale[tid] + ctrl);
    if (max_log_scale > -19.0f) ls = fminf(ls, max_log_scale);
    log_scale[tid] = ls;
    exp_scale[tid] = expf(ls);
  }
}

__global__ void cu_dir_head_finish(
    CudaStepParams u, int32_t write_cand, const float *dh, const float *dir2_w, const float *dir2_b,
    const float *exp_scale, const uint8_t *pinned, const float *x, float *out_dx, float *x_cand,
    const float *grad, const float *diag_h, uint8_t *proj_flag) {
  int i = blockIdx.x * blockDim.x + threadIdx.x;
  if (i >= u.num_verts) return;
  if (write_cand != 0) proj_flag[i] = 0;
  if (pinned[i] != 0 && u.soft_attach == 0) {
    st3(out_dx, i, make_float3(0.0f, 0.0f, 0.0f));
    if (write_cand != 0) st3(x_cand, i, ld3(x, i));
    return;
  }
  int base = i * 96;
  float d0 = dir2_b[0], d1 = dir2_b[1], d2 = dir2_b[2];
  for (int c = 0; c < 96; ++c) {
    float v = dh[base + c];
    d0 += v * dir2_w[c];
    d1 += v * dir2_w[96 + c];
    d2 += v * dir2_w[192 + c];
  }
  float3 dy = make_float3(tanhf(d0) * exp_scale[0], tanhf(d1) * exp_scale[1], tanhf(d2) * exp_scale[2]);
  float3 dz = from_yup(dy);
  st3(out_dx, i, dz);
  if (write_cand != 0) {
    if (u.num_tets == 0) {
      float3 step = mul3d(ld3(grad, i), -0.65f / fmaxf(diag_h[i], 1e-4f));
      step = mul3d(step, fminf(1.0f, 0.04f / fmaxf(len3d(step), 1e-12f)));
      float3 err = sub3d(dz, step);
      dz = add3d(step, mul3d(err, fminf(1.0f, 0.5f * len3d(step) / fmaxf(len3d(err), 1e-12f))));
    }
    float3 xc = add3d(ld3(x, i), dz);
    if (u.has_floor != 0 && xc.z < u.floor_z && (u.soft_attach != 0 || pinned[i] == 0)) {
      xc.z = u.floor_z;
      proj_flag[i] = 1;
    }
    st3(x_cand, i, xc);
  }
}

/* ==================== 5. Analytical Step, DAT & Velocity ==================== */

__global__ void cu_analytical_step(
    CudaStepParams u, const float *x, const float *grad, const float *diag_h,
    const uint8_t *pinned, float *x_cand, const float *x_prev_iter, uint8_t *proj_flag) {
  int i = blockIdx.x * blockDim.x + threadIdx.x;
  if (i >= u.num_verts) return;
  proj_flag[i] = 0;
  float3 xi = ld3(x, i);
  if (u.soft_attach == 0 && pinned[i] != 0) { st3(x_cand, i, xi); return; }
  float inv_h = -0.65f / fmaxf(diag_h[i], 1e-4f);
  float3 d = mul3d(ld3(grad, i), inv_h);
  d.x = clampf(d.x, -0.04f, 0.04f);
  d.y = clampf(d.y, -0.04f, 0.04f);
  d.z = clampf(d.z, -0.04f, 0.04f);
  float3 xc = add3d(xi, d);
  if (u.chebyshev_omega > 1.0f) {
    float3 xp = ld3(x_prev_iter, i);
    float3 x_cheb = add3d(xp, mul3d(sub3d(xc, xp), u.chebyshev_omega));
    float3 sc = sub3d(x_cheb, xi);
    float sl = len3d(sc);
    if (sl > 0.04f) x_cheb = add3d(xi, mul3d(sc, 0.04f / sl));
    xc = x_cheb;
  }
  if (u.has_floor != 0 && xc.z < u.floor_z) {
    xc.z = u.floor_z;
    proj_flag[i] = 1;
  }
  st3(x_cand, i, xc);
}

__global__ void cu_strain_accum(
    CudaStepParams u, const float *x_cand, const float *mass, const uint8_t *pinned,
    const int32_t *edges, const float *edge_rest, const uint8_t *edge_dead,
    int32_t pass, const uint32_t *wake_cur, float *dx_acc, uint32_t *deg_acc) {
  int ei = blockIdx.x * blockDim.x + threadIdx.x;
  if (ei >= u.num_edges || (edge_dead && edge_dead[ei] != 0)) return;
  float rl = edge_rest[ei];
  if (rl <= 1e-6f) return;
  int a = edges[ei * 2 + 0], b = edges[ei * 2 + 1];
  if (pass > 0 && wake_cur[a] == 0u && wake_cur[b] == 0u) return;
  float wa = (u.soft_attach == 0 && pinned[a] != 0) ? 0.0f : (1.0f / fmaxf(mass[a], 1e-7f));
  float wb = (u.soft_attach == 0 && pinned[b] != 0) ? 0.0f : (1.0f / fmaxf(mass[b], 1e-7f));
  float wsum = wa + wb;
  if (wsum <= 1e-12f) return;
  float3 pa = ld3(x_cand, a), pb = ld3(x_cand, b);
  float3 d = sub3d(pb, pa);
  float dist = len3d(d);
  float max_len = rl * u.strain_limit;
  if (dist <= max_len || dist <= 1e-7f) return;
  float3 corr = mul3d(d, (dist - max_len) / dist);
  if (wa > 0.0f) {
    atomic_add_v3d(dx_acc, a, mul3d(corr, wa / wsum));
    atomicAdd(&deg_acc[a], 1u);
  }
  if (wb > 0.0f) {
    atomic_add_v3d(dx_acc, b, mul3d(corr, -wb / wsum));
    atomicAdd(&deg_acc[b], 1u);
  }
}

__global__ void cu_strain_apply(
    CudaStepParams u, float *x_cand, const float *dx_acc, const uint32_t *deg_acc,
    uint32_t *wake_next, const uint8_t *pinned, uint8_t *proj_flag) {
  int i = blockIdx.x * blockDim.x + threadIdx.x;
  if (i >= u.num_verts) return;
  uint32_t deg = deg_acc[i];
  if (deg == 0u) return;
  float s = fminf(1.0f, 1.45f / static_cast<float>(deg));
  float3 xn = add3d(ld3(x_cand, i), mul3d(ld3(dx_acc, i), s));
  if (u.has_floor != 0 && xn.z < u.floor_z && (u.soft_attach != 0 || pinned[i] == 0)) {
    xn.z = u.floor_z;
  }
  st3(x_cand, i, xn);
  wake_next[i] = 1u;
  proj_flag[i] = 1;
}

__global__ void cu_dat_init_body(
    CudaStepParams u, const float *x, float *x_cand, const uint8_t *pinned,
    const float *body_pts, const float *body_nrm, const uint8_t *body_valid,
    const float *body_disp, uint32_t *frac, uint32_t *trunc_count, uint8_t *proj_flag) {
  int i = blockIdx.x * blockDim.x + threadIdx.x;
  if (i >= u.num_verts) return;
  float f = 1.0f;
  if (u.enable_dat != 0 && body_valid[i] != 0 && (u.soft_attach != 0 || pinned[i] == 0)) {
    float3 xi = ld3(x, i), xc = ld3(x_cand, i);
    float3 bp = ld3(body_pts, i), bn = ld3(body_nrm, i);
    float3 bd = (u.joint_body_dat != 0) ? ld3(body_disp, i) : make_float3(0.0f, 0.0f, 0.0f);
    float3 plane_pt = add3d(bp, mul3d(bn, u.body_thickness));
    float gap_cur = dot3d(sub3d(xi, plane_pt), bn);
    float gap_cand = dot3d(sub3d(xc, plane_pt), bn);
    if (gap_cand < 0.0f) {
      float gap_target = (gap_cur > 1e-4f)
          ? ((1.0f - u.dat_gamma) * fminf(gap_cur, u.body_thickness * 0.25f))
          : 0.0f;
      float dn = gap_target - gap_cand;
      float3 xc_proj = add3d(xc, mul3d(bn, dn));
      if (u.joint_body_dat != 0 && dot3d(bd, bn) > 0.0f) {
        float gap_m = dot3d(sub3d(xc_proj, add3d(plane_pt, bd)), bn);
        if (gap_m < 0.0f) {
          dn += -gap_m;
          xc_proj = add3d(xc_proj, mul3d(bn, -gap_m));
        }
      }
      if (u.body_friction > 0.0f && dn > 0.0f) {
        float3 rel_t = sub3d(sub3d(xc_proj, xi), bd);
        rel_t = sub3d(rel_t, mul3d(bn, dot3d(rel_t, bn)));
        float t_len = len3d(rel_t);
        if (t_len > 1e-8f) {
          float scale = fminf(1.0f, (u.body_friction * dn) / t_len);
          xc_proj = sub3d(xc_proj, mul3d(rel_t, scale));
        }
      }
      st3(x_cand, i, xc_proj);
      proj_flag[i] = 1;
      atomicAdd(trunc_count, 1u);
    }
  }
  frac[i] = __float_as_uint(f);
}

__global__ void cu_dat_vt_clip(
    CudaStepParams u, const float *x, const float *x_cand, const int32_t *tris,
    const int32_t *vt_pairs, const uint32_t *cfl_state, uint32_t *frac) {
  uint32_t n_vt = min(cfl_state[0], static_cast<uint32_t>(u.max_vt_pairs));
  for (uint32_t pi = blockIdx.x * blockDim.x + threadIdx.x; pi < n_vt; pi += gridDim.x * blockDim.x) {
    int vi = vt_pairs[pi * 2 + 0], ti = vt_pairs[pi * 2 + 1];
    int t0 = tris[ti * 3 + 0], t1 = tris[ti * 3 + 1], t2 = tris[ti * 3 + 2];
    float3 pv = ld3(x, vi), a = ld3(x, t0), b = ld3(x, t1), c = ld3(x, t2);
    float3 bary;
    float3 cp = closest_point_trid(a, b, c, pv, bary);
    float3 sep = sub3d(pv, cp);
    float dist = len3d(sep);
    if (dist <= 1e-7f) continue;
    float3 n = mul3d(sep, 1.0f / dist);
    float3 plane_pt = mul3d(add3d(pv, cp), 0.5f);
    float eps = 0.5f * fminf(dist * 0.25f, u.self_thickness * 0.25f);
    float tv = plane_truncation_cu(pv, sub3d(ld3(x_cand, vi), pv), n, plane_pt, u.dat_gamma, eps);
    float t_0 = plane_truncation_cu(a, sub3d(ld3(x_cand, t0), a), neg3d(n), plane_pt, u.dat_gamma, eps);
    float t_1 = plane_truncation_cu(b, sub3d(ld3(x_cand, t1), b), neg3d(n), plane_pt, u.dat_gamma, eps);
    float t_2 = plane_truncation_cu(c, sub3d(ld3(x_cand, t2), c), neg3d(n), plane_pt, u.dat_gamma, eps);
    if (tv < 1.0f) atomic_min_nonneg_f(&frac[vi], tv);
    if (t_0 < 1.0f) atomic_min_nonneg_f(&frac[t0], t_0);
    if (t_1 < 1.0f) atomic_min_nonneg_f(&frac[t1], t_1);
    if (t_2 < 1.0f) atomic_min_nonneg_f(&frac[t2], t_2);
  }
}

__global__ void cu_dat_ee_clip(
    CudaStepParams u, const float *x, const float *x_cand, const int32_t *edges,
    const int32_t *ee_pairs, const uint32_t *cfl_state, uint32_t *frac) {
  uint32_t n_ee = min(cfl_state[1], static_cast<uint32_t>(u.max_ee_pairs));
  for (uint32_t pi = blockIdx.x * blockDim.x + threadIdx.x; pi < n_ee; pi += gridDim.x * blockDim.x) {
    int ei = ee_pairs[pi * 2 + 0], ej = ee_pairs[pi * 2 + 1];
    int a0 = edges[ei * 2 + 0], a1 = edges[ei * 2 + 1];
    int b0 = edges[ej * 2 + 0], b1 = edges[ej * 2 + 1];
    float3 pa = ld3(x, a0), pb = ld3(x, a1), pc = ld3(x, b0), pd = ld3(x, b1);
    float s = 0.0f, t = 0.0f;
    closest_ee_d(pa, pb, pc, pd, s, t);
    float3 p1 = add3d(pa, mul3d(sub3d(pb, pa), s));
    float3 p2 = add3d(pc, mul3d(sub3d(pd, pc), t));
    float3 sep = sub3d(p1, p2);
    float dist = len3d(sep);
    if (dist <= 1e-7f) continue;
    float3 n = mul3d(sep, 1.0f / dist);
    float3 plane_pt = mul3d(add3d(p1, p2), 0.5f);
    float eps = 0.5f * fminf(dist * 0.25f, u.self_thickness * 0.25f);
    float ta0 = plane_truncation_cu(pa, sub3d(ld3(x_cand, a0), pa), n, plane_pt, u.dat_gamma, eps);
    float ta1 = plane_truncation_cu(pb, sub3d(ld3(x_cand, a1), pb), n, plane_pt, u.dat_gamma, eps);
    float tb0 = plane_truncation_cu(pc, sub3d(ld3(x_cand, b0), pc), neg3d(n), plane_pt, u.dat_gamma, eps);
    float tb1 = plane_truncation_cu(pd, sub3d(ld3(x_cand, b1), pd), neg3d(n), plane_pt, u.dat_gamma, eps);
    if (ta0 < 1.0f) atomic_min_nonneg_f(&frac[a0], ta0);
    if (ta1 < 1.0f) atomic_min_nonneg_f(&frac[a1], ta1);
    if (tb0 < 1.0f) atomic_min_nonneg_f(&frac[b0], tb0);
    if (tb1 < 1.0f) atomic_min_nonneg_f(&frac[b1], tb1);
  }
}

__global__ void cu_dat_apply_history(
    CudaStepParams u, float *x, const float *x_cand, const float *grad,
    const uint32_t *frac, float *hist_grad, float *hist_dx, uint32_t *trunc_count, float *x_prev_iter,
    const uint8_t *pinned, const uint8_t *proj_flag) {
  int i = blockIdx.x * blockDim.x + threadIdx.x;
  if (i >= u.num_verts) return;
  float3 xo = ld3(x, i);
  float3 xc = ld3(x_cand, i);
  float f = (u.enable_dat != 0) ? __uint_as_float(frac[i]) : 1.0f;
  bool clipped = (f < 0.9999f);
  float3 xn = clipped ? add3d(xo, mul3d(sub3d(xc, xo), f)) : xc;
  if (clipped) atomicAdd(trunc_count, 1u);
  bool floor_hit = false;
  if (u.has_floor != 0 && xn.z < u.floor_z && (u.soft_attach != 0 || pinned[i] == 0)) {
    xn.z = u.floor_z;
    floor_hit = true;
  }
  bool projected = clipped || floor_hit || (proj_flag[i] != 0);
  st3(x_prev_iter, i, projected ? xn : xo);
  st3(hist_dx, i, sub3d(xn, xo));
  st3(hist_grad, i, ld3(grad, i));
  st3(x, i, xn);
}

__global__ void cu_dat_predict_apply(
    CudaStepParams u, int32_t use_frac, float *x, const float *x_cand,
    const uint32_t *frac, float *x_prev_iter, uint32_t *trunc_count) {
  int i = blockIdx.x * blockDim.x + threadIdx.x;
  if (i >= u.num_verts) return;
  float3 xo = ld3(x, i);
  float3 xc = ld3(x_cand, i);
  float f = (use_frac != 0) ? __uint_as_float(frac[i]) : 1.0f;
  float3 xn = (f < 0.9999f) ? add3d(xo, mul3d(sub3d(xc, xo), f)) : xc;
  if (use_frac != 0 && f < 0.9999f) atomicAdd(trunc_count, 1u);
  st3(x, i, xn);
  st3(x_prev_iter, i, xn);
}

__global__ void cu_update_vel(
    CudaStepParams u, const float *x, const float *x_prev_sub,
    const uint8_t *pinned, const uint8_t *proj_flag, float *vel, float *prev_vel) {
  int i = blockIdx.x * blockDim.x + threadIdx.x;
  if (i >= u.num_verts) return;
  st3(prev_vel, i, ld3(vel, i));
  if (u.soft_attach == 0 && pinned[i] != 0) {
    st3(vel, i, make_float3(0.0f, 0.0f, 0.0f));
    return;
  }
  float3 v = mul3d(sub3d(ld3(x, i), ld3(x_prev_sub, i)), 1.0f / fmaxf(u.sub_dt, 1e-6f));
  if (u.settle_damping > 0.0f && proj_flag[i] != 0) {
    v = mul3d(v, 1.0f - 0.85f * u.settle_damping);
  }
  float spd = len3d(v);
  if (u.vel_sleep_eps > 0.0f && spd < u.vel_sleep_eps) {
    v = mul3d(v, spd / u.vel_sleep_eps);
    spd = len3d(v);
  }
  if (spd > 6.0f) v = mul3d(v, 6.0f / spd);
  st3(vel, i, v);
}

inline int div_up(int n, int d) { return (n + d - 1) / d; }

} /* namespace */

struct CudaContext {
  int32_t V = 0;
  bool has_weights = false;
  bool cfl_dirty = true;
  cudaError_t sticky_err = cudaSuccess;
  cudaStream_t stream = nullptr;

  /* Dynamic vertex state */
  float *d_pos = nullptr, *d_prev_sub = nullptr, *d_prev_iter = nullptr, *d_inert = nullptr, *d_cand = nullptr;
  float *d_sl_dx = nullptr;
  uint32_t *d_sl_cnt = nullptr, *d_sl_wake = nullptr;
  uint8_t *d_proj_flag = nullptr;
  int32_t *d_grab_verts = nullptr;
  float *d_grab_weights = nullptr, *d_grab_offsets = nullptr;
  float *d_vel = nullptr, *d_prev_vel = nullptr;
  float *d_mass = nullptr, *d_pin_targets = nullptr, *d_stiff_sc = nullptr, *d_bend_sc = nullptr;
  float *d_anchor_weights = nullptr, *d_anchor_targets = nullptr;
  float *d_grad = nullptr, *d_diag_h = nullptr;
  float *d_hist_grad = nullptr, *d_hist_dx = nullptr, *d_dx_tmp = nullptr;
  float *d_rms = nullptr, *d_log_scale = nullptr, *d_exp_scale = nullptr, *d_pooled = nullptr;
  uint8_t *d_pinned = nullptr;
  uint32_t *d_frac = nullptr, *d_trunc_cnt = nullptr;

  /* Static mesh topology */
  int32_t *d_tris = nullptr, *d_hinges = nullptr, *d_edges = nullptr, *d_stitches = nullptr, *d_tets = nullptr;
  float *d_tri_dm = nullptr, *d_tri_area = nullptr, *d_tri_ortho = nullptr, *d_hinge_rest = nullptr, *d_hinge_wt = nullptr;
  float *d_edge_rest = nullptr;
  float *d_stitch_rest = nullptr, *d_stitch_scale = nullptr;
  float *d_tet_dm = nullptr, *d_tet_vol = nullptr;
  int32_t *d_csr_row = nullptr, *d_csr_nbr = nullptr;
  uint8_t *d_torn_faces = nullptr, *d_edge_dead = nullptr;

  /* Collider BVH & body contacts */
  BvhNode *d_col_nodes = nullptr;
  int32_t *d_col_order = nullptr, *d_col_tris = nullptr;
  float *d_col_verts = nullptr, *d_col_prev_verts = nullptr;
  float *d_body_pts = nullptr, *d_body_nrm = nullptr, *d_body_disp = nullptr;
  uint8_t *d_body_valid = nullptr;
  int32_t col_bvh_nodes = 0, col_num_tris = 0;
  bool has_prev_col = false;

  /* Meshlet-KNN VT+EE broadphase */
  int32_t *d_ml_off = nullptr, *d_ml_cnt = nullptr, *d_ml_tris = nullptr;
  int32_t *d_ml_e_off = nullptr, *d_ml_e_cnt = nullptr, *d_ml_edges = nullptr;
  int32_t *d_vg8 = nullptr, *d_fa4 = nullptr, *d_ea8 = nullptr;
  int32_t *d_excl_off = nullptr, *d_excl_tris = nullptr;
  int32_t *d_e_excl_off = nullptr, *d_e_excl_edges = nullptr;
  int32_t *d_vt_knn = nullptr, *d_vt_knn_next = nullptr, *d_vt_pairs = nullptr;
  int32_t *d_ee_knn = nullptr, *d_ee_knn_next = nullptr, *d_ee_pairs = nullptr;
  CudaBox16 *d_ml_boxes = nullptr, *d_sb_boxes = nullptr;
  CudaBox16 *d_ml_e_boxes = nullptr, *d_sb_e_boxes = nullptr;
  float *d_pos_snap = nullptr;
  uint32_t *d_cfl_state = nullptr;
  int32_t max_vt_pairs = 0, max_ee_pairs = 0;
  float last_broad_r = -1.0f;
  uint32_t host_cfl_age = 0u;
  bool cfl_age_sync_pending = false;

  /* 113K Learned Optimizer weights & activations */
  bool use_fp16_tc = false;
  int32_t V_pad16 = 0;
  float *w_enc0_w = nullptr, *w_enc0_b = nullptr, *w_enc2_w = nullptr, *w_enc2_b = nullptr;
  float *w_norm1_w = nullptr, *w_norm1_b = nullptr, *w_proj_w = nullptr, *w_proj_b = nullptr;
  float *w_norm2_w = nullptr, *w_norm2_b = nullptr, *w_mlp0_w = nullptr, *w_mlp0_b = nullptr;
  float *w_mlp2_w = nullptr, *w_mlp2_b = nullptr, *w_out_w = nullptr, *w_out_b = nullptr;
  float *w_dir0_w = nullptr, *w_dir0_b = nullptr, *w_dir2_w = nullptr, *w_dir2_b = nullptr;
  float *w_scale0_w = nullptr, *w_scale0_b = nullptr, *w_scale2_w = nullptr, *w_scale2_b = nullptr;
  float *a_h1 = nullptr, *a_h = nullptr, *a_n1 = nullptr, *a_m = nullptr, *a_mlp = nullptr;
  __half *w_enc2_f16 = nullptr, *w_proj_f16 = nullptr, *w_mlp0_f16 = nullptr, *w_mlp2_f16 = nullptr, *w_dir0_f16 = nullptr;
  __half *a_f16_tmp = nullptr;
};

__global__ void cu_f32_to_f16_pad(int32_t M, int32_t M_pad, int32_t K, const float *src, __half *dst) {
  int32_t idx = blockIdx.x * blockDim.x + threadIdx.x;
  int32_t total = M_pad * K;
  if (idx >= total) return;
  int32_t r = idx / K;
  float v = (r < M) ? fmaxf(-65000.0f, fminf(65000.0f, src[idx])) : 0.0f;
  dst[idx] = __float2half_rn(v);
}

/* Tensor-Core WMMA 16x16x16 FP16xFP16 -> FP32 GEMM: C[M,N] = A_f16[M_pad,K] @ B_f16[N,K]^T (+ C if accumulate) */
__global__ void cu_gemm_nt_wmma_f16(
    int32_t M, int32_t N, int32_t K, int32_t accumulate,
    const __half *A, const __half *B, float *C) {
#if defined(__CUDA_ARCH__) && __CUDA_ARCH__ >= 700
  using namespace nvcuda::wmma;
  int warp_m = blockIdx.y * 16;
  int warp_n = blockIdx.x * 16;
  if (warp_m >= M || warp_n >= N) return;
  fragment<matrix_a, 16, 16, 16, half, row_major> a_frag;
  fragment<matrix_b, 16, 16, 16, half, col_major> b_frag;
  fragment<accumulator, 16, 16, 16, float> c_frag;
  fill_fragment(c_frag, 0.0f);
  for (int k = 0; k < K; k += 16) {
    load_matrix_sync(a_frag, A + warp_m * K + k, K);
    load_matrix_sync(b_frag, B + warp_n * K + k, K);
    mma_sync(c_frag, a_frag, b_frag, c_frag);
  }
  __shared__ float smem[16 * 16];
  store_matrix_sync(smem, c_frag, 16, mem_row_major);
  __syncwarp();
  int lane = threadIdx.x;
  for (int e = lane; e < 256; e += 32) {
    int r = warp_m + (e >> 4);
    int c = warp_n + (e & 15);
    if (r < M && c < N) {
      if (accumulate) C[r * N + c] += smem[e];
      else C[r * N + c] = smem[e];
    }
  }
#else
  (void)M; (void)N; (void)K; (void)accumulate; (void)A; (void)B; (void)C;
#endif
}

static void launch_gemm_nt_opt(
    CudaContext *ctx, int32_t M, int32_t N, int32_t K, int32_t accumulate,
    const float *A_f32, const float *B_f32, const __half *B_f16, float *C) {
  cudaStream_t s = ctx->stream;
  if (ctx->use_fp16_tc && B_f16 != nullptr && ctx->a_f16_tmp != nullptr &&
      M <= ctx->V_pad16 && K <= 384 && (N % 16 == 0) && (K % 16 == 0)) {
    int32_t total = ctx->V_pad16 * K;
    cu_f32_to_f16_pad<<<div_up(total, 256), 256, 0, s>>>(M, ctx->V_pad16, K, A_f32, ctx->a_f16_tmp);
    dim3 grid(N / 16, div_up(M, 16));
    cu_gemm_nt_wmma_f16<<<grid, 32, 0, s>>>(M, N, K, accumulate, ctx->a_f16_tmp, B_f16, C);
    return;
  }
  dim3 block(16, 16);
  dim3 grid(div_up(N, 32), div_up(M, 32));
  cu_gemm_nt<<<grid, block, 0, s>>>(M, N, K, accumulate, A_f32, B_f32, C);
}

static void launch_neural_pass(
    CudaContext *ctx, const CudaStepParams &u,
    const float *d_grad_cur, const float *d_grad_prev, const float *d_prev_dx, int32_t write_cand) {
  const int32_t V = ctx->V;
  cudaStream_t s = ctx->stream;
  cu_nn_rms_reduce<<<1, 256, 0, s>>>(V, u.soft_attach, d_grad_cur, ctx->d_pinned, ctx->d_rms);
  cu_nn_features_enc0<<<div_up(V, 128), 128, 0, s>>>(
      V, u.soft_attach, d_grad_cur, d_grad_prev, d_prev_dx, ctx->d_pinned, ctx->d_rms, ctx->d_log_scale,
      ctx->w_enc0_w, ctx->w_enc0_b, ctx->a_h1);
  launch_gemm_nt_opt(ctx, V, 96, 96, 0, ctx->a_h1, ctx->w_enc2_w, ctx->w_enc2_f16, ctx->a_h);
  cu_add_bias_ln96<<<div_up(V, 128), 128, 0, s>>>(V, ctx->a_h, ctx->w_enc2_b, ctx->w_norm1_w, ctx->w_norm1_b, ctx->a_n1);
  cu_csr_graph_mean<<<div_up(V * 96, 256), 256, 0, s>>>(V, ctx->a_n1, ctx->d_csr_row, ctx->d_csr_nbr, ctx->a_m);
  launch_gemm_nt_opt(ctx, V, 96, 96, 1, ctx->a_m, ctx->w_proj_w, ctx->w_proj_f16, ctx->a_h);
  cu_add_bias_ln96<<<div_up(V, 128), 128, 0, s>>>(V, ctx->a_h, ctx->w_proj_b, ctx->w_norm2_w, ctx->w_norm2_b, ctx->a_n1);
  launch_gemm_nt_opt(ctx, V, 384, 96, 0, ctx->a_n1, ctx->w_mlp0_w, ctx->w_mlp0_f16, ctx->a_mlp);
  cu_add_bias_gelu<<<div_up(V * 384, 256), 256, 0, s>>>(V, 384, ctx->a_mlp, ctx->w_mlp0_b);
  launch_gemm_nt_opt(ctx, V, 96, 384, 1, ctx->a_mlp, ctx->w_mlp2_w, ctx->w_mlp2_f16, ctx->a_h);
  cu_add_bias_ln96<<<div_up(V, 128), 128, 0, s>>>(V, ctx->a_h, ctx->w_mlp2_b, ctx->w_out_w, ctx->w_out_b, ctx->a_n1);
  cu_pool_mean96<<<96, 256, 0, s>>>(V, ctx->a_n1, ctx->d_pooled);
  cu_scale_head_apply<<<1, 96, 0, s>>>(
      u.max_log_scale, ctx->d_pooled, ctx->w_scale0_w, ctx->w_scale0_b,
      ctx->w_scale2_w, ctx->w_scale2_b, ctx->d_log_scale, ctx->d_exp_scale);
  launch_gemm_nt_opt(ctx, V, 96, 96, 0, ctx->a_n1, ctx->w_dir0_w, ctx->w_dir0_f16, ctx->a_h1);
  cu_add_bias_silu<<<div_up(V * 96, 256), 256, 0, s>>>(V, 96, ctx->a_h1, ctx->w_dir0_b);
  cu_dir_head_finish<<<div_up(V, 128), 128, 0, s>>>(
      u, write_cand, ctx->a_h1, ctx->w_dir2_w, ctx->w_dir2_b, ctx->d_exp_scale,
      ctx->d_pinned, ctx->d_pos, ctx->d_dx_tmp, ctx->d_cand, ctx->d_grad, ctx->d_diag_h, ctx->d_proj_flag);
}

static void launch_meshlet_broadphase(
    CudaContext *ctx, const CoreState &st, float radius, bool force_rebuild) {
  const auto &ml = st.meshlet;
  cudaStream_t s = ctx->stream;
  const float broad_r = std::max(radius * 1.95f, 0.014f);
  if (std::fabs(broad_r - ctx->last_broad_r) > 1e-6f) {
    force_rebuild = true;
    ctx->last_broad_r = broad_r;
  }
  if (ctx->cfl_age_sync_pending) {
    cudaMemcpyAsync(ctx->d_cfl_state + 3, &ctx->host_cfl_age, sizeof(uint32_t), cudaMemcpyHostToDevice, s);
    ctx->cfl_age_sync_pending = false;
  }
  const float cfl_t = 0.38f * std::max(radius, broad_r - radius);
  CudaMeshletParams m{
      ctx->V, st.num_tris, st.num_edges,
      ml.num_meshlets, ml.num_superboxes, ml.num_edge_meshlets, ml.num_edge_superboxes,
      ctx->max_vt_pairs, ctx->max_ee_pairs, force_rebuild ? 1 : 0,
      radius, broad_r, cfl_t * cfl_t};

  cu_cfl_init<<<1, 1, 0, s>>>(m, ctx->d_cfl_state);
  cu_cfl_check<<<div_up(ctx->V, 256), 256, 0, s>>>(m, ctx->d_pos, ctx->d_pos_snap, ctx->d_cfl_state);
  if (m.num_meshlets > 0) {
    cu_tri_boxes<<<div_up(m.num_meshlets, 128), 128, 0, s>>>(
        m, ctx->d_pos, ctx->d_tris, ctx->d_ml_off, ctx->d_ml_cnt, ctx->d_ml_tris, ctx->d_cfl_state, ctx->d_ml_boxes);
    cu_superboxes<<<div_up(m.num_superboxes, 64), 64, 0, s>>>(
        m.num_superboxes, m.num_meshlets, ctx->d_ml_boxes, ctx->d_cfl_state, ctx->d_sb_boxes);
  }
  if (m.num_edge_meshlets > 0) {
    cu_edge_boxes<<<div_up(m.num_edge_meshlets, 128), 128, 0, s>>>(
        m, ctx->d_pos, ctx->d_edges, ctx->d_ml_e_off, ctx->d_ml_e_cnt, ctx->d_ml_edges,
        ctx->d_cfl_state, ctx->d_ml_e_boxes);
    cu_superboxes<<<div_up(m.num_edge_superboxes, 64), 64, 0, s>>>(
        m.num_edge_superboxes, m.num_edge_meshlets, ctx->d_ml_e_boxes, ctx->d_cfl_state, ctx->d_sb_e_boxes);
  }
  if (st.num_tris > 0) {
    cu_vt_knn<<<div_up(ctx->V, 128), 128, 0, s>>>(
        m, ctx->d_pos, ctx->d_tris, ctx->d_ml_off, ctx->d_ml_cnt, ctx->d_ml_tris,
        ctx->d_ml_boxes, ctx->d_sb_boxes, ctx->d_vg8, ctx->d_fa4, ctx->d_excl_off, ctx->d_excl_tris,
        ctx->d_vt_knn, ctx->d_vt_knn_next, ctx->d_vt_pairs, ctx->d_cfl_state, ctx->d_torn_faces);
    std::swap(ctx->d_vt_knn, ctx->d_vt_knn_next);
  }
  if (st.num_edges > 0 && m.num_edge_meshlets > 0) {
    cu_ee_knn<<<div_up(st.num_edges, 128), 128, 0, s>>>(
        m, ctx->d_pos, ctx->d_edges, ctx->d_ml_e_off, ctx->d_ml_e_cnt, ctx->d_ml_edges,
        ctx->d_ml_e_boxes, ctx->d_sb_e_boxes, ctx->d_ea8, ctx->d_e_excl_off, ctx->d_e_excl_edges,
        ctx->d_ee_knn, ctx->d_ee_knn_next, ctx->d_ee_pairs, ctx->d_cfl_state, ctx->d_edge_dead);
    std::swap(ctx->d_ee_knn, ctx->d_ee_knn_next);
  }
  cu_ml_snap_pos<<<div_up(ctx->V, 256), 256, 0, s>>>(m, ctx->d_pos, ctx->d_pos_snap, ctx->d_cfl_state);
  cu_ml_finalize<<<1, 1, 0, s>>>(m, ctx->d_cfl_state);
}

bool cuda_query_info(AngeloDefBackendInfo *info) {
  int count = 0;
  if (cudaGetDeviceCount(&count) != cudaSuccess || count <= 0) return false;
  cudaDeviceProp prop{};
  if (cudaGetDeviceProperties(&prop, 0) != cudaSuccess) return false;
  info->has_cuda = 1;
  info->gpu_max_threads_per_group = prop.maxThreadsPerBlock;
  std::snprintf(info->device_name, sizeof(info->device_name), "%.127s", prop.name);
  return true;
}

CudaContext *cuda_create(CoreState &st) {
  int count = 0;
  if (cudaGetDeviceCount(&count) != cudaSuccess || count <= 0) return nullptr;
  auto *ctx = new CudaContext();
  const int32_t V = st.num_verts;
  ctx->V = V;
  ctx->max_vt_pairs = std::min(524288, std::max(65536, V * 4));
  ctx->max_ee_pairs = std::min(524288, std::max(65536, std::max(1, st.num_edges) * 4));
  ctx->cfl_dirty = true;
  if (cudaStreamCreate(&ctx->stream) != cudaSuccess) {
    delete ctx;
    return nullptr;
  }

  ctx->d_pos = cu_alloc<float>(st.pos.size(), st.pos.data());
  ctx->d_prev_sub = cu_alloc<float>(st.pos.size(), st.pos.data());
  ctx->d_prev_iter = cu_alloc<float>(st.pos.size(), st.pos.data());
  ctx->d_inert = cu_alloc<float>(static_cast<size_t>(V) * 3);
  ctx->d_cand = cu_alloc<float>(static_cast<size_t>(V) * 3);
  ctx->d_sl_dx = cu_alloc<float>(static_cast<size_t>(V) * 3);
  ctx->d_sl_cnt = cu_alloc<uint32_t>(V);
  ctx->d_sl_wake = cu_alloc<uint32_t>(static_cast<size_t>(V) * 2);
  ctx->d_proj_flag = cu_alloc<uint8_t>(V);
  ctx->d_grab_verts = cu_alloc<int32_t>(st.grab_verts.size(), st.grab_verts.data());
  ctx->d_grab_weights = cu_alloc<float>(st.grab_weights.size(), st.grab_weights.data());
  ctx->d_grab_offsets = cu_alloc<float>(st.grab_offsets.size(), st.grab_offsets.data());
  ctx->d_vel = cu_alloc<float>(st.vel.size(), st.vel.data());
  ctx->d_prev_vel = cu_alloc<float>(st.prev_vel.size(), st.prev_vel.data());
  ctx->d_mass = cu_alloc<float>(st.mass.size(), st.mass.data());
  ctx->d_pinned = cu_alloc<uint8_t>(st.pinned.size(), st.pinned.data());
  ctx->d_pin_targets = cu_alloc<float>(st.pin_targets.size(), st.pin_targets.data());
  ctx->d_anchor_weights = cu_alloc<float>(st.anchor_weights.size(), st.anchor_weights.data());
  ctx->d_anchor_targets = cu_alloc<float>(st.anchor_targets.size(), st.anchor_targets.data());
  ctx->d_stiff_sc = cu_alloc<float>(st.stiff_scale.size(), st.stiff_scale.data());
  ctx->d_bend_sc = cu_alloc<float>(st.bend_scale.size(), st.bend_scale.data());
  ctx->d_grad = cu_alloc<float>(static_cast<size_t>(V) * 3);
  ctx->d_diag_h = cu_alloc<float>(V);
  ctx->d_hist_grad = cu_alloc<float>(st.hist_grad.size(), st.hist_grad.data());
  ctx->d_hist_dx = cu_alloc<float>(st.hist_dx.size(), st.hist_dx.data());
  ctx->d_dx_tmp = cu_alloc<float>(static_cast<size_t>(V) * 3);
  ctx->d_frac = cu_alloc<uint32_t>(V);
  ctx->d_trunc_cnt = cu_alloc<uint32_t>(1);
  ctx->d_rms = cu_alloc<float>(1);
  ctx->d_log_scale = cu_alloc<float>(3, st.log_scale);
  ctx->d_exp_scale = cu_alloc<float>(3);
  ctx->d_pooled = cu_alloc<float>(96);

  ctx->d_tris = cu_alloc<int32_t>(st.tris.size(), st.tris.data());
  ctx->d_tri_dm = cu_alloc<float>(st.tri_dm_inv.size(), st.tri_dm_inv.data());
  ctx->d_tri_area = cu_alloc<float>(st.tri_area.size(), st.tri_area.data());
  ctx->d_tri_ortho = cu_alloc<float>(st.tri_ortho.size(), st.tri_ortho.data());
  ctx->d_torn_faces = cu_alloc<uint8_t>(st.torn_faces.size(), st.torn_faces.data());
  ctx->d_hinges = cu_alloc<int32_t>(st.hinges.size(), st.hinges.data());
  ctx->d_hinge_rest = cu_alloc<float>(st.hinge_rest.size(), st.hinge_rest.data());
  ctx->d_hinge_wt = cu_alloc<float>(st.hinge_weight.size(), st.hinge_weight.data());
  ctx->d_edges = cu_alloc<int32_t>(st.edges.size(), st.edges.data());
  ctx->d_edge_rest = cu_alloc<float>(st.edge_rest_len.size(), st.edge_rest_len.data());
  ctx->d_edge_dead = cu_alloc<uint8_t>(st.edge_dead.size(), st.edge_dead.data());
  ctx->d_stitches = cu_alloc<int32_t>(st.stitches.size(), st.stitches.data());
  ctx->d_stitch_rest = cu_alloc<float>(st.stitch_rest.size(), st.stitch_rest.data());
  ctx->d_stitch_scale = cu_alloc<float>(st.stitch_scale.size(), st.stitch_scale.data());
  ctx->d_tets = cu_alloc<int32_t>(st.tets.size(), st.tets.data());
  ctx->d_tet_dm = cu_alloc<float>(st.tet_dm_inv.size(), st.tet_dm_inv.data());
  ctx->d_tet_vol = cu_alloc<float>(st.tet_vol.size(), st.tet_vol.data());
  ctx->d_csr_row = cu_alloc<int32_t>(st.csr_row_ptr.size(), st.csr_row_ptr.data());
  ctx->d_csr_nbr = cu_alloc<int32_t>(st.csr_nbrs.size(), st.csr_nbrs.data());

  ctx->d_body_pts = cu_alloc<float>(static_cast<size_t>(V) * 3);
  ctx->d_body_nrm = cu_alloc<float>(static_cast<size_t>(V) * 3);
  ctx->d_body_disp = cu_alloc<float>(static_cast<size_t>(V) * 3);
  ctx->d_body_valid = cu_alloc<uint8_t>(V);
  ctx->d_col_nodes = cu_alloc<BvhNode>(1);
  ctx->d_col_order = cu_alloc<int32_t>(1);
  ctx->d_col_tris = cu_alloc<int32_t>(1);
  ctx->d_col_verts = cu_alloc<float>(3);
  ctx->d_col_prev_verts = cu_alloc<float>(3);

  const auto &ml = st.meshlet;
  ctx->d_ml_off = cu_alloc<int32_t>(ml.ml_tri_off.size(), ml.ml_tri_off.data());
  ctx->d_ml_cnt = cu_alloc<int32_t>(ml.ml_tri_cnt.size(), ml.ml_tri_cnt.data());
  ctx->d_ml_tris = cu_alloc<int32_t>(ml.ml_tris.size(), ml.ml_tris.data());
  ctx->d_ml_e_off = cu_alloc<int32_t>(ml.ml_edge_off.size(), ml.ml_edge_off.data());
  ctx->d_ml_e_cnt = cu_alloc<int32_t>(ml.ml_edge_cnt.size(), ml.ml_edge_cnt.data());
  ctx->d_ml_edges = cu_alloc<int32_t>(ml.ml_edges.size(), ml.ml_edges.data());
  ctx->d_vg8 = cu_alloc<int32_t>(ml.vert_graph8.size(), ml.vert_graph8.data());
  ctx->d_fa4 = cu_alloc<int32_t>(ml.face_adj4.size(), ml.face_adj4.data());
  ctx->d_ea8 = cu_alloc<int32_t>(ml.edge_adj8.size(), ml.edge_adj8.data());
  ctx->d_excl_off = cu_alloc<int32_t>(ml.vert_excl_off.size(), ml.vert_excl_off.data());
  ctx->d_excl_tris = cu_alloc<int32_t>(ml.vert_excl_tris.size(), ml.vert_excl_tris.data());
  ctx->d_e_excl_off = cu_alloc<int32_t>(ml.edge_excl_off.size(), ml.edge_excl_off.data());
  ctx->d_e_excl_edges = cu_alloc<int32_t>(ml.edge_excl_edges.size(), ml.edge_excl_edges.data());

  std::vector<int32_t> neg_vt(static_cast<size_t>(V) * 4, -1);
  std::vector<int32_t> neg_ee(static_cast<size_t>(std::max(1, st.num_edges)) * 4, -1);
  ctx->d_vt_knn = cu_alloc<int32_t>(neg_vt.size(), neg_vt.data());
  ctx->d_vt_knn_next = cu_alloc<int32_t>(neg_vt.size(), neg_vt.data());
  ctx->d_ee_knn = cu_alloc<int32_t>(neg_ee.size(), neg_ee.data());
  ctx->d_ee_knn_next = cu_alloc<int32_t>(neg_ee.size(), neg_ee.data());
  ctx->d_vt_pairs = cu_alloc<int32_t>(static_cast<size_t>(ctx->max_vt_pairs) * 2);
  ctx->d_ee_pairs = cu_alloc<int32_t>(static_cast<size_t>(ctx->max_ee_pairs) * 2);
  ctx->d_ml_boxes = cu_alloc<CudaBox16>(std::max(1, ml.num_meshlets));
  ctx->d_sb_boxes = cu_alloc<CudaBox16>(std::max(1, ml.num_superboxes));
  ctx->d_ml_e_boxes = cu_alloc<CudaBox16>(std::max(1, ml.num_edge_meshlets));
  ctx->d_sb_e_boxes = cu_alloc<CudaBox16>(std::max(1, ml.num_edge_superboxes));
  ctx->d_pos_snap = cu_alloc<float>(st.pos.size(), st.pos.data());
  ctx->d_cfl_state = cu_alloc<uint32_t>(4);

  if (st.weights.valid()) {
    ctx->has_weights = true;
    const auto &w = st.weights;
    ctx->w_enc0_w = cu_alloc<float>(w.enc0_w.size(), w.enc0_w.data());
    ctx->w_enc0_b = cu_alloc<float>(w.enc0_b.size(), w.enc0_b.data());
    ctx->w_enc2_w = cu_alloc<float>(w.enc2_w.size(), w.enc2_w.data());
    ctx->w_enc2_b = cu_alloc<float>(w.enc2_b.size(), w.enc2_b.data());
    ctx->w_norm1_w = cu_alloc<float>(w.norm1_w.size(), w.norm1_w.data());
    ctx->w_norm1_b = cu_alloc<float>(w.norm1_b.size(), w.norm1_b.data());
    ctx->w_proj_w = cu_alloc<float>(w.proj_w.size(), w.proj_w.data());
    ctx->w_proj_b = cu_alloc<float>(w.proj_b.size(), w.proj_b.data());
    ctx->w_norm2_w = cu_alloc<float>(w.norm2_w.size(), w.norm2_w.data());
    ctx->w_norm2_b = cu_alloc<float>(w.norm2_b.size(), w.norm2_b.data());
    ctx->w_mlp0_w = cu_alloc<float>(w.mlp0_w.size(), w.mlp0_w.data());
    ctx->w_mlp0_b = cu_alloc<float>(w.mlp0_b.size(), w.mlp0_b.data());
    ctx->w_mlp2_w = cu_alloc<float>(w.mlp2_w.size(), w.mlp2_w.data());
    ctx->w_mlp2_b = cu_alloc<float>(w.mlp2_b.size(), w.mlp2_b.data());
    ctx->w_out_w = cu_alloc<float>(w.out_norm_w.size(), w.out_norm_w.data());
    ctx->w_out_b = cu_alloc<float>(w.out_norm_b.size(), w.out_norm_b.data());
    ctx->w_dir0_w = cu_alloc<float>(w.dir0_w.size(), w.dir0_w.data());
    ctx->w_dir0_b = cu_alloc<float>(w.dir0_b.size(), w.dir0_b.data());
    ctx->w_dir2_w = cu_alloc<float>(w.dir2_w.size(), w.dir2_w.data());
    ctx->w_dir2_b = cu_alloc<float>(w.dir2_b.size(), w.dir2_b.data());
    ctx->w_scale0_w = cu_alloc<float>(w.scale0_w.size(), w.scale0_w.data());
    ctx->w_scale0_b = cu_alloc<float>(w.scale0_b.size(), w.scale0_b.data());
    ctx->w_scale2_w = cu_alloc<float>(w.scale2_w.size(), w.scale2_w.data());
    ctx->w_scale2_b = cu_alloc<float>(w.scale2_b.size(), w.scale2_b.data());
    ctx->a_h1 = cu_alloc<float>(static_cast<size_t>(V) * 96);
    ctx->a_h = cu_alloc<float>(static_cast<size_t>(V) * 96);
    ctx->a_n1 = cu_alloc<float>(static_cast<size_t>(V) * 96);
    ctx->a_m = cu_alloc<float>(static_cast<size_t>(V) * 96);
    ctx->a_mlp = cu_alloc<float>(static_cast<size_t>(V) * 384);

    cudaDeviceProp prop{};
    cudaFuncAttributes attr{};
    const char *fp32_env = std::getenv("ANGELO_DEFORMABLE_FP32_NN");
    const char *fp16_env = std::getenv("ANGELO_DEFORMABLE_FP16_NN");
    bool force_fp32 = (fp32_env && fp32_env[0] == '1');
    bool force_fp16 = (fp16_env && fp16_env[0] == '1');
    bool want_fp16 = !force_fp32 && (force_fp16 || V >= 2048);
    bool bin_has_wmma = (cudaFuncGetAttributes(&attr, cu_gemm_nt_wmma_f16) == cudaSuccess &&
                         attr.binaryVersion >= 70 && attr.ptxVersion >= 70);
    if (want_fp16 && bin_has_wmma && cudaGetDeviceProperties(&prop, 0) == cudaSuccess && prop.major >= 7) {
      auto upload_f16 = [](const std::vector<float> &src) -> __half * {
        std::vector<__half> h(src.size());
        for (size_t i = 0; i < src.size(); ++i) {
          float raw = std::isfinite(src[i]) ? src[i] : 0.0f;
          float v = std::max(-65000.0f, std::min(65000.0f, raw));
          h[i] = __float2half(v);
        }
        return cu_alloc<__half>(h.size(), h.data());
      };
      ctx->V_pad16 = ((V + 15) / 16) * 16;
      ctx->w_enc2_f16 = upload_f16(w.enc2_w);
      ctx->w_proj_f16 = upload_f16(w.proj_w);
      ctx->w_mlp0_f16 = upload_f16(w.mlp0_w);
      ctx->w_mlp2_f16 = upload_f16(w.mlp2_w);
      ctx->w_dir0_f16 = upload_f16(w.dir0_w);
      ctx->a_f16_tmp = cu_alloc<__half>(static_cast<size_t>(ctx->V_pad16) * 384);
      ctx->use_fp16_tc = (ctx->w_enc2_f16 && ctx->w_proj_f16 && ctx->w_mlp0_f16 &&
                          ctx->w_mlp2_f16 && ctx->w_dir0_f16 && ctx->a_f16_tmp);
    }
  }

  const bool weights_ok = !ctx->has_weights || (
      ctx->w_enc0_w && ctx->w_enc0_b && ctx->w_enc2_w && ctx->w_enc2_b &&
      ctx->w_norm1_w && ctx->w_norm1_b && ctx->w_proj_w && ctx->w_proj_b &&
      ctx->w_norm2_w && ctx->w_norm2_b && ctx->w_mlp0_w && ctx->w_mlp0_b &&
      ctx->w_mlp2_w && ctx->w_mlp2_b && ctx->w_out_w && ctx->w_out_b &&
      ctx->w_dir0_w && ctx->w_dir0_b && ctx->w_dir2_w && ctx->w_dir2_b &&
      ctx->w_scale0_w && ctx->w_scale0_b && ctx->w_scale2_w && ctx->w_scale2_b &&
      ctx->a_h1 && ctx->a_h && ctx->a_n1 && ctx->a_m && ctx->a_mlp);
  const bool ml_ok =
      (ml.ml_tri_off.empty() || ctx->d_ml_off) && (ml.ml_tri_cnt.empty() || ctx->d_ml_cnt) &&
      (ml.ml_tris.empty() || ctx->d_ml_tris) && (ml.ml_edge_off.empty() || ctx->d_ml_e_off) &&
      (ml.ml_edge_cnt.empty() || ctx->d_ml_e_cnt) && (ml.ml_edges.empty() || ctx->d_ml_edges) &&
      (ml.vert_graph8.empty() || ctx->d_vg8) && (ml.face_adj4.empty() || ctx->d_fa4) &&
      (ml.edge_adj8.empty() || ctx->d_ea8) && (ml.vert_excl_off.empty() || ctx->d_excl_off) &&
      (ml.vert_excl_tris.empty() || ctx->d_excl_tris) && (ml.edge_excl_off.empty() || ctx->d_e_excl_off) &&
      (ml.edge_excl_edges.empty() || ctx->d_e_excl_edges) &&
      ctx->d_ml_boxes && ctx->d_sb_boxes && ctx->d_ml_e_boxes && ctx->d_sb_e_boxes && ctx->d_pos_snap;
  if (!ctx->d_pos || !ctx->d_prev_sub || !ctx->d_prev_iter || !ctx->d_inert || !ctx->d_cand ||
      !ctx->d_vel || !ctx->d_prev_vel || !ctx->d_pinned || !ctx->d_pin_targets ||
      !ctx->d_anchor_weights || !ctx->d_anchor_targets ||
      !ctx->d_stiff_sc || !ctx->d_bend_sc ||
      !ctx->d_hist_grad || !ctx->d_hist_dx || !ctx->d_dx_tmp || !ctx->d_frac || !ctx->d_trunc_cnt ||
      !ctx->d_rms || !ctx->d_log_scale || !ctx->d_exp_scale || !ctx->d_pooled ||
      !ctx->d_grad || !ctx->d_mass || !ctx->d_diag_h ||
      !ctx->d_sl_dx || !ctx->d_sl_cnt || !ctx->d_sl_wake || !ctx->d_proj_flag ||
      !ctx->d_grab_verts || !ctx->d_grab_weights || !ctx->d_grab_offsets ||
      !ctx->d_body_pts || !ctx->d_body_nrm || !ctx->d_body_disp || !ctx->d_body_valid ||
      !ctx->d_col_nodes || !ctx->d_col_order || !ctx->d_col_tris || !ctx->d_col_verts || !ctx->d_col_prev_verts ||
      (!st.csr_row_ptr.empty() && !ctx->d_csr_row) || (!st.csr_nbrs.empty() && !ctx->d_csr_nbr) ||
      (st.num_tris > 0 && (!ctx->d_tris || !ctx->d_tri_dm || !ctx->d_tri_area || !ctx->d_tri_ortho || !ctx->d_torn_faces)) ||
      (st.num_hinges > 0 && (!ctx->d_hinges || !ctx->d_hinge_rest || !ctx->d_hinge_wt)) ||
      (st.num_edges > 0 && (!ctx->d_edges || !ctx->d_edge_rest || !ctx->d_edge_dead)) ||
      (st.num_stitches > 0 && (!ctx->d_stitches || !ctx->d_stitch_rest || !ctx->d_stitch_scale)) ||
      (st.num_tets > 0 && (!ctx->d_tets || !ctx->d_tet_dm || !ctx->d_tet_vol)) ||
      !ctx->d_vt_knn || !ctx->d_vt_knn_next ||
      !ctx->d_ee_knn || !ctx->d_ee_knn_next || !ctx->d_vt_pairs || !ctx->d_ee_pairs ||
      !ctx->d_cfl_state || !ml_ok || !weights_ok) {
    cuda_destroy(ctx);
    return nullptr;
  }
  return ctx;
}

void cuda_destroy(CudaContext *ctx) {
  if (!ctx) return;
  if (ctx->stream) cudaStreamSynchronize(ctx->stream);
  cudaFree(ctx->d_pos); cudaFree(ctx->d_prev_sub); cudaFree(ctx->d_prev_iter); cudaFree(ctx->d_inert); cudaFree(ctx->d_cand);
  cudaFree(ctx->d_sl_dx); cudaFree(ctx->d_sl_cnt); cudaFree(ctx->d_sl_wake); cudaFree(ctx->d_proj_flag);
  cudaFree(ctx->d_grab_verts); cudaFree(ctx->d_grab_weights); cudaFree(ctx->d_grab_offsets);
  cudaFree(ctx->d_vel); cudaFree(ctx->d_prev_vel);
  cudaFree(ctx->d_mass); cudaFree(ctx->d_pinned); cudaFree(ctx->d_pin_targets);
  cudaFree(ctx->d_anchor_weights); cudaFree(ctx->d_anchor_targets);
  cudaFree(ctx->d_stiff_sc); cudaFree(ctx->d_bend_sc);
  cudaFree(ctx->d_grad); cudaFree(ctx->d_diag_h);
  cudaFree(ctx->d_hist_grad); cudaFree(ctx->d_hist_dx); cudaFree(ctx->d_dx_tmp);
  cudaFree(ctx->d_frac); cudaFree(ctx->d_trunc_cnt);
  cudaFree(ctx->d_rms); cudaFree(ctx->d_log_scale); cudaFree(ctx->d_exp_scale); cudaFree(ctx->d_pooled);
  cudaFree(ctx->d_tris); cudaFree(ctx->d_tri_dm); cudaFree(ctx->d_tri_area); cudaFree(ctx->d_tri_ortho);
  cudaFree(ctx->d_torn_faces);
  cudaFree(ctx->d_hinges); cudaFree(ctx->d_hinge_rest); cudaFree(ctx->d_hinge_wt);
  cudaFree(ctx->d_edges); cudaFree(ctx->d_edge_rest); cudaFree(ctx->d_edge_dead); cudaFree(ctx->d_stitches); cudaFree(ctx->d_stitch_rest); cudaFree(ctx->d_stitch_scale);
  cudaFree(ctx->d_tets); cudaFree(ctx->d_tet_dm); cudaFree(ctx->d_tet_vol);
  cudaFree(ctx->d_csr_row); cudaFree(ctx->d_csr_nbr);
  cudaFree(ctx->d_col_nodes); cudaFree(ctx->d_col_order); cudaFree(ctx->d_col_tris);
  cudaFree(ctx->d_col_verts); cudaFree(ctx->d_col_prev_verts);
  cudaFree(ctx->d_body_pts); cudaFree(ctx->d_body_nrm); cudaFree(ctx->d_body_disp); cudaFree(ctx->d_body_valid);
  cudaFree(ctx->d_ml_off); cudaFree(ctx->d_ml_cnt); cudaFree(ctx->d_ml_tris);
  cudaFree(ctx->d_ml_e_off); cudaFree(ctx->d_ml_e_cnt); cudaFree(ctx->d_ml_edges);
  cudaFree(ctx->d_vg8); cudaFree(ctx->d_fa4); cudaFree(ctx->d_ea8);
  cudaFree(ctx->d_excl_off); cudaFree(ctx->d_excl_tris);
  cudaFree(ctx->d_e_excl_off); cudaFree(ctx->d_e_excl_edges);
  cudaFree(ctx->d_vt_knn); cudaFree(ctx->d_vt_knn_next); cudaFree(ctx->d_vt_pairs);
  cudaFree(ctx->d_ee_knn); cudaFree(ctx->d_ee_knn_next); cudaFree(ctx->d_ee_pairs);
  cudaFree(ctx->d_ml_boxes); cudaFree(ctx->d_sb_boxes);
  cudaFree(ctx->d_ml_e_boxes); cudaFree(ctx->d_sb_e_boxes);
  cudaFree(ctx->d_pos_snap); cudaFree(ctx->d_cfl_state);
  cudaFree(ctx->w_enc0_w); cudaFree(ctx->w_enc0_b); cudaFree(ctx->w_enc2_w); cudaFree(ctx->w_enc2_b);
  cudaFree(ctx->w_norm1_w); cudaFree(ctx->w_norm1_b); cudaFree(ctx->w_proj_w); cudaFree(ctx->w_proj_b);
  cudaFree(ctx->w_norm2_w); cudaFree(ctx->w_norm2_b); cudaFree(ctx->w_mlp0_w); cudaFree(ctx->w_mlp0_b);
  cudaFree(ctx->w_mlp2_w); cudaFree(ctx->w_mlp2_b); cudaFree(ctx->w_out_w); cudaFree(ctx->w_out_b);
  cudaFree(ctx->w_dir0_w); cudaFree(ctx->w_dir0_b); cudaFree(ctx->w_dir2_w); cudaFree(ctx->w_dir2_b);
  cudaFree(ctx->w_scale0_w); cudaFree(ctx->w_scale0_b); cudaFree(ctx->w_scale2_w); cudaFree(ctx->w_scale2_b);
  cudaFree(ctx->a_h1); cudaFree(ctx->a_h); cudaFree(ctx->a_n1); cudaFree(ctx->a_m); cudaFree(ctx->a_mlp);
  cudaFree(ctx->w_enc2_f16); cudaFree(ctx->w_proj_f16); cudaFree(ctx->w_mlp0_f16);
  cudaFree(ctx->w_mlp2_f16); cudaFree(ctx->w_dir0_f16); cudaFree(ctx->a_f16_tmp);
  if (ctx->stream) cudaStreamDestroy(ctx->stream);
  delete ctx;
}

bool cuda_sync_colliders(CudaContext *ctx, const CoreState &st) {
  if (!ctx) return false;
  if (cudaStreamSynchronize(ctx->stream) != cudaSuccess) return false;
  const int32_t new_nodes = static_cast<int32_t>(st.col_bvh.size());
  const int32_t new_tris = st.col_num_tris;
  const bool new_prev = (st.col_prev_verts.size() == st.col_verts.size() && !st.col_verts.empty());
  if (new_nodes > 0) {
    BvhNode *n_nodes = cu_alloc<BvhNode>(st.col_bvh.size(), st.col_bvh.data());
    int32_t *n_order = cu_alloc<int32_t>(st.col_tri_order.size(), st.col_tri_order.data());
    int32_t *n_tris = cu_alloc<int32_t>(st.col_tris.size(), st.col_tris.data());
    float *n_verts = cu_alloc<float>(st.col_verts.size(), st.col_verts.data());
    float *n_prev = st.col_prev_verts.empty() ? nullptr : cu_alloc<float>(st.col_prev_verts.size(), st.col_prev_verts.data());
    if (!n_nodes || !n_order || !n_tris || !n_verts || (!st.col_prev_verts.empty() && !n_prev)) {
      cudaFree(n_nodes); cudaFree(n_order); cudaFree(n_tris); cudaFree(n_verts); cudaFree(n_prev);
      return false;
    }
    cudaFree(ctx->d_col_nodes); cudaFree(ctx->d_col_order); cudaFree(ctx->d_col_tris);
    cudaFree(ctx->d_col_verts); cudaFree(ctx->d_col_prev_verts);
    ctx->d_col_nodes = n_nodes;
    ctx->d_col_order = n_order;
    ctx->d_col_tris = n_tris;
    ctx->d_col_verts = n_verts;
    ctx->d_col_prev_verts = n_prev;
  }
  ctx->col_bvh_nodes = new_nodes;
  ctx->col_num_tris = new_tris;
  ctx->has_prev_col = new_prev;
  return true;
}

inline bool cu_check(CudaContext *ctx, cudaError_t err) {
  if (err != cudaSuccess) {
    if (ctx && ctx->sticky_err == cudaSuccess) ctx->sticky_err = err;
    return false;
  }
  return true;
}

void cuda_sync_pins(CudaContext *ctx, const CoreState &st) {
  if (!ctx) return;
  cu_check(ctx, cudaMemcpyAsync(ctx->d_pinned, st.pinned.data(), st.pinned.size(), cudaMemcpyHostToDevice, ctx->stream));
  cu_check(ctx, cudaMemcpyAsync(ctx->d_pin_targets, st.pin_targets.data(), st.pin_targets.size() * sizeof(float),
                                cudaMemcpyHostToDevice, ctx->stream));
}

void cuda_sync_anchors(CudaContext *ctx, const CoreState &st) {
  if (!ctx) return;
  cu_check(ctx, cudaMemcpyAsync(ctx->d_anchor_weights, st.anchor_weights.data(), st.anchor_weights.size() * sizeof(float),
                                cudaMemcpyHostToDevice, ctx->stream));
  cu_check(ctx, cudaMemcpyAsync(ctx->d_anchor_targets, st.anchor_targets.data(), st.anchor_targets.size() * sizeof(float),
                                cudaMemcpyHostToDevice, ctx->stream));
}

void cuda_sync_positions(CudaContext *ctx, const CoreState &st) {
  if (!ctx) return;
  cu_check(ctx, cudaMemcpyAsync(ctx->d_pos, st.pos.data(), st.pos.size() * sizeof(float), cudaMemcpyHostToDevice, ctx->stream));
  cu_check(ctx, cudaMemcpyAsync(ctx->d_vel, st.vel.data(), st.vel.size() * sizeof(float), cudaMemcpyHostToDevice, ctx->stream));
  ctx->cfl_dirty = true;
}

void cuda_sync_rest_state(CudaContext *ctx, const CoreState &st) {
  if (!ctx) return;
  if (!st.tri_dm_inv.empty() && ctx->d_tri_dm) {
    cu_check(ctx, cudaMemcpyAsync(ctx->d_tri_dm, st.tri_dm_inv.data(), st.tri_dm_inv.size() * sizeof(float),
                                  cudaMemcpyHostToDevice, ctx->stream));
  }
  if (!st.tri_area.empty() && ctx->d_tri_area) {
    cu_check(ctx, cudaMemcpyAsync(ctx->d_tri_area, st.tri_area.data(), st.tri_area.size() * sizeof(float),
                                  cudaMemcpyHostToDevice, ctx->stream));
  }
  if (!st.hinge_rest.empty() && ctx->d_hinge_rest) {
    cu_check(ctx, cudaMemcpyAsync(ctx->d_hinge_rest, st.hinge_rest.data(), st.hinge_rest.size() * sizeof(float),
                                  cudaMemcpyHostToDevice, ctx->stream));
  }
  if (!st.hinge_weight.empty() && ctx->d_hinge_wt) {
    cu_check(ctx, cudaMemcpyAsync(ctx->d_hinge_wt, st.hinge_weight.data(), st.hinge_weight.size() * sizeof(float),
                                  cudaMemcpyHostToDevice, ctx->stream));
  }
  if (!st.edge_dead.empty() && ctx->d_edge_dead) {
    cu_check(ctx, cudaMemcpyAsync(ctx->d_edge_dead, st.edge_dead.data(), st.edge_dead.size(),
                                  cudaMemcpyHostToDevice, ctx->stream));
  }
  if (!st.edge_rest_len.empty() && ctx->d_edge_rest) {
    cu_check(ctx, cudaMemcpyAsync(ctx->d_edge_rest, st.edge_rest_len.data(), st.edge_rest_len.size() * sizeof(float),
                                  cudaMemcpyHostToDevice, ctx->stream));
  }
  if (!st.torn_faces.empty() && ctx->d_torn_faces) {
    cu_check(ctx, cudaMemcpyAsync(ctx->d_torn_faces, st.torn_faces.data(), st.torn_faces.size(),
                                  cudaMemcpyHostToDevice, ctx->stream));
  }
  ctx->cfl_dirty = true;
}

void cuda_sync_cloth_aniso(CudaContext *ctx, const CoreState &st) {
  if (!ctx) return;
  if (!st.tri_ortho.empty() && ctx->d_tri_ortho) {
    cu_check(ctx, cudaMemcpyAsync(ctx->d_tri_ortho, st.tri_ortho.data(), st.tri_ortho.size() * sizeof(float),
                                  cudaMemcpyHostToDevice, ctx->stream));
  }
  if (!st.stitch_rest.empty() && ctx->d_stitch_rest) {
    cu_check(ctx, cudaMemcpyAsync(ctx->d_stitch_rest, st.stitch_rest.data(), st.stitch_rest.size() * sizeof(float),
                                  cudaMemcpyHostToDevice, ctx->stream));
  }
  if (!st.stitch_scale.empty() && ctx->d_stitch_scale) {
    cu_check(ctx, cudaMemcpyAsync(ctx->d_stitch_scale, st.stitch_scale.data(), st.stitch_scale.size() * sizeof(float),
                                  cudaMemcpyHostToDevice, ctx->stream));
  }
}

void cuda_sync_mass(CudaContext *ctx, const CoreState &st) {
  if (!ctx) return;
  if (!st.mass.empty() && ctx->d_mass) {
    cu_check(ctx, cudaMemcpyAsync(ctx->d_mass, st.mass.data(), st.mass.size() * sizeof(float),
                                  cudaMemcpyHostToDevice, ctx->stream));
  }
}

void cuda_sync_grab(CudaContext *ctx, const CoreState &st) {
  if (!ctx) return;
  if (!st.grab_verts.empty() && ctx->d_grab_verts) {
    cu_check(ctx, cudaMemcpyAsync(ctx->d_grab_verts, st.grab_verts.data(), st.grab_verts.size() * sizeof(int32_t),
                                  cudaMemcpyHostToDevice, ctx->stream));
  }
  if (!st.grab_weights.empty() && ctx->d_grab_weights) {
    cu_check(ctx, cudaMemcpyAsync(ctx->d_grab_weights, st.grab_weights.data(), st.grab_weights.size() * sizeof(float),
                                  cudaMemcpyHostToDevice, ctx->stream));
  }
  if (!st.grab_offsets.empty() && ctx->d_grab_offsets) {
    cu_check(ctx, cudaMemcpyAsync(ctx->d_grab_offsets, st.grab_offsets.data(), st.grab_offsets.size() * sizeof(float),
                                  cudaMemcpyHostToDevice, ctx->stream));
  }
}

void cuda_advance_sleep_cfl_age(CudaContext *ctx, int32_t substeps) {
  if (!ctx || ctx->host_cfl_age == 0u) return;
  uint32_t age = ctx->host_cfl_age;
  for (int32_t s = 0; s < substeps; ++s) {
    age = (age >= 6u) ? 1u : (age + 1u);
  }
  ctx->host_cfl_age = age;
  ctx->cfl_age_sync_pending = true;
}

int32_t cuda_detect_pairs_debug(
    CudaContext *ctx, const CoreState &st, float radius,
    int32_t *out_vt, int32_t max_vt, int32_t *out_ee, int32_t max_ee, int32_t *out_counts) {
  if (!ctx || !out_counts || ctx->sticky_err != cudaSuccess) return -1;
  launch_meshlet_broadphase(ctx, st, radius, true);
  if (!cu_check(ctx, cudaGetLastError()) || !cu_check(ctx, cudaStreamSynchronize(ctx->stream))) return -1;
  uint32_t counts[4]{};
  if (!cu_check(ctx, cudaMemcpy(counts, ctx->d_cfl_state, sizeof(counts), cudaMemcpyDeviceToHost))) return -1;
  int32_t n_vt = static_cast<int32_t>(std::min<uint32_t>(counts[0], static_cast<uint32_t>(ctx->max_vt_pairs)));
  int32_t n_ee = static_cast<int32_t>(std::min<uint32_t>(counts[1], static_cast<uint32_t>(ctx->max_ee_pairs)));
  int32_t copy_vt = std::min(n_vt, std::max(0, max_vt));
  int32_t copy_ee = std::min(n_ee, std::max(0, max_ee));
  if (out_vt && copy_vt > 0) {
    if (!cu_check(ctx, cudaMemcpy(out_vt, ctx->d_vt_pairs, static_cast<size_t>(copy_vt) * 2 * sizeof(int32_t), cudaMemcpyDeviceToHost))) {
      return -1;
    }
  }
  if (out_ee && copy_ee > 0) {
    if (!cu_check(ctx, cudaMemcpy(out_ee, ctx->d_ee_pairs, static_cast<size_t>(copy_ee) * 2 * sizeof(int32_t), cudaMemcpyDeviceToHost))) {
      return -1;
    }
  }
  out_counts[0] = n_vt;
  out_counts[1] = n_ee;
  return 0;
}

int32_t cuda_neural_forward_eval(
    CudaContext *ctx, CoreState & /*st*/,
    const float *grad_cur, const float *grad_prev, const float *prev_dx,
    const float *log_scale_in, float max_log_scale,
    float *out_dx, float *out_log_scale) {
  if (!ctx || !ctx->has_weights || ctx->sticky_err != cudaSuccess) return -1;
  const size_t nv3 = static_cast<size_t>(ctx->V) * 3;
  const size_t v3_bytes = nv3 * sizeof(float);
  /* Save & restore live GPU optimizer history so diagnostic eval never clobbers session state. */
  std::vector<float> saved_hg(nv3);
  std::vector<float> saved_hd(nv3);
  float saved_ls[3]{};
  if (!cu_check(ctx, cudaMemcpyAsync(saved_hg.data(), ctx->d_hist_grad, v3_bytes, cudaMemcpyDeviceToHost, ctx->stream)) ||
      !cu_check(ctx, cudaMemcpyAsync(saved_hd.data(), ctx->d_hist_dx, v3_bytes, cudaMemcpyDeviceToHost, ctx->stream)) ||
      !cu_check(ctx, cudaMemcpyAsync(saved_ls, ctx->d_log_scale, sizeof(saved_ls), cudaMemcpyDeviceToHost, ctx->stream)) ||
      !cu_check(ctx, cudaStreamSynchronize(ctx->stream))) {
    return -1;
  }
  auto restore_hist = [&]() -> bool {
    if (ctx->sticky_err != cudaSuccess) return false;
    return cu_check(ctx, cudaMemcpyAsync(ctx->d_hist_grad, saved_hg.data(), v3_bytes, cudaMemcpyHostToDevice, ctx->stream)) &&
           cu_check(ctx, cudaMemcpyAsync(ctx->d_hist_dx, saved_hd.data(), v3_bytes, cudaMemcpyHostToDevice, ctx->stream)) &&
           cu_check(ctx, cudaMemcpyAsync(ctx->d_log_scale, saved_ls, sizeof(saved_ls), cudaMemcpyHostToDevice, ctx->stream)) &&
           cu_check(ctx, cudaStreamSynchronize(ctx->stream));
  };
  if (!cu_check(ctx, cudaMemcpyAsync(ctx->d_grad, grad_cur, v3_bytes, cudaMemcpyHostToDevice, ctx->stream)) ||
      !cu_check(ctx, cudaMemcpyAsync(ctx->d_hist_grad, grad_prev, v3_bytes, cudaMemcpyHostToDevice, ctx->stream)) ||
      !cu_check(ctx, cudaMemcpyAsync(ctx->d_hist_dx, prev_dx, v3_bytes, cudaMemcpyHostToDevice, ctx->stream)) ||
      !cu_check(ctx, cudaMemcpyAsync(ctx->d_log_scale, log_scale_in, 3 * sizeof(float), cudaMemcpyHostToDevice, ctx->stream))) {
    (void)restore_hist();
    return -1;
  }
  CudaStepParams u{};
  u.num_verts = ctx->V;
  u.soft_attach = 0;
  u.max_log_scale = max_log_scale;
  launch_neural_pass(ctx, u, ctx->d_grad, ctx->d_hist_grad, ctx->d_hist_dx, 0);
  const bool ok =
      cu_check(ctx, cudaGetLastError()) &&
      cu_check(ctx, cudaMemcpyAsync(out_dx, ctx->d_dx_tmp, v3_bytes, cudaMemcpyDeviceToHost, ctx->stream)) &&
      cu_check(ctx, cudaMemcpyAsync(out_log_scale, ctx->d_log_scale, 3 * sizeof(float), cudaMemcpyDeviceToHost, ctx->stream)) &&
      cu_check(ctx, cudaStreamSynchronize(ctx->stream));
  const bool restored = restore_hist();
  return (ok && restored) ? 0 : -1;
}

int32_t cuda_step_frame(
    CudaContext *ctx, CoreState &st, const AngeloDefParams &p,
    float *out_pos, AngeloDefStepResult *stats) {
  if (!ctx || ctx->sticky_err != cudaSuccess) return -1;
  auto t_start = std::chrono::steady_clock::now();
  const int32_t V = ctx->V;
  const int32_t substeps = std::max(1, p.substeps);
  const int32_t iters = std::max(1, p.iterations);
  const float safe_dt = std::max(p.dt, 1e-5f);
  const float sub_dt = safe_dt / static_cast<float>(substeps);
  const bool use_nn = (p.use_neural != 0) && ctx->has_weights;
  cudaStream_t s = ctx->stream;

  if (!cu_check(ctx, cudaMemsetAsync(ctx->d_trunc_cnt, 0, sizeof(uint32_t), s)) ||
      !cu_check(ctx, cudaMemcpyAsync(ctx->d_log_scale, st.log_scale, 3 * sizeof(float), cudaMemcpyHostToDevice, s))) {
    return -1;
  }

  CudaStepParams u{};
  u.num_verts = V;
  u.num_tris = st.num_tris;
  u.num_hinges = st.num_hinges;
  u.num_edges = st.num_edges;
  u.num_stitches = st.num_stitches;
  u.num_tets = st.num_tets;
  u.col_num_tris = ctx->col_num_tris;
  u.col_bvh_nodes = ctx->col_bvh_nodes;
  u.max_vt_pairs = ctx->max_vt_pairs;
  u.max_ee_pairs = ctx->max_ee_pairs;
  u.init_mode = (use_nn && st.num_tets == 0 && p.init_mode == 1) ? 3 : p.init_mode;
  u.soft_attach = p.soft_attach;
  u.self_collision = p.self_collision;
  u.enable_dat = p.enable_dat;
  u.has_floor = p.has_floor;
  u.joint_body_dat = p.joint_body_dat;
  u.has_prev_col = ctx->has_prev_col ? 1 : 0;
  const float settle_d = std::max(0.0f, std::min(1.0f, p.settle_damping));
  u.sub_dt = sub_dt;
  u.inv_dt2 = 1.0f / std::max(sub_dt * sub_dt, 1e-10f);
  u.damp = std::exp(-(std::max(0.0f, p.air_damping) * 8.0f + settle_d * 24.0f) * sub_dt);
  u.tri_ke = p.tri_ke; u.tri_ka = p.tri_ka; u.bend_k = p.bend_k;
  u.tet_mu = p.tet_mu; u.tet_lam = p.tet_lam;
  u.stitch_k = p.stitch_k; u.attach_k = p.attach_k;
  u.gx = p.gravity[0]; u.gy = p.gravity[1]; u.gz = p.gravity[2];
  u.wx = p.wind[0]; u.wy = p.wind[1]; u.wz = p.wind[2];
  u.body_thickness = p.body_thickness; u.body_stiffness = p.body_stiffness;
  u.body_friction = p.body_friction; u.self_thickness = p.self_thickness;
  u.self_stiffness = p.self_stiffness; u.dat_gamma = p.dat_gamma;
  u.floor_z = p.floor_z; u.max_log_scale = p.max_log_scale;
  u.inv_substeps = 1.0f / static_cast<float>(substeps);
  u.use_tri_ortho = st.use_tri_ortho;
  u.bend_nonlinear = st.bend_nonlinear;
  u.self_friction = std::max(0.0f, p.self_friction);
  u.attach_max_force = std::max(0.0f, p.attach_max_force);
  u.chebyshev_omega = 1.0f;
  u.strain_limit = (p.strain_limit > 1.0f) ? p.strain_limit : 0.0f;
  u.grab_count = std::min(st.grab_count, CoreState::kMaxGrabVerts);
  u.grab_tx = st.grab_target[0];
  u.grab_ty = st.grab_target[1];
  u.grab_tz = st.grab_target[2];
  u.grab_k = st.grab_stiffness;
  u.grab_max_f = st.grab_max_force;
  u.has_anchor_weights = st.has_anchor_weights;
  u.settle_damping = settle_d;
  u.vel_sleep_eps = std::max(0.0f, p.vel_sleep_eps);
  const float cheb_rho = (!use_nn && p.chebyshev_rho > 0.0f) ? std::min(0.992f, p.chebyshev_rho) : 0.0f;

  const float self_radius = std::max(p.self_thickness * 2.5f, 0.007f);
  const int v_blk = div_up(V, 128);
  const int vt_blk = std::min(512, div_up(ctx->max_vt_pairs, 128));
  const int ee_blk = std::min(512, div_up(ctx->max_ee_pairs, 128));

  for (int32_t sub = 0; sub < substeps; ++sub) {
    cu_predict_step<<<v_blk, 128, 0, s>>>(
        u, ctx->d_pos, ctx->d_prev_sub, ctx->d_inert, ctx->d_vel, ctx->d_prev_vel,
        ctx->d_pinned, ctx->d_pin_targets, ctx->d_cand);
    cu_body_bvh_query<<<v_blk, 128, 0, s>>>(
        u, ctx->d_prev_sub, ctx->d_col_nodes, ctx->d_col_order, ctx->d_col_tris,
        ctx->d_col_verts, ctx->d_col_prev_verts,
        ctx->d_body_pts, ctx->d_body_nrm, ctx->d_body_disp, ctx->d_body_valid);

    if (p.self_collision) {
      launch_meshlet_broadphase(ctx, st, self_radius, (sub == 0 && ctx->cfl_dirty));
    } else if (sub == 0) {
      if (!cu_check(ctx, cudaMemsetAsync(ctx->d_cfl_state, 0, 4 * sizeof(uint32_t), s))) return -1;
    }

    const int32_t use_pred_dat = (p.enable_dat && (p.self_collision || ctx->col_bvh_nodes > 0)) ? 1 : 0;
    if (use_pred_dat) {
      cu_dat_init_body<<<v_blk, 128, 0, s>>>(
          u, ctx->d_pos, ctx->d_cand, ctx->d_pinned, ctx->d_body_pts, ctx->d_body_nrm, ctx->d_body_valid,
          ctx->d_body_disp, ctx->d_frac, ctx->d_trunc_cnt, ctx->d_proj_flag);
      if (p.self_collision) {
        cu_dat_vt_clip<<<vt_blk, 128, 0, s>>>(
            u, ctx->d_pos, ctx->d_cand, ctx->d_tris, ctx->d_vt_pairs, ctx->d_cfl_state, ctx->d_frac);
        if (st.num_edges > 0) {
          cu_dat_ee_clip<<<ee_blk, 128, 0, s>>>(
              u, ctx->d_pos, ctx->d_cand, ctx->d_edges, ctx->d_ee_pairs, ctx->d_cfl_state, ctx->d_frac);
        }
      }
    }
    cu_dat_predict_apply<<<v_blk, 128, 0, s>>>(
        u, use_pred_dat, ctx->d_pos, ctx->d_cand, ctx->d_frac, ctx->d_prev_iter, ctx->d_trunc_cnt);

    float omega = 1.0f;
    for (int32_t it = 0; it < iters; ++it) {
      if (cheb_rho > 0.0f) {
        if (it == 0) omega = 1.0f;
        else if (it == 1) omega = 2.0f / (2.0f - cheb_rho * cheb_rho);
        else omega = 4.0f / std::max(0.5f, 4.0f - cheb_rho * cheb_rho * omega);
        omega = std::min(omega, 1.94f);
      }
      u.chebyshev_omega = omega;
      cu_vertex_grad_init<<<v_blk, 128, 0, s>>>(
          u, ctx->d_pos, ctx->d_inert, ctx->d_prev_sub, ctx->d_mass, ctx->d_pinned, ctx->d_pin_targets,
          ctx->d_anchor_weights, ctx->d_anchor_targets,
          ctx->d_body_pts, ctx->d_body_nrm, ctx->d_body_disp, ctx->d_body_valid, ctx->d_grad, ctx->d_diag_h);
      if (u.grab_count > 0 && u.grab_k > 0.0f) {
        cu_grab_grad<<<1, 256, 0, s>>>(
            u, ctx->d_pos, ctx->d_pinned, ctx->d_grab_verts, ctx->d_grab_weights, ctx->d_grab_offsets,
            ctx->d_grad, ctx->d_diag_h);
      }
      if (st.num_tets > 0) {
        cu_tet_grad<<<div_up(st.num_tets, 128), 128, 0, s>>>(
            u, ctx->d_pos, ctx->d_tets, ctx->d_tet_dm, ctx->d_tet_vol, ctx->d_grad, ctx->d_diag_h);
      } else {
        if (st.num_tris > 0) {
          cu_cloth_stretch_grad<<<div_up(st.num_tris, 128), 128, 0, s>>>(
              u, ctx->d_pos, ctx->d_tris, ctx->d_tri_dm, ctx->d_tri_area, ctx->d_stiff_sc,
              ctx->d_tri_ortho, ctx->d_torn_faces, ctx->d_grad, ctx->d_diag_h);
        }
        if (st.num_hinges > 0) {
          cu_cloth_bend_grad<<<div_up(st.num_hinges, 128), 128, 0, s>>>(
              u, ctx->d_pos, ctx->d_hinges, ctx->d_hinge_rest, ctx->d_hinge_wt, ctx->d_bend_sc,
              ctx->d_grad, ctx->d_diag_h);
        }
        if (st.num_stitches > 0) {
          cu_stitch_grad<<<div_up(st.num_stitches, 128), 128, 0, s>>>(
              u, ctx->d_pos, ctx->d_stitches, ctx->d_stitch_rest, ctx->d_stitch_scale, ctx->d_grad, ctx->d_diag_h);
        }
      }
      if (p.self_collision && p.self_stiffness > 0.0f) {
        cu_self_vt_grad<<<vt_blk, 128, 0, s>>>(
            u, ctx->d_pos, ctx->d_prev_sub, ctx->d_tris, ctx->d_vt_pairs, ctx->d_cfl_state, ctx->d_grad, ctx->d_diag_h);
        if (st.num_edges > 0) {
          cu_self_ee_grad<<<ee_blk, 128, 0, s>>>(
              u, ctx->d_pos, ctx->d_edges, ctx->d_ee_pairs, ctx->d_cfl_state, ctx->d_grad, ctx->d_diag_h);
        }
      }

      if (use_nn) {
        launch_neural_pass(ctx, u, ctx->d_grad, ctx->d_hist_grad, ctx->d_hist_dx, 1);
      } else {
        cu_analytical_step<<<v_blk, 128, 0, s>>>(
            u, ctx->d_pos, ctx->d_grad, ctx->d_diag_h, ctx->d_pinned, ctx->d_cand, ctx->d_prev_iter, ctx->d_proj_flag);
      }

      if (u.strain_limit > 1.0f && st.num_edges > 0 && st.num_tets == 0) {
        for (int32_t pass = 0; pass < 4; ++pass) {
          const uint32_t *wake_cur = ctx->d_sl_wake + ((pass & 1) ? 0 : V);
          uint32_t *wake_next = ctx->d_sl_wake + ((pass & 1) ? V : 0);
          if (!cu_check(ctx, cudaMemsetAsync(ctx->d_sl_dx, 0, static_cast<size_t>(V) * 3 * sizeof(float), s)) ||
              !cu_check(ctx, cudaMemsetAsync(ctx->d_sl_cnt, 0, static_cast<size_t>(V) * sizeof(uint32_t), s)) ||
              !cu_check(ctx, cudaMemsetAsync(wake_next, 0, static_cast<size_t>(V) * sizeof(uint32_t), s))) {
            return -1;
          }
          cu_strain_accum<<<div_up(st.num_edges, 128), 128, 0, s>>>(
              u, ctx->d_cand, ctx->d_mass, ctx->d_pinned, ctx->d_edges, ctx->d_edge_rest, ctx->d_edge_dead,
              pass, wake_cur, ctx->d_sl_dx, ctx->d_sl_cnt);
          cu_strain_apply<<<v_blk, 128, 0, s>>>(
              u, ctx->d_cand, ctx->d_sl_dx, ctx->d_sl_cnt, wake_next, ctx->d_pinned, ctx->d_proj_flag);
        }
      }

      cu_dat_init_body<<<v_blk, 128, 0, s>>>(
          u, ctx->d_pos, ctx->d_cand, ctx->d_pinned, ctx->d_body_pts, ctx->d_body_nrm, ctx->d_body_valid,
          ctx->d_body_disp, ctx->d_frac, ctx->d_trunc_cnt, ctx->d_proj_flag);
      if (p.enable_dat && p.self_collision) {
        cu_dat_vt_clip<<<vt_blk, 128, 0, s>>>(
            u, ctx->d_pos, ctx->d_cand, ctx->d_tris, ctx->d_vt_pairs, ctx->d_cfl_state, ctx->d_frac);
        if (st.num_edges > 0) {
          cu_dat_ee_clip<<<ee_blk, 128, 0, s>>>(
              u, ctx->d_pos, ctx->d_cand, ctx->d_edges, ctx->d_ee_pairs, ctx->d_cfl_state, ctx->d_frac);
        }
      }
      cu_dat_apply_history<<<v_blk, 128, 0, s>>>(
          u, ctx->d_pos, ctx->d_cand, ctx->d_grad, ctx->d_frac, ctx->d_hist_grad, ctx->d_hist_dx,
          ctx->d_trunc_cnt, ctx->d_prev_iter, ctx->d_pinned, ctx->d_proj_flag);
    }

    cu_update_vel<<<v_blk, 128, 0, s>>>(
        u, ctx->d_pos, ctx->d_prev_sub, ctx->d_pinned, ctx->d_proj_flag, ctx->d_vel, ctx->d_prev_vel);
  }

  if (ctx->has_prev_col && ctx->d_col_verts && ctx->d_col_prev_verts && !st.col_verts.empty()) {
    if (!cu_check(ctx, cudaMemcpyAsync(ctx->d_col_prev_verts, ctx->d_col_verts, st.col_verts.size() * sizeof(float),
                                       cudaMemcpyDeviceToDevice, s))) {
      return -1;
    }
  }
  ctx->cfl_dirty = false;
  uint32_t cfl_read[4]{};
  uint32_t trunc_read = 0u;
  const size_t nv3 = static_cast<size_t>(V) * 3;
  const size_t v3_bytes = nv3 * sizeof(float);
  /* Stage host readback into temporaries so a failed GPU sync never corrupts CoreState for CPU fallback. */
  std::vector<float> tmp_pos(nv3);
  std::vector<float> tmp_vel(nv3);
  std::vector<float> tmp_prev_vel(nv3);
  std::vector<float> tmp_hist_grad(use_nn ? nv3 : 0);
  std::vector<float> tmp_hist_dx(use_nn ? nv3 : 0);
  float tmp_log_scale[3]{};
  if (!cu_check(ctx, cudaGetLastError()) ||
      !cu_check(ctx, cudaMemcpyAsync(tmp_pos.data(), ctx->d_pos, v3_bytes, cudaMemcpyDeviceToHost, s)) ||
      !cu_check(ctx, cudaMemcpyAsync(tmp_vel.data(), ctx->d_vel, v3_bytes, cudaMemcpyDeviceToHost, s)) ||
      !cu_check(ctx, cudaMemcpyAsync(tmp_prev_vel.data(), ctx->d_prev_vel, v3_bytes, cudaMemcpyDeviceToHost, s)) ||
      (use_nn && !cu_check(ctx, cudaMemcpyAsync(tmp_hist_grad.data(), ctx->d_hist_grad, v3_bytes, cudaMemcpyDeviceToHost, s))) ||
      (use_nn && !cu_check(ctx, cudaMemcpyAsync(tmp_hist_dx.data(), ctx->d_hist_dx, v3_bytes, cudaMemcpyDeviceToHost, s))) ||
      !cu_check(ctx, cudaMemcpyAsync(tmp_log_scale, ctx->d_log_scale, 3 * sizeof(float), cudaMemcpyDeviceToHost, s)) ||
      !cu_check(ctx, cudaMemcpyAsync(cfl_read, ctx->d_cfl_state, sizeof(cfl_read), cudaMemcpyDeviceToHost, s)) ||
      !cu_check(ctx, cudaMemcpyAsync(&trunc_read, ctx->d_trunc_cnt, sizeof(uint32_t), cudaMemcpyDeviceToHost, s)) ||
      !cu_check(ctx, cudaStreamSynchronize(s))) {
    return -1;
  }
  st.pos.swap(tmp_pos);
  st.vel.swap(tmp_vel);
  st.prev_vel.swap(tmp_prev_vel);
  if (use_nn) {
    st.hist_grad.swap(tmp_hist_grad);
    st.hist_dx.swap(tmp_hist_dx);
  }
  std::memcpy(st.log_scale, tmp_log_scale, sizeof(tmp_log_scale));
  ctx->host_cfl_age = cfl_read[3];
  if (ctx->has_prev_col && !st.col_verts.empty()) {
    st.col_prev_verts = st.col_verts;
  }

  if (out_pos) std::memcpy(out_pos, st.pos.data(), v3_bytes);
  float max_stretch = 1.0f;
  for (int32_t ei = 0; ei < st.num_edges; ++ei) {
    if (!st.edge_dead.empty() && st.edge_dead[ei]) continue;
    int32_t a = st.edges[ei * 2 + 0], b = st.edges[ei * 2 + 1];
    float dx = st.pos[b * 3 + 0] - st.pos[a * 3 + 0];
    float dy = st.pos[b * 3 + 1] - st.pos[a * 3 + 1];
    float dz = st.pos[b * 3 + 2] - st.pos[a * 3 + 2];
    float r = std::sqrt(dx * dx + dy * dy + dz * dz) / std::max(st.edge_rest_len[ei], 1e-6f);
    if (r > max_stretch) max_stretch = r;
  }

  if (stats) {
    stats->backend_used = ANGELO_DEF_BACKEND_CUDA;
    stats->step_ms = static_cast<float>(
        std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - t_start).count());
    stats->physics_ms = stats->step_ms;
    stats->nn_ms = 0.0f;
    stats->dat_truncations = static_cast<int32_t>(trunc_read);
    stats->active_vt_pairs = static_cast<int32_t>(cfl_read[0]);
    stats->active_ee_pairs = static_cast<int32_t>(cfl_read[1]);
    stats->max_stretch = max_stretch;
    stats->log_scale[0] = st.log_scale[0];
    stats->log_scale[1] = st.log_scale[1];
    stats->log_scale[2] = st.log_scale[2];
  }
  return 0;
}

/* ============================================================================
 * Multi-Layer Coupled XPBD CUDA GPU Context (exact parity with Metal/HIP/oneAPI/CPU)
 * ============================================================================ */
__global__ void cu_ml_distance_jacobi(
    const float *pos, const float *inv_mass, const int32_t *pairs,
    const float *rest_len, const float *alpha, int32_t count,
    float *lam, float *dx_acc, uint32_t *deg_acc, float lo_ratio, float hi_ratio) {
  int i = blockIdx.x * blockDim.x + threadIdx.x;
  if (i >= count) return;
  int a = pairs[i * 2 + 0], b = pairs[i * 2 + 1];
  float wa = inv_mass[a], wb = inv_mass[b];
  float wsum = wa + wb;
  if (wsum <= 1e-12f) return;
  float dx = pos[b * 3 + 0] - pos[a * 3 + 0];
  float dy = pos[b * 3 + 1] - pos[a * 3 + 1];
  float dz = pos[b * 3 + 2] - pos[a * 3 + 2];
  float len = sqrtf(dx * dx + dy * dy + dz * dz);
  if (len <= 1e-8f) return;
  float r = rest_len[i];
  float target = r;
  if (lo_ratio > 0.0f && hi_ratio > 0.0f && r > 1e-8f) {
    float ratio = len / r;
    if (ratio >= lo_ratio && ratio <= hi_ratio) return;
    target = (ratio < lo_ratio) ? (r * lo_ratio) : (r * hi_ratio);
  }
  float a_i = alpha[i];
  float dlam = -((len - target) + a_i * lam[i]) / (wsum + a_i);
  lam[i] += dlam;
  float s = dlam / len;
  if (wa > 0.0f) {
    atomicAdd(&dx_acc[a * 3 + 0], -wa * s * dx);
    atomicAdd(&dx_acc[a * 3 + 1], -wa * s * dy);
    atomicAdd(&dx_acc[a * 3 + 2], -wa * s * dz);
    atomicAdd(&deg_acc[a], 1u);
  }
  if (wb > 0.0f) {
    atomicAdd(&dx_acc[b * 3 + 0], wb * s * dx);
    atomicAdd(&dx_acc[b * 3 + 1], wb * s * dy);
    atomicAdd(&dx_acc[b * 3 + 2], wb * s * dz);
    atomicAdd(&deg_acc[b], 1u);
  }
}

__global__ void cu_ml_apply_jacobi(
    float *pos, const float *dx_acc, const uint32_t *deg_acc, int32_t V, float boost) {
  int v = blockIdx.x * blockDim.x + threadIdx.x;
  if (v >= V) return;
  uint32_t d = deg_acc[v];
  if (d == 0u) return;
  float sc = boost / static_cast<float>(d);
  pos[v * 3 + 0] += dx_acc[v * 3 + 0] * sc;
  pos[v * 3 + 1] += dx_acc[v * 3 + 1] * sc;
  pos[v * 3 + 2] += dx_acc[v * 3 + 2] * sc;
}

struct CudaMlContext {
  cudaStream_t stream = nullptr;
  int32_t V = 0, E = 0, B = 0, S = 0;
  float *d_pos = nullptr, *d_im = nullptr, *d_dx = nullptr;
  uint32_t *d_deg = nullptr;
  int32_t *d_e = nullptr, *d_b = nullptr, *d_s = nullptr;
  float *d_er = nullptr, *d_ea = nullptr, *d_le = nullptr;
  float *d_br = nullptr, *d_ba = nullptr, *d_lb = nullptr;
  float *d_sr = nullptr, *d_sa = nullptr, *d_ls = nullptr;
};

void cuda_ml_destroy(CudaMlContext *ctx) {
  if (!ctx) return;
  if (ctx->stream) cudaStreamSynchronize(ctx->stream);
  cudaFree(ctx->d_pos); cudaFree(ctx->d_im); cudaFree(ctx->d_dx); cudaFree(ctx->d_deg);
  cudaFree(ctx->d_e); cudaFree(ctx->d_er); cudaFree(ctx->d_ea); cudaFree(ctx->d_le);
  cudaFree(ctx->d_b); cudaFree(ctx->d_br); cudaFree(ctx->d_ba); cudaFree(ctx->d_lb);
  cudaFree(ctx->d_s); cudaFree(ctx->d_sr); cudaFree(ctx->d_sa); cudaFree(ctx->d_ls);
  if (ctx->stream) cudaStreamDestroy(ctx->stream);
  delete ctx;
}

template<typename T>
static void cu_ml_alloc_up(T *&dst, size_t n, const T *src, bool &ok) {
  if (n == 0 || !ok) return;
  if (cudaMalloc(&dst, n * sizeof(T)) != cudaSuccess) { ok = false; return; }
  if (src && cudaMemcpy(dst, src, n * sizeof(T), cudaMemcpyHostToDevice) != cudaSuccess) { ok = false; }
}

CudaMlContext *cuda_ml_create(
    int32_t num_verts, const float *inv_mass,
    int32_t num_edges, const int32_t *edges, const float *edge_rest, const float *edge_alpha,
    int32_t num_bends, const int32_t *bends, const float *bend_rest, const float *bend_alpha,
    int32_t num_seams, const int32_t *seams, const float *seam_rest, const float *seam_alpha) {
  if (num_verts <= 0 || !inv_mass) return nullptr;
  int dev_cnt = 0;
  if (cudaGetDeviceCount(&dev_cnt) != cudaSuccess || dev_cnt <= 0) return nullptr;
  auto *ctx = new (std::nothrow) CudaMlContext();
  if (!ctx) return nullptr;
  if (cudaStreamCreate(&ctx->stream) != cudaSuccess) {
    delete ctx;
    return nullptr;
  }
  ctx->V = num_verts;
  ctx->E = std::max<int32_t>(0, num_edges);
  ctx->B = std::max<int32_t>(0, num_bends);
  ctx->S = std::max<int32_t>(0, num_seams);
  bool ok = true;
  cu_ml_alloc_up(ctx->d_pos, static_cast<size_t>(ctx->V) * 3, static_cast<const float *>(nullptr), ok);
  cu_ml_alloc_up(ctx->d_im, static_cast<size_t>(ctx->V), inv_mass, ok);
  cu_ml_alloc_up(ctx->d_dx, static_cast<size_t>(ctx->V) * 3, static_cast<const float *>(nullptr), ok);
  cu_ml_alloc_up(ctx->d_deg, static_cast<size_t>(ctx->V), static_cast<const uint32_t *>(nullptr), ok);
  if (ctx->E > 0 && edges && edge_rest && edge_alpha) {
    cu_ml_alloc_up(ctx->d_e, static_cast<size_t>(ctx->E) * 2, edges, ok);
    cu_ml_alloc_up(ctx->d_er, static_cast<size_t>(ctx->E), edge_rest, ok);
    cu_ml_alloc_up(ctx->d_ea, static_cast<size_t>(ctx->E), edge_alpha, ok);
    cu_ml_alloc_up(ctx->d_le, static_cast<size_t>(ctx->E), static_cast<const float *>(nullptr), ok);
  }
  if (ctx->B > 0 && bends && bend_rest && bend_alpha) {
    cu_ml_alloc_up(ctx->d_b, static_cast<size_t>(ctx->B) * 2, bends, ok);
    cu_ml_alloc_up(ctx->d_br, static_cast<size_t>(ctx->B), bend_rest, ok);
    cu_ml_alloc_up(ctx->d_ba, static_cast<size_t>(ctx->B), bend_alpha, ok);
    cu_ml_alloc_up(ctx->d_lb, static_cast<size_t>(ctx->B), static_cast<const float *>(nullptr), ok);
  }
  if (ctx->S > 0 && seams && seam_rest && seam_alpha) {
    cu_ml_alloc_up(ctx->d_s, static_cast<size_t>(ctx->S) * 2, seams, ok);
    cu_ml_alloc_up(ctx->d_sr, static_cast<size_t>(ctx->S), seam_rest, ok);
    cu_ml_alloc_up(ctx->d_sa, static_cast<size_t>(ctx->S), seam_alpha, ok);
    cu_ml_alloc_up(ctx->d_ls, static_cast<size_t>(ctx->S), static_cast<const float *>(nullptr), ok);
  }
  if (!ok) {
    cuda_ml_destroy(ctx);
    return nullptr;
  }
  return ctx;
}

bool cuda_ml_xpbd_project(
    CudaMlContext *ctx, float *pos,
    int32_t iters, float stretch_boost, float bend_boost, float seam_boost) {
  if (!ctx || !pos || ctx->V <= 0 || iters <= 0) return false;
  cudaStream_t s = ctx->stream;
  const size_t p_bytes = static_cast<size_t>(ctx->V) * 3 * sizeof(float);
  if (cudaMemcpyAsync(ctx->d_pos, pos, p_bytes, cudaMemcpyHostToDevice, s) != cudaSuccess) return false;
  if (ctx->E > 0 && cudaMemsetAsync(ctx->d_le, 0, static_cast<size_t>(ctx->E) * sizeof(float), s) != cudaSuccess) return false;
  if (ctx->B > 0 && cudaMemsetAsync(ctx->d_lb, 0, static_cast<size_t>(ctx->B) * sizeof(float), s) != cudaSuccess) return false;
  if (ctx->S > 0 && cudaMemsetAsync(ctx->d_ls, 0, static_cast<size_t>(ctx->S) * sizeof(float), s) != cudaSuccess) return false;
  const int v_blk = div_up(ctx->V, 256);
  auto run_group = [&](const int32_t *pairs, const float *rest, const float *alpha, float *lam,
                       int32_t cnt, float boost, float c_lo, float c_hi) -> bool {
    if (cnt <= 0 || !pairs) return true;
    const float eff_b = std::min(1.15f, std::max(0.5f, boost));
    if (cudaMemsetAsync(ctx->d_dx, 0, p_bytes, s) != cudaSuccess ||
        cudaMemsetAsync(ctx->d_deg, 0, static_cast<size_t>(ctx->V) * sizeof(uint32_t), s) != cudaSuccess) {
      return false;
    }
    cu_ml_distance_jacobi<<<div_up(cnt, 256), 256, 0, s>>>(
        ctx->d_pos, ctx->d_im, pairs, rest, alpha, cnt, lam, ctx->d_dx, ctx->d_deg, c_lo, c_hi);
    cu_ml_apply_jacobi<<<v_blk, 256, 0, s>>>(ctx->d_pos, ctx->d_dx, ctx->d_deg, ctx->V, eff_b);
    return (cudaGetLastError() == cudaSuccess);
  };
  for (int32_t it = 0; it < iters; ++it) {
    if (!run_group(ctx->d_s, ctx->d_sr, ctx->d_sa, ctx->d_ls, ctx->S, seam_boost, 0.0f, 0.0f) ||
        !run_group(ctx->d_e, ctx->d_er, ctx->d_ea, ctx->d_le, ctx->E, stretch_boost, 0.0f, 0.0f) ||
        !run_group(ctx->d_b, ctx->d_br, ctx->d_ba, ctx->d_lb, ctx->B, bend_boost, 0.82f, 1.18f)) {
      return false;
    }
  }
  std::vector<float> tmp_pos(static_cast<size_t>(ctx->V) * 3);
  if (cudaMemcpyAsync(tmp_pos.data(), ctx->d_pos, p_bytes, cudaMemcpyDeviceToHost, s) != cudaSuccess ||
      cudaStreamSynchronize(s) != cudaSuccess) {
    return false;
  }
  std::memcpy(pos, tmp_pos.data(), p_bytes);
  return true;
}

} /* namespace angelo_def */
