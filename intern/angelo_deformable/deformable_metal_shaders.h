/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

namespace angelo_def {

static const char *kDeformableMetalSource = R"MSL(
#include <metal_stdlib>
using namespace metal;

struct StepUniforms {
  int num_verts;
  int num_tris;
  int num_hinges;
  int num_edges;
  int num_stitches;
  int num_tets;
  int col_num_tris;
  int col_bvh_nodes;
  int n_vt_pairs;
  int n_ee_pairs;
  int init_mode;
  int soft_attach;
  int self_collision;
  int enable_dat;
  int has_floor;
  int joint_body_dat;
  int has_prev_col;

  float sub_dt;
  float inv_dt2;
  float inv_substeps;
  float damp;
  float tri_ke;
  float tri_ka;
  float bend_k;
  float tet_mu;
  float tet_lam;
  float stitch_k;
  float attach_k;

  float gx, gy, gz;
  float wx, wy, wz;

  float body_thickness;
  float body_stiffness;
  float body_friction;
  float self_thickness;
  float self_stiffness;
  float dat_gamma;
  float floor_z;
  float max_log_scale;
  int use_tri_ortho;
  float bend_nonlinear;
  float self_friction;
  float attach_max_force;
  float chebyshev_omega;
  float strain_limit;
  int grab_count;
  float grab_tx, grab_ty, grab_tz;
  float grab_k, grab_max_f;
  int has_anchor_weights;
  float settle_damping;
  float vel_sleep_eps;
};

struct MeshletUniforms {
  int num_verts;
  int num_tris;
  int num_edges;
  int num_meshlets;
  int num_superboxes;
  int num_edge_meshlets;
  int num_edge_superboxes;
  int max_vt_pairs;
  int max_ee_pairs;
  int force_rebuild;
  float radius;
  float broad_r;
  float cfl_thresh2;
  int pad0;
  int pad1;
  int pad2;
};

struct MeshletBox16 {
  half minx, miny, minz, pad0;
  half maxx, maxy, maxz, pad1;
};

struct IndirectDispatchArgs {
  uint threadgroups_x;
  uint threadgroups_y;
  uint threadgroups_z;
};

struct BvhNodeGpu {
  float bmin0, bmin1, bmin2;
  int left;
  float bmax0, bmax1, bmax2;
  int right;
};

inline void atomic_add_f(device atomic_uint *addr, float val) {
  if (val == 0.0f) return;
#if __METAL_VERSION__ >= 300
  atomic_fetch_add_explicit((device atomic_float *)addr, val, memory_order_relaxed);
#else
  uint expected = atomic_load_explicit(addr, memory_order_relaxed);
  while (true) {
    float next_f = as_type<float>(expected) + val;
    uint desired = as_type<uint>(next_f);
    if (atomic_compare_exchange_weak_explicit(addr, &expected, desired,
                                              memory_order_relaxed, memory_order_relaxed)) {
      break;
    }
  }
#endif
}

inline void atomic_add_v3(device atomic_uint *grad, int vid, float3 v) {
  int base = vid * 3;
  atomic_add_f(&grad[base + 0], v.x);
  atomic_add_f(&grad[base + 1], v.y);
  atomic_add_f(&grad[base + 2], v.z);
}

/* Valid for non-negative floats [0, +inf): IEEE-754 bit order matches numeric order. */
inline void atomic_min_nonneg_f(device atomic_uint *addr, float val) {
  uint bits = as_type<uint>(max(val, 0.0f));
  atomic_fetch_min_explicit(addr, bits, memory_order_relaxed);
}

inline float3 load3(const device float *buf, int idx) {
  int b = idx * 3;
  return float3(buf[b], buf[b + 1], buf[b + 2]);
}

inline void store3(device float *buf, int idx, float3 v) {
  int b = idx * 3;
  buf[b] = v.x; buf[b + 1] = v.y; buf[b + 2] = v.z;
}

inline float3 to_yup(float3 v) { return float3(v.x, v.z, -v.y); }
inline float3 from_yup(float3 v) { return float3(v.x, -v.z, v.y); }

inline float soft_clip(float x) { return 10.0f * tanh(clamp(x * 0.1f, -15.0f, 15.0f)); }
inline float silu_f(float x) { return x / (1.0f + exp(-clamp(x, -40.0f, 40.0f))); }
inline float erf_approx(float x) {
  float ax = abs(x);
  float t = 1.0f / (1.0f + 0.3275911f * ax);
  float poly = (((((1.061405429f * t - 1.453152027f) * t) + 1.421413741f) * t - 0.284496736f) * t + 0.254829592f) * t;
  float res = 1.0f - poly * exp(-ax * ax);
  return x >= 0.0f ? res : -res;
}
inline float gelu_f(float x) { return 0.5f * x * (1.0f + erf_approx(x * 0.7071067811865475f)); }

inline float3 closest_point_tri(float3 a, float3 b, float3 c, float3 p, thread float3 &bary) {
  float3 ab = b - a, ac = c - a, bc = c - b;
  float l_ab = dot(ab, ab), l_ac = dot(ac, ac), l_bc = dot(bc, bc);
  float max_e2 = max(l_ab, max(l_ac, l_bc));
  if (max_e2 <= 1e-24f) { bary = float3(1.0f, 0.0f, 0.0f); return a; }
  float3 cr = cross(ab, ac);
  if (dot(cr, cr) <= 1e-12f * max_e2 * max_e2) {
    if (l_ab >= l_ac && l_ab >= l_bc) {
      float t = clamp(dot(p - a, ab) / l_ab, 0.0f, 1.0f);
      bary = float3(1.0f - t, t, 0.0f);
      return a + ab * t;
    }
    if (l_ac >= l_bc) {
      float t = clamp(dot(p - a, ac) / l_ac, 0.0f, 1.0f);
      bary = float3(1.0f - t, 0.0f, t);
      return a + ac * t;
    }
    float t = clamp(dot(p - b, bc) / l_bc, 0.0f, 1.0f);
    bary = float3(0.0f, 1.0f - t, t);
    return b + bc * t;
  }
  float3 ap = p - a;
  float d1 = dot(ab, ap), d2 = dot(ac, ap);
  if (d1 <= 0.0f && d2 <= 0.0f) { bary = float3(1.0f, 0.0f, 0.0f); return a; }

  float3 bp = p - b;
  float d3 = dot(ab, bp), d4 = dot(ac, bp);
  if (d3 >= 0.0f && d4 <= d3) { bary = float3(0.0f, 1.0f, 0.0f); return b; }

  float vc = d1 * d4 - d3 * d2;
  if (vc <= 0.0f && d1 >= 0.0f && d3 <= 0.0f) {
    float v = d1 / max(d1 - d3, 1e-30f);
    bary = float3(1.0f - v, v, 0.0f);
    return a + ab * v;
  }

  float3 cp = p - c;
  float d5 = dot(ab, cp), d6 = dot(ac, cp);
  if (d6 >= 0.0f && d5 <= d6) { bary = float3(0.0f, 0.0f, 1.0f); return c; }

  float vb = d5 * d2 - d1 * d6;
  if (vb <= 0.0f && d2 >= 0.0f && d6 <= 0.0f) {
    float w = d2 / max(d2 - d6, 1e-30f);
    bary = float3(1.0f - w, 0.0f, w);
    return a + ac * w;
  }

  float va = d3 * d6 - d5 * d4;
  if (va <= 0.0f && (d4 - d3) >= 0.0f && (d5 - d6) >= 0.0f) {
    float w = (d4 - d3) / max((d4 - d3) + (d5 - d6), 1e-30f);
    bary = float3(0.0f, 1.0f - w, w);
    return b + bc * w;
  }

  float denom = 1.0f / max(va + vb + vc, 1e-30f);
  float v = vb * denom, w = vc * denom;
  bary = float3(1.0f - v - w, v, w);
  return a + ab * v + ac * w;
}

inline void closest_edge_edge(float3 a, float3 b, float3 c, float3 d, thread float &s, thread float &t) {
  float3 d1 = b - a, d2 = d - c, r = a - c;
  float e1 = dot(d1, d1), e2 = dot(d2, d2), f = dot(d2, r);
  if (e1 <= 1e-18f && e2 <= 1e-18f) { s = 0.0f; t = 0.0f; return; }
  if (e1 <= 1e-18f) { s = 0.0f; t = clamp(f / e2, 0.0f, 1.0f); return; }
  float cv = dot(d1, r);
  if (e2 <= 1e-18f) { t = 0.0f; s = clamp(-cv / e1, 0.0f, 1.0f); return; }
  float bv = dot(d1, d2);
  float denom = e1 * e2 - bv * bv;
  s = (denom > 1e-7f * e1 * e2) ? clamp((bv * f - cv * e2) / denom, 0.0f, 1.0f) : 0.0f;
  t = (bv * s + f) / e2;
  if (t < 0.0f) { t = 0.0f; s = clamp(-cv / e1, 0.0f, 1.0f); }
  else if (t > 1.0f) { t = 1.0f; s = clamp((bv - cv) / e1, 0.0f, 1.0f); }
}

inline float box_dist_sq_gpu(BvhNodeGpu nd, float3 p) {
  float dx = max(0.0f, max(nd.bmin0 - p.x, p.x - nd.bmax0));
  float dy = max(0.0f, max(nd.bmin1 - p.y, p.y - nd.bmax1));
  float dz = max(0.0f, max(nd.bmin2 - p.z, p.z - nd.bmax2));
  return dx * dx + dy * dy + dz * dz;
}

inline float contact_load(float dist, float radius, float stiffness) {
  float pen = max(radius - dist, 0.0f);
  return (pen > 0.0f) ? (stiffness * (pen / max(radius, 1e-6f)) * pen) : 0.0f;
}

inline float3 friction_grad_gpu(float3 rel, float3 normal, float load, float eps) {
  float3 tang = rel - normal * dot(rel, normal);
  float d = length(tang);
  if (d <= 1e-10f || load <= 0.0f) return float3(0.0f);
  float ratio = min(d / max(eps, 1e-6f), 1.0f);
  float deriv = (d < eps) ? (load * ratio * (2.0f - ratio)) : load;
  float3 g = tang * (deriv / d);
  return g - normal * dot(g, normal);
}

inline float plane_truncation_t(float3 pos, float3 delta, float3 normal, float3 plane_pt, float gamma, float eps) {
  float dn = dot(delta, normal);
  if (dn >= -1e-12f) return 1.0f;
  float gap = dot(pos - plane_pt, normal);
  if (gap <= eps) return 0.0f;
  return clamp(gamma * (gap - eps) / (-dn), 0.0f, 1.0f);
}

/* 1. Substep predict kernel */
kernel void k_predict_step(
    constant StepUniforms &u [[buffer(0)]],
    device float *x [[buffer(1)]],
    device float *x_prev_sub [[buffer(2)]],
    device float *x_inert [[buffer(3)]],
    const device float *vel [[buffer(4)]],
    const device float *prev_vel [[buffer(5)]],
    const device uchar *pinned [[buffer(6)]],
    const device float *pin_targets [[buffer(7)]],
    device float *x_cand [[buffer(8)]],
    uint tid [[thread_position_in_grid]]) {
  int i = int(tid);
  if (i >= u.num_verts) return;
  float3 xi = load3(x, i);
  store3(x_prev_sub, i, xi);
  float3 vi = load3(vel, i) * u.damp;
  float3 pv = load3(prev_vel, i);
  float3 inert = xi + vi * u.sub_dt;
  float3 target = inert;
  if (u.init_mode == 2) {
    target = inert + float3(u.gx, u.gy, u.gz) * (u.sub_dt * u.sub_dt);
  } else if (u.init_mode == 1 || u.init_mode == 3) {
    float gstep = abs(u.gz) * u.sub_dt * u.sub_dt;
    float dz = clamp((pv.z - vi.z) * u.sub_dt, 0.0f, gstep);
    target.z = u.init_mode == 3 ? inert.z + 0.5f * (u.gz * u.sub_dt * u.sub_dt - dz) : inert.z - dz;
  }
  if (u.soft_attach == 0 && pinned[i] != 0) {
    float3 pt = load3(pin_targets, i);
    inert = pt;
    target = pt;
  } else if (u.has_floor != 0 && target.z < u.floor_z) {
    target.z = u.floor_z;
  }
  store3(x_inert, i, inert);
  store3(x_cand, i, target);
}

/* 2. GPU BVH moving-body closest triangle query */
kernel void k_body_bvh_query(
    constant StepUniforms &u [[buffer(0)]],
    const device float *pos [[buffer(1)]],
    const device BvhNodeGpu *nodes [[buffer(2)]],
    const device int *tri_order [[buffer(3)]],
    const device int *col_tris [[buffer(4)]],
    const device float *col_verts [[buffer(5)]],
    const device float *col_prev_verts [[buffer(6)]],
    device float *body_pts [[buffer(7)]],
    device float *body_nrm [[buffer(8)]],
    device float *body_disp [[buffer(9)]],
    device uchar *body_valid [[buffer(10)]],
    uint tid [[thread_position_in_grid]]) {
  int vi = int(tid);
  if (vi >= u.num_verts) return;
  body_valid[vi] = 0;
  if (u.col_bvh_nodes <= 0 || u.col_num_tris <= 0) return;

  float3 p = load3(pos, vi);
  float max_r = max(u.body_thickness * 3.0f, 0.02f);
  float best_d2 = max_r * max_r;
  int best_tri = -1;
  float3 best_pt = float3(0.0f);
  float3 best_bary = float3(1.0f, 0.0f, 0.0f);

  int stack[128];
  int sp = 0;
  stack[sp++] = 0;
  while (sp > 0) {
    BvhNodeGpu nd = nodes[stack[--sp]];
    if (box_dist_sq_gpu(nd, p) >= best_d2) continue;
    if (nd.right < 0) {
      int start = nd.left;
      int cnt = -nd.right;
      for (int k = 0; k < cnt; ++k) {
        int ti = tri_order[start + k];
        float3 a = load3(col_verts, col_tris[ti * 3 + 0]);
        float3 b = load3(col_verts, col_tris[ti * 3 + 1]);
        float3 c = load3(col_verts, col_tris[ti * 3 + 2]);
        float3 bary;
        float3 cp = closest_point_tri(a, b, c, p, bary);
        float3 diff = p - cp;
        float d2 = dot(diff, diff);
        if (d2 < best_d2) {
          best_d2 = d2;
          best_tri = ti;
          best_pt = cp;
          best_bary = bary;
        }
      }
    } else {
      float dl = box_dist_sq_gpu(nodes[nd.left], p);
      float dr = box_dist_sq_gpu(nodes[nd.right], p);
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
    float3 a = load3(col_verts, i0);
    float3 b = load3(col_verts, i1);
    float3 c = load3(col_verts, i2);
    float3 fn = cross(b - a, c - a);
    float fl = length(fn);
    float3 nrm = (fl > 1e-8f) ? (fn / fl) : float3(0.0f, 0.0f, 1.0f);
    float3 sep = p - best_pt;
    float sl = length(sep);
    if (sl > 1e-7f && dot(sep, nrm) > 0.0f) nrm = sep / sl;
    float3 disp = float3(0.0f);
    if (u.has_prev_col != 0) {
      float3 pa = load3(col_prev_verts, i0);
      float3 pb = load3(col_prev_verts, i1);
      float3 pc = load3(col_prev_verts, i2);
      disp = (best_pt - (pa * best_bary.x + pb * best_bary.y + pc * best_bary.z)) * u.inv_substeps;
    }
    store3(body_pts, vi, best_pt);
    store3(body_nrm, vi, nrm);
    store3(body_disp, vi, disp);
    body_valid[vi] = 1;
  }
}

/* 3. Per-vertex inertia + gravity + soft pin + body contact gradient init */
kernel void k_vertex_grad_init(
    constant StepUniforms &u [[buffer(0)]],
    const device float *x [[buffer(1)]],
    const device float *x_inert [[buffer(2)]],
    const device float *x_prev_sub [[buffer(3)]],
    const device float *mass [[buffer(4)]],
    const device uchar *pinned [[buffer(5)]],
    const device float *pin_targets [[buffer(6)]],
    const device float *body_pts [[buffer(7)]],
    const device float *body_nrm [[buffer(8)]],
    const device float *body_disp [[buffer(9)]],
    const device uchar *body_valid [[buffer(10)]],
    device float *grad [[buffer(11)]],
    device float *diag_h [[buffer(12)]],
    const device float *anchor_weights [[buffer(13)]],
    const device float *anchor_targets [[buffer(14)]],
    uint tid [[thread_position_in_grid]]) {
  int i = int(tid);
  if (i >= u.num_verts) return;
  float3 xi = load3(x, i);
  float3 xt = load3(x_inert, i);
  float m = mass[i];
  float3 g = (xi - xt) * (m * u.inv_dt2) - float3(u.gx, u.gy, u.gz) * m;
  float dh = m * u.inv_dt2;

  if (u.soft_attach != 0 && pinned[i] != 0) {
    float3 diff = xi - load3(pin_targets, i);
    float k_eff = u.attach_k;
    if (u.attach_max_force > 0.0f) {
      float dist = length(diff);
      if (dist * k_eff > u.attach_max_force && dist > 1e-8f) {
        k_eff = u.attach_max_force / dist;
      }
    }
    g += diff * k_eff;
    dh += k_eff;
  } else if (u.has_anchor_weights != 0 && pinned[i] == 0) {
    float aw = anchor_weights[i];
    if (aw > 0.0f && u.attach_k > 0.0f) {
      float3 diff = xi - load3(anchor_targets, i);
      float k_anc = u.attach_k * aw;
      if (u.attach_max_force > 0.0f) {
        float dist = length(diff);
        if (dist * k_anc > u.attach_max_force && dist > 1e-8f) {
          k_anc = u.attach_max_force / dist;
        }
      }
      g += diff * k_anc;
      dh += k_anc;
    }
  }
  if (body_valid[i] != 0) {
    float3 bp = load3(body_pts, i);
    float3 bn = load3(body_nrm, i);
    float gap = dot(xi - bp, bn);
    float load = contact_load(gap, u.body_thickness, u.body_stiffness);
    if (load > 0.0f) {
      g -= bn * load;
      dh += u.body_stiffness;
      if (u.body_friction > 0.0f) {
        float3 xp = load3(x_prev_sub, i);
        float3 bd = load3(body_disp, i);
        float3 rel = (xi - xp) - bd;
        float mu_load = u.body_friction * load;
        g += friction_grad_gpu(rel, bn, mu_load, 1e-3f);
        float3 tang = rel - bn * dot(rel, bn);
        float t_len = length(tang);
        dh += (t_len < 1e-3f) ? (2.0f * mu_load / 1e-3f) : (mu_load / t_len);
      }
    }
  }
  store3(grad, i, g);
  diag_h[i] = dh;
}

/* 4. 2D Stable Neo-Hookean Cloth Stretch + Wind */
kernel void k_cloth_stretch_grad(
    constant StepUniforms &u [[buffer(0)]],
    const device float *x [[buffer(1)]],
    const device int *tris [[buffer(2)]],
    const device float *tri_dm_inv [[buffer(3)]],
    const device float *tri_area [[buffer(4)]],
    const device float *stiff_scale [[buffer(5)]],
    device atomic_uint *grad [[buffer(6)]],
    device atomic_uint *diag_h [[buffer(7)]],
    const device uchar *torn_faces [[buffer(8)]],
    const device float *tri_ortho [[buffer(9)]],
    uint tid [[thread_position_in_grid]]) {
  int ti = int(tid);
  if (ti >= u.num_tris) return;
  if (torn_faces[ti] != 0) return;
  float area = tri_area[ti];
  if (area <= 1e-10f) return;
  int i0 = tris[ti * 3 + 0], i1 = tris[ti * 3 + 1], i2 = tris[ti * 3 + 2];
  float dm00 = tri_dm_inv[ti * 4 + 0], dm01 = tri_dm_inv[ti * 4 + 1];
  float dm10 = tri_dm_inv[ti * 4 + 2], dm11 = tri_dm_inv[ti * 4 + 3];
  float3 p0 = load3(x, i0), a = load3(x, i1) - p0, b = load3(x, i2) - p0;
  float s_sc = (stiff_scale[i0] + stiff_scale[i1] + stiff_scale[i2]) / 3.0f;
  float3 f0 = a * dm00 + b * dm10;
  float3 f1 = a * dm01 + b * dm11;
  float3 P0, P1;
  float k_diag = 0.0f;
  if (u.use_tri_ortho != 0) {
    float ku = max(0.0f, tri_ortho[ti * 4 + 0]) * s_sc;
    float kv = max(0.0f, tri_ortho[ti * 4 + 1]) * s_sc;
    float ks = max(0.0f, tri_ortho[ti * 4 + 2]) * s_sc;
    float nl = max(0.0f, tri_ortho[ti * 4 + 3]);
    float c_comp = 1.0f / (1.0f + 0.6f * nl);
    float lu = max(length(f0), 1e-6f);
    float su = lu - 1.0f;
    float du, hu;
    if (su >= 0.0f) {
      float su_c = min(su, 0.5f);
      du = ku * su * (1.0f + nl * su_c);
      hu = ku * (1.0f + 2.0f * nl * su_c);
    } else {
      du = ku * c_comp * su;
      hu = ku * c_comp;
    }
    float lv = max(length(f1), 1e-6f);
    float sv = lv - 1.0f;
    float dv, hv;
    if (sv >= 0.0f) {
      float sv_c = min(sv, 0.5f);
      dv = kv * sv * (1.0f + nl * sv_c);
      hv = kv * (1.0f + 2.0f * nl * sv_c);
    } else {
      dv = kv * c_comp * sv;
      hv = kv * c_comp;
    }
    float sh = dot(f0, f1);
    float sh_c = min(abs(sh), 0.75f);
    float ds_val = ks * sh * (1.0f + 0.5f * nl * sh_c * sh_c);
    float hs = ks * (1.0f + 1.5f * nl * sh_c * sh_c);
    P0 = (f0 * (du / lu) + f1 * ds_val) * area;
    P1 = (f1 * (dv / lv) + f0 * ds_val) * area;
    float3 cr = cross(f0, f1);
    float det = dot(cr, cr);
    float ratio = sqrt(max(det, 1e-20f));
    if (ratio < 0.25f) {
      float ka_guard = 0.25f * (ku + kv);
      float gd = ka_guard * (ratio - 0.25f) / max(ratio, 1e-6f);
      P0 += cross(f1, cr) * (gd * area);
      P1 += cross(cr, f0) * (gd * area);
      k_diag += ka_guard;
    }
    k_diag += hu + hv + hs;
  } else {
    float mu = u.tri_ke * s_sc;
    float bulk = (u.tri_ka + u.tri_ke) * s_sc;
    float slope = (bulk * (1e-10f - 1.0f) - mu) / 2e-10f;
    float3 cr = cross(f0, f1);
    float det = dot(cr, cr);
    float ratio = sqrt(max(det, 1e-20f));
    float deriv = (det < 1e-20f) ? slope : ((bulk * (ratio - 1.0f) - mu) / (2.0f * ratio));
    P0 = (f0 * mu + cross(f1, cr) * (2.0f * deriv)) * area;
    P1 = (f1 * mu + cross(cr, f0) * (2.0f * deriv)) * area;
    k_diag = mu + bulk;
  }
  float3 g1 = P0 * dm00 + P1 * dm01;
  float3 g2 = P0 * dm10 + P1 * dm11;
  float3 g0 = -(g1 + g2);
  float3 wind = float3(u.wx, u.wy, u.wz);
  if (dot(wind, wind) > 0.0f) {
    float3 fn = cross(a, b);
    float fl = length(fn);
    if (fl > 1e-8f) {
      float3 nrm = fn / fl;
      float3 fw = nrm * (-(0.5f * fl * dot(nrm, wind)) / 3.0f);
      g0 += fw; g1 += fw; g2 += fw;
    }
  }
  atomic_add_v3(grad, i0, g0);
  atomic_add_v3(grad, i1, g1);
  atomic_add_v3(grad, i2, g2);
  float kh = k_diag * area * (dm00 * dm00 + dm01 * dm01 + dm10 * dm10 + dm11 * dm11);
  atomic_add_f(&diag_h[i0], kh);
  atomic_add_f(&diag_h[i1], kh);
  atomic_add_f(&diag_h[i2], kh);
}

/* 5. Dihedral Hinge Bending preserving non-flat rest angle */
kernel void k_cloth_bend_grad(
    constant StepUniforms &u [[buffer(0)]],
    const device float *x [[buffer(1)]],
    const device int *hinges [[buffer(2)]],
    const device float *hinge_rest [[buffer(3)]],
    const device float *hinge_weight [[buffer(4)]],
    const device float *bend_scale [[buffer(5)]],
    device atomic_uint *grad [[buffer(6)]],
    device atomic_uint *diag_h [[buffer(7)]],
    uint tid [[thread_position_in_grid]]) {
  int hi = int(tid);
  if (hi >= u.num_hinges) return;
  float hw = hinge_weight[hi];
  if (hw <= 0.0f) return;
  int i0 = hinges[hi * 4 + 0], i1 = hinges[hi * 4 + 1];
  int i2 = hinges[hi * 4 + 2], i3 = hinges[hi * 4 + 3];
  float3 x0 = load3(x, i0), x1 = load3(x, i1), x2 = load3(x, i2), x3 = load3(x, i3);
  float3 a = x2 - x0, b = x3 - x0, c = x3 - x1, d = x2 - x1;
  float3 f1 = cross(a, b), f2 = cross(c, d), e = x3 - x2;
  float al = length(f1), bl = length(f2), el = length(e);
  if (al < 1e-6f || bl < 1e-6f || el < 1e-6f) return;
  float3 n1 = f1 / al, n2 = f2 / bl, tang = e / el;
  float3 cr = cross(n1, n2);
  float cs = dot(n1, n2), sn = dot(tang, cr);
  float angle = atan2(sn, cs) - hinge_rest[hi];
  angle -= 6.28318530717958647692f * rint(angle / 6.28318530717958647692f);
  float abs_ang = min(abs(angle), 1.5f);
  float nl_b = (u.bend_nonlinear > 0.0f) ? (1.0f + u.bend_nonlinear * abs_ang) : 1.0f;
  float nl_h = (u.bend_nonlinear > 0.0f) ? (1.0f + 2.0f * u.bend_nonlinear * abs_ang) : 1.0f;
  float b_base = u.bend_k * hw * 0.5f * (bend_scale[i2] + bend_scale[i3]);
  float wt = b_base * nl_b;
  float sc = wt * angle / max(cs * cs + sn * sn, 1e-8f);
  float dc = -sn * sc, ds = cs * sc;
  float3 g1_raw = n2 * dc + cross(n2, tang) * ds;
  float3 g2_raw = n1 * dc + cross(tang, n1) * ds;
  float3 ge_raw = cr * ds;
  float3 g1 = (g1_raw - n1 * dot(n1, g1_raw)) / al;
  float3 g2 = (g2_raw - n2 * dot(n2, g2_raw)) / bl;
  float3 ge = (ge_raw - tang * dot(tang, ge_raw)) / el;
  float3 ga = cross(b, g1), gb = cross(g1, a), gc = cross(d, g2), gd = cross(g2, c);
  atomic_add_v3(grad, i0, -(ga + gb));
  atomic_add_v3(grad, i1, -(gc + gd));
  atomic_add_v3(grad, i2, ga + gd - ge);
  atomic_add_v3(grad, i3, gb + gc + ge);
  float h1 = min(el / al, 1e4f);
  float h2 = min(el / bl, 1e4f);
  float s_inv = 2.0f * (h1 + h2);
  float b_h = b_base * nl_h;
  float kh0 = b_h * s_inv * h1;
  float kh1 = b_h * s_inv * h2;
  float kh23 = b_h * s_inv * 0.5f * (h1 + h2);
  atomic_add_f(&diag_h[i0], kh0); atomic_add_f(&diag_h[i1], kh1);
  atomic_add_f(&diag_h[i2], kh23); atomic_add_f(&diag_h[i3], kh23);
}

/* 6. 3D Volumetric Stable Neo-Hookean Tet Elasticity */
kernel void k_tet_grad(
    constant StepUniforms &u [[buffer(0)]],
    const device float *x [[buffer(1)]],
    const device int *tets [[buffer(2)]],
    const device float *tet_dm_inv [[buffer(3)]],
    const device float *tet_vol [[buffer(4)]],
    device atomic_uint *grad [[buffer(5)]],
    device atomic_uint *diag_h [[buffer(6)]],
    uint tid [[thread_position_in_grid]]) {
  int ti = int(tid);
  if (ti >= u.num_tets) return;
  int i0 = tets[ti * 4 + 0], i1 = tets[ti * 4 + 1], i2 = tets[ti * 4 + 2], i3 = tets[ti * 4 + 3];
  float3 p0 = load3(x, i0);
  float3 ds0 = load3(x, i1) - p0, ds1 = load3(x, i2) - p0, ds2 = load3(x, i3) - p0;
  int d0 = ti * 9;
  float D0 = tet_dm_inv[d0 + 0], D1 = tet_dm_inv[d0 + 1], D2 = tet_dm_inv[d0 + 2];
  float D3 = tet_dm_inv[d0 + 3], D4 = tet_dm_inv[d0 + 4], D5 = tet_dm_inv[d0 + 5];
  float D6 = tet_dm_inv[d0 + 6], D7 = tet_dm_inv[d0 + 7], D8 = tet_dm_inv[d0 + 8];
  float3 f0 = ds0 * D0 + ds1 * D3 + ds2 * D6;
  float3 f1 = ds0 * D1 + ds1 * D4 + ds2 * D7;
  float3 f2 = ds0 * D2 + ds1 * D5 + ds2 * D8;
  float3 c0 = cross(f1, f2), c1 = cross(f2, f0), c2 = cross(f0, f1);
  float J = dot(f0, c0);
  float alpha_nh = 1.0f + u.tet_mu / max(u.tet_lam, 1e-6f);
  float s = u.tet_lam * (J - alpha_nh);
  float3 P0 = f0 * u.tet_mu + c0 * s;
  float3 P1 = f1 * u.tet_mu + c1 * s;
  float3 P2 = f2 * u.tet_mu + c2 * s;
  float vol = tet_vol[ti];
  float3 g1 = (P0 * D0 + P1 * D1 + P2 * D2) * vol;
  float3 g2 = (P0 * D3 + P1 * D4 + P2 * D5) * vol;
  float3 g3 = (P0 * D6 + P1 * D7 + P2 * D8) * vol;
  float3 g0 = -(g1 + g2 + g3);
  atomic_add_v3(grad, i0, g0); atomic_add_v3(grad, i1, g1);
  atomic_add_v3(grad, i2, g2); atomic_add_v3(grad, i3, g3);
  float keff = (u.tet_mu + u.tet_lam) * vol / max(pow(max(vol, 1e-9f), 2.0f / 3.0f), 1e-5f);
  atomic_add_f(&diag_h[i0], keff); atomic_add_f(&diag_h[i1], keff);
  atomic_add_f(&diag_h[i2], keff); atomic_add_f(&diag_h[i3], keff);
}

/* 7. Loose Sewing / Zipper / Button Springs */
kernel void k_stitch_grad(
    constant StepUniforms &u [[buffer(0)]],
    const device float *x [[buffer(1)]],
    const device int *stitches [[buffer(2)]],
    const device float *stitch_rest [[buffer(3)]],
    const device float *stitch_scale [[buffer(4)]],
    device atomic_uint *grad [[buffer(5)]],
    device atomic_uint *diag_h [[buffer(6)]],
    uint tid [[thread_position_in_grid]]) {
  int si = int(tid);
  if (si >= u.num_stitches) return;
  float s_sc = stitch_scale[si];
  if (s_sc <= 0.0f) return;
  int a = stitches[si * 2 + 0], b = stitches[si * 2 + 1];
  float3 diff = load3(x, b) - load3(x, a);
  float keff = u.stitch_k * s_sc;
  float s_rest = stitch_rest[si];
  float3 gs;
  if (s_rest <= 1e-6f) {
    gs = diff * keff;
  } else {
    float dist = length(diff);
    if (dist <= s_rest || dist <= 1e-6f) return;
    gs = diff * (keff * (dist - s_rest) / dist);
  }
  atomic_add_v3(grad, a, -gs);
  atomic_add_v3(grad, b, gs);
  atomic_add_f(&diag_h[a], 2.0f * keff);
  atomic_add_f(&diag_h[b], 2.0f * keff);
}

/* 8. Self-Collision VT & EE Contact Penalty Gradients (indirect GPU meshlet-knn driven) */
kernel void k_self_vt_grad(
    constant StepUniforms &u [[buffer(0)]],
    const device float *x [[buffer(1)]],
    const device int *tris [[buffer(2)]],
    const device int *vt_pairs [[buffer(3)]],
    device atomic_uint *grad [[buffer(4)]],
    device atomic_uint *diag_h [[buffer(5)]],
    const device atomic_uint *pair_counts [[buffer(6)]],
    const device float *x_prev_sub [[buffer(7)]],
    uint tid [[thread_position_in_grid]]) {
  int n_vt = int(atomic_load_explicit(&pair_counts[0], memory_order_relaxed));
  int pi = int(tid);
  if (pi >= n_vt) return;
  int vi = vt_pairs[pi * 2 + 0], ti = vt_pairs[pi * 2 + 1];
  int t0 = tris[ti * 3 + 0], t1 = tris[ti * 3 + 1], t2 = tris[ti * 3 + 2];
  float3 pv = load3(x, vi), a = load3(x, t0), b = load3(x, t1), c = load3(x, t2);
  float3 bary;
  float3 cp = closest_point_tri(a, b, c, pv, bary);
  float3 sep = pv - cp;
  float dist = length(sep);
  float load = contact_load(dist, u.self_thickness, u.self_stiffness);
  if (load > 0.0f && dist > 1e-8f) {
    float3 n = sep / dist;
    float3 gn = n * (-load);
    float fh = 0.0f;
    if (u.self_friction > 0.0f) {
      float3 dv = pv - load3(x_prev_sub, vi);
      float3 dt0 = a - load3(x_prev_sub, t0);
      float3 dt1 = b - load3(x_prev_sub, t1);
      float3 dt2 = c - load3(x_prev_sub, t2);
      float3 rel = dv - (dt0 * bary.x + dt1 * bary.y + dt2 * bary.z);
      float mu_load = u.self_friction * load;
      gn += friction_grad_gpu(rel, n, mu_load, 1e-3f);
      float3 tang = rel - n * dot(rel, n);
      float t_len = length(tang);
      fh = (t_len < 1e-3f) ? (2.0f * mu_load / 1e-3f) : (mu_load / t_len);
    }
    atomic_add_v3(grad, vi, gn);
    atomic_add_v3(grad, t0, gn * (-bary.x));
    atomic_add_v3(grad, t1, gn * (-bary.y));
    atomic_add_v3(grad, t2, gn * (-bary.z));
    float k_vt = 2.0f * (u.self_stiffness + fh);
    atomic_add_f(&diag_h[vi], k_vt);
    atomic_add_f(&diag_h[t0], k_vt * bary.x);
    atomic_add_f(&diag_h[t1], k_vt * bary.y);
    atomic_add_f(&diag_h[t2], k_vt * bary.z);
  }
}

kernel void k_self_ee_grad(
    constant StepUniforms &u [[buffer(0)]],
    const device float *x [[buffer(1)]],
    const device int *edges [[buffer(2)]],
    const device int *ee_pairs [[buffer(3)]],
    device atomic_uint *grad [[buffer(4)]],
    const device atomic_uint *pair_counts [[buffer(5)]],
    device atomic_uint *diag_h [[buffer(6)]],
    uint tid [[thread_position_in_grid]]) {
  int n_ee = int(atomic_load_explicit(&pair_counts[1], memory_order_relaxed));
  int pi = int(tid);
  if (pi >= n_ee) return;
  int ei = ee_pairs[pi * 2 + 0], ej = ee_pairs[pi * 2 + 1];
  int a0 = edges[ei * 2 + 0], a1 = edges[ei * 2 + 1];
  int b0 = edges[ej * 2 + 0], b1 = edges[ej * 2 + 1];
  float3 pa = load3(x, a0), pb = load3(x, a1), pc = load3(x, b0), pd = load3(x, b1);
  float s = 0.0f, t = 0.0f;
  closest_edge_edge(pa, pb, pc, pd, s, t);
  float3 sep = (pa + (pb - pa) * s) - (pc + (pd - pc) * t);
  float dist = length(sep);
  float load = contact_load(dist, u.self_thickness, u.self_stiffness);
  if (load > 0.0f && dist > 1e-8f) {
    float3 gn = (sep / dist) * (-load);
    atomic_add_v3(grad, a0, gn * (1.0f - s));
    atomic_add_v3(grad, a1, gn * s);
    atomic_add_v3(grad, b0, gn * (t - 1.0f));
    atomic_add_v3(grad, b1, gn * (-t));
    float k_ee = 2.0f * u.self_stiffness;
    atomic_add_f(&diag_h[a0], k_ee * (1.0f - s));
    atomic_add_f(&diag_h[a1], k_ee * s);
    atomic_add_f(&diag_h[b0], k_ee * (1.0f - t));
    atomic_add_f(&diag_h[b1], k_ee * t);
  }
}

/* 9. Neural Optimizer Fused Metal Kernels (paired with MPSMatrixMultiplication) */
kernel void k_nn_rms_reduce(
    constant int2 &params [[buffer(0)]],
    const device float *grad_cur [[buffer(1)]],
    const device uchar *pinned [[buffer(2)]],
    device float *rms_out [[buffer(3)]],
    uint tid [[thread_index_in_threadgroup]],
    uint tg_size [[threads_per_threadgroup]]) {
  int num_verts = params.x;
  int soft_attach = params.y;
  threadgroup float sh_peak[256];
  threadgroup float sh_ssq[256];
  threadgroup uint sh_cnt[256];

  float local_peak = 0.0f;
  uint local_cnt = 0;
  for (int i = int(tid); i < num_verts; i += int(tg_size)) {
    if (soft_attach != 0 || pinned[i] == 0) {
      float3 g = to_yup(load3(grad_cur, i));
      local_peak = max(local_peak, max(abs(g.x), max(abs(g.y), abs(g.z))));
      local_cnt += 1;
    }
  }
  sh_peak[tid] = local_peak;
  sh_cnt[tid] = local_cnt;
  threadgroup_barrier(mem_flags::mem_threadgroup);
  for (uint s = tg_size / 2; s > 0; s >>= 1) {
    if (tid < s) {
      sh_peak[tid] = max(sh_peak[tid], sh_peak[tid + s]);
      sh_cnt[tid] += sh_cnt[tid + s];
    }
    threadgroup_barrier(mem_flags::mem_threadgroup);
  }
  float peak = sh_peak[0];
  uint free_cnt = sh_cnt[0];
  float local_ssq = 0.0f;
  if (peak > 0.0f && free_cnt > 0) {
    float inv_p = 1.0f / peak;
    for (int i = int(tid); i < num_verts; i += int(tg_size)) {
      if (soft_attach != 0 || pinned[i] == 0) {
        float3 g = to_yup(load3(grad_cur, i)) * inv_p;
        local_ssq += dot(g, g);
      }
    }
  }
  sh_ssq[tid] = local_ssq;
  threadgroup_barrier(mem_flags::mem_threadgroup);
  for (uint s = tg_size / 2; s > 0; s >>= 1) {
    if (tid < s) sh_ssq[tid] += sh_ssq[tid + s];
    threadgroup_barrier(mem_flags::mem_threadgroup);
  }
  if (tid == 0) {
    float tiny = 1.17549435e-38f;
    float ms = (free_cnt > 0) ? (sh_ssq[0] / float(free_cnt * 3)) : tiny;
    rms_out[0] = max(peak * sqrt(max(ms, tiny)), tiny);
  }
}

/* Fused feature build (Y-up soft-clipped 9ch) + input_encoder.0 (9->96 + bias + SiLU) -> H1[V, 96] */
kernel void k_nn_features_enc0(
    constant int2 &params [[buffer(0)]],
    const device float *grad_cur [[buffer(1)]],
    const device float *grad_prev [[buffer(2)]],
    const device float *prev_dx [[buffer(3)]],
    const device uchar *pinned [[buffer(4)]],
    const device float *rms_buf [[buffer(5)]],
    const device float *log_scale [[buffer(6)]],
    const device float *enc0_w [[buffer(7)]],
    const device float *enc0_b [[buffer(8)]],
    device float *h1_out [[buffer(9)]],
    uint tid [[thread_position_in_grid]]) {
  int num_verts = params.x;
  int soft_attach = params.y;
  int i = int(tid);
  if (i >= num_verts) return;
  float f[9];
  if (soft_attach == 0 && pinned[i] != 0) {
    for (int k = 0; k < 9; ++k) f[k] = 0.0f;
  } else {
    float inv_rms = 1.0f / rms_buf[0];
    float tiny = 1.17549435e-38f;
    float3 us = float3(
        max(exp(clamp(log_scale[0], -20.0f, 2.0f)), tiny),
        max(exp(clamp(log_scale[1], -20.0f, 2.0f)), tiny),
        max(exp(clamp(log_scale[2], -20.0f, 2.0f)), tiny));
    float3 gc = to_yup(load3(grad_cur, i));
    float3 gp = to_yup(load3(grad_prev, i));
    float3 dx = to_yup(load3(prev_dx, i));
    f[0] = soft_clip(gc.x * inv_rms); f[1] = soft_clip(gc.y * inv_rms); f[2] = soft_clip(gc.z * inv_rms);
    f[3] = soft_clip(gp.x * inv_rms); f[4] = soft_clip(gp.y * inv_rms); f[5] = soft_clip(gp.z * inv_rms);
    f[6] = soft_clip(dx.x / us.x);    f[7] = soft_clip(dx.y / us.y);    f[8] = soft_clip(dx.z / us.z);
  }
  int out_base = i * 96;
  for (int o = 0; o < 96; ++o) {
    int wbase = o * 9;
    float acc = enc0_b[o]
        + f[0] * enc0_w[wbase + 0] + f[1] * enc0_w[wbase + 1] + f[2] * enc0_w[wbase + 2]
        + f[3] * enc0_w[wbase + 3] + f[4] * enc0_w[wbase + 4] + f[5] * enc0_w[wbase + 5]
        + f[6] * enc0_w[wbase + 6] + f[7] * enc0_w[wbase + 7] + f[8] * enc0_w[wbase + 8];
    h1_out[out_base + o] = silu_f(acc);
  }
}

kernel void k_add_bias_silu(
    constant int2 &dims [[buffer(0)]], /* (V, C) */
    device float *buf [[buffer(1)]],
    const device float *bias [[buffer(2)]],
    uint tid [[thread_position_in_grid]]) {
  int total = dims.x * dims.y;
  int idx = int(tid);
  if (idx >= total) return;
  int c = idx % dims.y;
  buf[idx] = silu_f(buf[idx] + bias[c]);
}

kernel void k_add_bias_gelu(
    constant int2 &dims [[buffer(0)]], /* (V, C) */
    device float *buf [[buffer(1)]],
    const device float *bias [[buffer(2)]],
    uint tid [[thread_position_in_grid]]) {
  int total = dims.x * dims.y;
  int idx = int(tid);
  if (idx >= total) return;
  int c = idx % dims.y;
  buf[idx] = gelu_f(buf[idx] + bias[c]);
}

/* Vectorized FP32 -> FP16 conversion for Apple Silicon FP16 mixed-precision MPS neural GEMMs */
kernel void k_f32_to_f16(
    constant int &count [[buffer(0)]],
    const device float *src [[buffer(1)]],
    device half *dst [[buffer(2)]],
    uint tid [[thread_position_in_grid]]) {
  int i = int(tid);
  if (i >= count) return;
  dst[i] = half(clamp(src[i], -65000.0f, 65000.0f));
}

/* Fused: H[v, c] += bias[c], then LN_out[v, c] = LayerNorm(H[v, :], ln_w, ln_b) */
kernel void k_add_bias_ln96(
    constant int &num_verts [[buffer(0)]],
    device float *H [[buffer(1)]],
    const device float *bias [[buffer(2)]],
    const device float *ln_w [[buffer(3)]],
    const device float *ln_b [[buffer(4)]],
    device float *ln_out [[buffer(5)]],
    uint tid [[thread_position_in_grid]]) {
  int v = int(tid);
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
  float inv_std = rsqrt(var / 96.0f + 1e-5f);
  for (int c = 0; c < 96; ++c) {
    ln_out[base + c] = (H[base + c] - mean) * inv_std * ln_w[c] + ln_b[c];
  }
}

/* CSR Neighbor Mean: 1 thread per (vertex, channel) for fully coalesced memory access! */
kernel void k_csr_graph_mean(
    constant int &num_verts [[buffer(0)]],
    const device float *src [[buffer(1)]],
    const device int *row_ptr [[buffer(2)]],
    const device int *nbrs [[buffer(3)]],
    device float *dst [[buffer(4)]],
    uint tid [[thread_position_in_grid]]) {
  int total = num_verts * 96;
  int idx = int(tid);
  if (idx >= total) return;
  int v = idx / 96;
  int c = idx - v * 96;
  int beg = row_ptr[v], end = row_ptr[v + 1];
  float acc = 0.0f;
  for (int e = beg; e < end; ++e) {
    acc += src[nbrs[e] * 96 + c];
  }
  dst[idx] = acc / float(max(1, end - beg));
}

/* Stage 1: 96 threadgroups x 256 threads (1 threadgroup per channel) parallel mean pool over V vertices! */
kernel void k_pool_mean96(
    constant int &num_verts [[buffer(0)]],
    const device float *h_out [[buffer(1)]],
    device float *pooled_out [[buffer(2)]],
    uint tg_id [[threadgroup_position_in_grid]],
    uint tid [[thread_index_in_threadgroup]],
    uint tg_size [[threads_per_threadgroup]]) {
  threadgroup float sh[256];
  int c = int(tg_id);
  float acc = 0.0f;
  for (int v = int(tid); v < num_verts; v += int(tg_size)) {
    acc += h_out[v * 96 + c];
  }
  sh[tid] = acc;
  threadgroup_barrier(mem_flags::mem_threadgroup);
  for (uint s = tg_size / 2; s > 0; s >>= 1) {
    if (tid < s) sh[tid] += sh[tid + s];
    threadgroup_barrier(mem_flags::mem_threadgroup);
  }
  if (tid == 0) {
    pooled_out[c] = sh[0] / float(max(1, num_verts));
  }
}

/* Stage 2: 1 threadgroup of 96 threads evaluates scale_head (96->96->3) and updates log_scale/exp_scale */
kernel void k_scale_head_apply(
    constant float &max_log_scale [[buffer(0)]],
    const device float *pooled [[buffer(1)]],
    const device float *scale0_w [[buffer(2)]],
    const device float *scale0_b [[buffer(3)]],
    const device float *scale2_w [[buffer(4)]],
    const device float *scale2_b [[buffer(5)]],
    device float *log_scale [[buffer(6)]],
    device float *exp_scale [[buffer(7)]],
    uint tid [[thread_index_in_threadgroup]]) {
  threadgroup float sh0[96];
  if (tid < 96) {
    float acc = scale0_b[tid];
    int row = int(tid) * 96;
    for (int c = 0; c < 96; ++c) acc += pooled[c] * scale0_w[row + c];
    sh0[tid] = silu_f(acc);
  }
  threadgroup_barrier(mem_flags::mem_threadgroup);
  if (tid < 3) {
    float acc = scale2_b[tid];
    int row = int(tid) * 96;
    for (int c = 0; c < 96; ++c) acc += sh0[c] * scale2_w[row + c];
    float ctrl = 2.0f * tanh(acc * 0.5f) - 1.0f;
    float ls = max(-20.0f, log_scale[tid] + ctrl);
    if (max_log_scale > -19.0f) ls = min(ls, max_log_scale);
    log_scale[tid] = ls;
    exp_scale[tid] = exp(ls);
  }
}

/* Direction head layer 2 (96->3 -> tanh * exp_scale) + Z-up transform + optional candidate update */
kernel void k_dir_head_finish(
    constant StepUniforms &u [[buffer(0)]],
    constant int &write_cand [[buffer(1)]],
    const device float *dh [[buffer(2)]],
    const device float *dir2_w [[buffer(3)]],
    const device float *dir2_b [[buffer(4)]],
    const device float *exp_scale [[buffer(5)]],
    const device uchar *pinned [[buffer(6)]],
    const device float *x [[buffer(7)]],
    device float *out_dx [[buffer(8)]],
    device float *x_cand [[buffer(9)]],
    const device float *grad [[buffer(10)]],
    const device float *diag_h [[buffer(11)]],
    device uchar *proj_flag [[buffer(12)]],
    uint tid [[thread_position_in_grid]]) {
  int i = int(tid);
  if (i >= u.num_verts) return;
  if (write_cand != 0) proj_flag[i] = 0;
  if (pinned[i] != 0 && u.soft_attach == 0) {
    store3(out_dx, i, float3(0.0f));
    if (write_cand != 0) store3(x_cand, i, load3(x, i));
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
  float3 dy = float3(tanh(d0) * exp_scale[0], tanh(d1) * exp_scale[1], tanh(d2) * exp_scale[2]);
  float3 dz = from_yup(dy);
  store3(out_dx, i, dz);
  if (write_cand != 0) {
    /* Match the CPU descent region. Raw neural forward evaluation is unchanged. */
    if (u.num_tets == 0) {
      float3 step = load3(grad, i) * (-0.65f / max(diag_h[i], 1e-4f));
      step *= min(1.0f, 0.04f / max(length(step), 1e-12f));
      float3 error = dz - step;
      dz = step + error * min(1.0f, 0.5f * length(step) / max(length(error), 1e-12f));
    }
    float3 xc = load3(x, i) + dz;
    if (u.has_floor != 0 && xc.z < u.floor_z && (u.soft_attach != 0 || pinned[i] == 0)) {
      xc.z = u.floor_z;
      proj_flag[i] = 1;
    }
    store3(x_cand, i, xc);
  }
}

/* Analytical preconditioned step + optional Chebyshev semi-iterative acceleration */
kernel void k_analytical_step(
    constant StepUniforms &u [[buffer(0)]],
    const device float *x [[buffer(1)]],
    const device float *grad [[buffer(2)]],
    const device float *diag_h [[buffer(3)]],
    const device uchar *pinned [[buffer(4)]],
    device float *x_cand [[buffer(5)]],
    const device float *x_prev_iter [[buffer(6)]],
    device uchar *proj_flag [[buffer(7)]],
    uint tid [[thread_position_in_grid]]) {
  int i = int(tid);
  if (i >= u.num_verts) return;
  proj_flag[i] = 0;
  float3 xi = load3(x, i);
  if (u.soft_attach == 0 && pinned[i] != 0) {
    store3(x_cand, i, xi);
    return;
  }
  float3 g = load3(grad, i);
  float3 d = clamp(g * (-0.65f / max(diag_h[i], 1e-4f)), float3(-0.04f), float3(0.04f));
  float3 xc = xi + d;
  if (u.chebyshev_omega > 1.0f) {
    float3 xp = load3(x_prev_iter, i);
    float3 x_cheb = xp + (xc - xp) * u.chebyshev_omega;
    float3 step_c = x_cheb - xi;
    float sl = length(step_c);
    if (sl > 0.04f) x_cheb = xi + step_c * (0.04f / sl);
    xc = x_cheb;
  }
  if (u.has_floor != 0 && xc.z < u.floor_z) {
    xc.z = u.floor_z;
    proj_flag[i] = 1;
  }
  store3(x_cand, i, xc);
}

/* 10. GPU Divide-and-Truncate (DAT) Separating-Plane Projection */
kernel void k_dat_init_body(
    constant StepUniforms &u [[buffer(0)]],
    const device float *x [[buffer(1)]],
    device float *x_cand [[buffer(2)]],
    const device uchar *pinned [[buffer(3)]],
    const device float *body_pts [[buffer(4)]],
    const device float *body_nrm [[buffer(5)]],
    const device uchar *body_valid [[buffer(6)]],
    device atomic_uint *frac [[buffer(7)]],
    device atomic_uint *trunc_count [[buffer(8)]],
    const device float *body_disp [[buffer(9)]],
    device uchar *proj_flag [[buffer(10)]],
    uint tid [[thread_position_in_grid]]) {
  int i = int(tid);
  if (i >= u.num_verts) return;
  float f = 1.0f;
  if (u.enable_dat != 0 && body_valid[i] != 0 && (u.soft_attach != 0 || pinned[i] == 0)) {
    float3 xi = load3(x, i);
    float3 xc = load3(x_cand, i);
    float3 bp = load3(body_pts, i);
    float3 bn = load3(body_nrm, i);
    float3 bd = (u.joint_body_dat != 0) ? load3(body_disp, i) : float3(0.0f);
    float3 plane_pt = bp + bn * u.body_thickness;
    float gap_cur = dot(xi - plane_pt, bn);
    float gap_cand = dot(xc - plane_pt, bn);
    if (gap_cand < 0.0f) {
      float gap_target = (gap_cur > 1e-4f)
          ? ((1.0f - u.dat_gamma) * min(gap_cur, u.body_thickness * 0.25f))
          : 0.0f;
      float dn = gap_target - gap_cand;
      float3 xc_proj = xc + bn * dn;
      if (u.joint_body_dat != 0 && dot(bd, bn) > 0.0f) {
        float gap_m = dot(xc_proj - (plane_pt + bd), bn);
        if (gap_m < 0.0f) {
          dn += -gap_m;
          xc_proj += bn * (-gap_m);
        }
      }
      if (u.body_friction > 0.0f && dn > 0.0f) {
        float3 rel_t = (xc_proj - xi) - bd;
        rel_t -= bn * dot(rel_t, bn);
        float t_len = length(rel_t);
        if (t_len > 1e-8f) {
          float scale = min(1.0f, (u.body_friction * dn) / t_len);
          xc_proj -= rel_t * scale;
        }
      }
      store3(x_cand, i, xc_proj);
      proj_flag[i] = 1;
      atomic_fetch_add_explicit(trunc_count, 1u, memory_order_relaxed);
    }
  }
  atomic_store_explicit(&frac[i], as_type<uint>(f), memory_order_relaxed);
}

kernel void k_dat_vt_clip(
    constant StepUniforms &u [[buffer(0)]],
    const device float *x [[buffer(1)]],
    const device float *x_cand [[buffer(2)]],
    const device int *tris [[buffer(3)]],
    const device int *vt_pairs [[buffer(4)]],
    device atomic_uint *frac [[buffer(5)]],
    const device atomic_uint *pair_counts [[buffer(6)]],
    uint tid [[thread_position_in_grid]]) {
  int n_vt = int(atomic_load_explicit(&pair_counts[0], memory_order_relaxed));
  int pi = int(tid);
  if (pi >= n_vt) return;
  int vi = vt_pairs[pi * 2 + 0], ti = vt_pairs[pi * 2 + 1];
  int t0 = tris[ti * 3 + 0], t1 = tris[ti * 3 + 1], t2 = tris[ti * 3 + 2];
  float3 pv = load3(x, vi), a = load3(x, t0), b = load3(x, t1), c = load3(x, t2);
  float3 bary;
  float3 cp = closest_point_tri(a, b, c, pv, bary);
  float3 sep = pv - cp;
  float dist = length(sep);
  if (dist <= 1e-7f) return;
  float3 n = sep / dist;
  float3 plane_pt = (pv + cp) * 0.5f;
  float eps = 0.5f * min(dist * 0.25f, u.self_thickness * 0.25f);
  float tv = plane_truncation_t(pv, load3(x_cand, vi) - pv, n, plane_pt, u.dat_gamma, eps);
  float t_0 = plane_truncation_t(a, load3(x_cand, t0) - a, -n, plane_pt, u.dat_gamma, eps);
  float t_1 = plane_truncation_t(b, load3(x_cand, t1) - b, -n, plane_pt, u.dat_gamma, eps);
  float t_2 = plane_truncation_t(c, load3(x_cand, t2) - c, -n, plane_pt, u.dat_gamma, eps);
  if (tv < 1.0f) atomic_min_nonneg_f(&frac[vi], tv);
  if (t_0 < 1.0f) atomic_min_nonneg_f(&frac[t0], t_0);
  if (t_1 < 1.0f) atomic_min_nonneg_f(&frac[t1], t_1);
  if (t_2 < 1.0f) atomic_min_nonneg_f(&frac[t2], t_2);
}

kernel void k_dat_ee_clip(
    constant StepUniforms &u [[buffer(0)]],
    const device float *x [[buffer(1)]],
    const device float *x_cand [[buffer(2)]],
    const device int *edges [[buffer(3)]],
    const device int *ee_pairs [[buffer(4)]],
    device atomic_uint *frac [[buffer(5)]],
    const device atomic_uint *pair_counts [[buffer(6)]],
    uint tid [[thread_position_in_grid]]) {
  int n_ee = int(atomic_load_explicit(&pair_counts[1], memory_order_relaxed));
  int pi = int(tid);
  if (pi >= n_ee) return;
  int ei = ee_pairs[pi * 2 + 0], ej = ee_pairs[pi * 2 + 1];
  int a0 = edges[ei * 2 + 0], a1 = edges[ei * 2 + 1];
  int b0 = edges[ej * 2 + 0], b1 = edges[ej * 2 + 1];
  float3 pa = load3(x, a0), pb = load3(x, a1), pc = load3(x, b0), pd = load3(x, b1);
  float s = 0.0f, t = 0.0f;
  closest_edge_edge(pa, pb, pc, pd, s, t);
  float3 p1 = pa + (pb - pa) * s, p2 = pc + (pd - pc) * t;
  float3 sep = p1 - p2;
  float dist = length(sep);
  if (dist <= 1e-7f) return;
  float3 n = sep / dist;
  float3 plane_pt = (p1 + p2) * 0.5f;
  float eps = 0.5f * min(dist * 0.25f, u.self_thickness * 0.25f);
  float ta0 = plane_truncation_t(pa, load3(x_cand, a0) - pa, n, plane_pt, u.dat_gamma, eps);
  float ta1 = plane_truncation_t(pb, load3(x_cand, a1) - pb, n, plane_pt, u.dat_gamma, eps);
  float tb0 = plane_truncation_t(pc, load3(x_cand, b0) - pc, -n, plane_pt, u.dat_gamma, eps);
  float tb1 = plane_truncation_t(pd, load3(x_cand, b1) - pd, -n, plane_pt, u.dat_gamma, eps);
  if (ta0 < 1.0f) atomic_min_nonneg_f(&frac[a0], ta0);
  if (ta1 < 1.0f) atomic_min_nonneg_f(&frac[a1], ta1);
  if (tb0 < 1.0f) atomic_min_nonneg_f(&frac[b0], tb0);
  if (tb1 < 1.0f) atomic_min_nonneg_f(&frac[b1], tb1);
}

kernel void k_dat_apply_history(
    constant StepUniforms &u [[buffer(0)]],
    device float *x [[buffer(1)]],
    const device float *x_cand [[buffer(2)]],
    const device float *grad [[buffer(3)]],
    const device uint *frac [[buffer(4)]],
    device float *hist_grad [[buffer(5)]],
    device float *hist_dx [[buffer(6)]],
    device atomic_uint *trunc_count [[buffer(7)]],
    device float *x_prev_iter [[buffer(8)]],
    const device uchar *pinned [[buffer(9)]],
    const device uchar *proj_flag [[buffer(10)]],
    uint tid [[thread_position_in_grid]]) {
  int i = int(tid);
  if (i >= u.num_verts) return;
  float3 xo = load3(x, i);
  float3 xc = load3(x_cand, i);
  float f = (u.enable_dat != 0) ? as_type<float>(frac[i]) : 1.0f;
  bool clipped = (f < 0.9999f);
  float3 xn = clipped ? (xo + (xc - xo) * f) : xc;
  if (clipped) atomic_fetch_add_explicit(trunc_count, 1u, memory_order_relaxed);
  bool floor_hit = false;
  if (u.has_floor != 0 && xn.z < u.floor_z && (u.soft_attach != 0 || pinned[i] == 0)) {
    xn.z = u.floor_z;
    floor_hit = true;
  }
  /* Reset Chebyshev momentum on any projection (DAT, body push-out, strain, or floor clamp). */
  bool projected = clipped || floor_hit || (proj_flag[i] != 0);
  store3(x_prev_iter, i, projected ? xn : xo);
  store3(hist_dx, i, xn - xo);
  store3(hist_grad, i, load3(grad, i));
  store3(x, i, xn);
}

/* Pre-iteration swept prediction DAT apply (keeps hist_grad/hist_dx intact, initializes x & x_prev_iter). */
kernel void k_dat_predict_apply(
    constant StepUniforms &u [[buffer(0)]],
    constant int &use_frac [[buffer(1)]],
    device float *x [[buffer(2)]],
    const device float *x_cand [[buffer(3)]],
    const device uint *frac [[buffer(4)]],
    device float *x_prev_iter [[buffer(5)]],
    device atomic_uint *trunc_count [[buffer(6)]],
    uint tid [[thread_position_in_grid]]) {
  int i = int(tid);
  if (i >= u.num_verts) return;
  float3 xo = load3(x, i);
  float3 xc = load3(x_cand, i);
  float f = (use_frac != 0) ? as_type<float>(frac[i]) : 1.0f;
  float3 xn = (f < 0.9999f) ? (xo + (xc - xo) * f) : xc;
  if (use_frac != 0 && f < 0.9999f) atomic_fetch_add_explicit(trunc_count, 1u, memory_order_relaxed);
  store3(x, i, xn);
  store3(x_prev_iter, i, xn);
}

/* Force-limited interactive grab (1 threadgroup of 256 threads; exact Huber L2 total-force cap <= grab_max_f). */
kernel void k_grab_grad(
    constant StepUniforms &u [[buffer(0)]],
    const device float *x [[buffer(1)]],
    const device uchar *pinned [[buffer(2)]],
    const device int *grab_verts [[buffer(3)]],
    const device float *grab_weights [[buffer(4)]],
    const device float *grab_offsets [[buffer(5)]],
    device atomic_uint *grad [[buffer(6)]],
    device atomic_uint *diag_h [[buffer(7)]],
    uint tid [[thread_index_in_threadgroup]]) {
  threadgroup float sh_fmag[256];
  int k = int(tid);
  float3 fk = float3(0.0f);
  float wk = 0.0f;
  int vi = -1;
  if (k < u.grab_count && u.grab_k > 0.0f) {
    vi = grab_verts[k];
    if (vi >= 0 && vi < u.num_verts && (u.soft_attach != 0 || pinned[vi] == 0)) {
      wk = grab_weights[k];
      float3 tgt = float3(u.grab_tx, u.grab_ty, u.grab_tz) + load3(grab_offsets, k);
      fk = (load3(x, vi) - tgt) * (wk * u.grab_k);
    } else {
      vi = -1;
    }
  }
  sh_fmag[tid] = (vi >= 0) ? length(fk) : 0.0f;
  threadgroup_barrier(mem_flags::mem_threadgroup);
  for (uint s = 128; s > 0; s >>= 1) {
    if (tid < s) sh_fmag[tid] += sh_fmag[tid + s];
    threadgroup_barrier(mem_flags::mem_threadgroup);
  }
  float f_sum = sh_fmag[0];
  float scale = (u.grab_max_f > 0.0f && f_sum > u.grab_max_f) ? (u.grab_max_f / f_sum) : 1.0f;
  if (vi >= 0) {
    atomic_add_v3(grad, vi, fk * scale);
    atomic_add_f(&diag_h[vi], (wk * u.grab_k) * scale);
  }
}

/* Unilateral tensile edge strain limiter on x_cand with bit-exact ping-pong wake mask. */
struct StrainPassInfo {
  int num_verts;
  int pass;
  int cur_off;
  int next_off;
};

kernel void k_strain_zero(
    constant StrainPassInfo &sp [[buffer(0)]],
    device atomic_uint *dx_acc [[buffer(1)]],
    device atomic_uint *deg_acc [[buffer(2)]],
    device uint *wake [[buffer(3)]],
    uint tid [[thread_position_in_grid]]) {
  int i = int(tid);
  if (i >= sp.num_verts) return;
  atomic_store_explicit(&dx_acc[i * 3 + 0], 0u, memory_order_relaxed);
  atomic_store_explicit(&dx_acc[i * 3 + 1], 0u, memory_order_relaxed);
  atomic_store_explicit(&dx_acc[i * 3 + 2], 0u, memory_order_relaxed);
  atomic_store_explicit(&deg_acc[i], 0u, memory_order_relaxed);
  wake[sp.next_off + i] = 0u;
}

kernel void k_strain_accum(
    constant StepUniforms &u [[buffer(0)]],
    const device float *x_cand [[buffer(1)]],
    const device float *mass [[buffer(2)]],
    const device uchar *pinned [[buffer(3)]],
    const device int *edges [[buffer(4)]],
    const device float *edge_rest [[buffer(5)]],
    const device uchar *edge_dead [[buffer(6)]],
    device atomic_uint *dx_acc [[buffer(7)]],
    device atomic_uint *deg_acc [[buffer(8)]],
    constant StrainPassInfo &sp [[buffer(9)]],
    const device uint *wake [[buffer(10)]],
    uint tid [[thread_position_in_grid]]) {
  int ei = int(tid);
  if (ei >= u.num_edges || edge_dead[ei] != 0) return;
  float rl = edge_rest[ei];
  if (rl <= 1e-6f) return;
  int a = edges[ei * 2 + 0], b = edges[ei * 2 + 1];
  if (sp.pass > 0 && wake[sp.cur_off + a] == 0u && wake[sp.cur_off + b] == 0u) return;
  float wa = (u.soft_attach == 0 && pinned[a] != 0) ? 0.0f : (1.0f / max(mass[a], 1e-7f));
  float wb = (u.soft_attach == 0 && pinned[b] != 0) ? 0.0f : (1.0f / max(mass[b], 1e-7f));
  float wsum = wa + wb;
  if (wsum <= 1e-12f) return;
  float3 pa = load3(x_cand, a), pb = load3(x_cand, b);
  float3 d = pb - pa;
  float dist = length(d);
  float max_len = rl * u.strain_limit;
  if (dist <= max_len || dist <= 1e-7f) return;
  float3 corr = d * ((dist - max_len) / dist);
  if (wa > 0.0f) {
    atomic_add_v3(dx_acc, a, corr * (wa / wsum));
    atomic_fetch_add_explicit(&deg_acc[a], 1u, memory_order_relaxed);
  }
  if (wb > 0.0f) {
    atomic_add_v3(dx_acc, b, corr * (-wb / wsum));
    atomic_fetch_add_explicit(&deg_acc[b], 1u, memory_order_relaxed);
  }
}

kernel void k_strain_apply(
    constant StrainPassInfo &sp [[buffer(0)]],
    device float *x_cand [[buffer(1)]],
    const device atomic_uint *dx_acc [[buffer(2)]],
    const device atomic_uint *deg_acc [[buffer(3)]],
    device uint *wake [[buffer(4)]],
    constant StepUniforms &u [[buffer(5)]],
    const device uchar *pinned [[buffer(6)]],
    device uchar *proj_flag [[buffer(7)]],
    uint tid [[thread_position_in_grid]]) {
  int i = int(tid);
  if (i >= sp.num_verts) return;
  uint deg = atomic_load_explicit(&deg_acc[i], memory_order_relaxed);
  if (deg == 0u) return;
  float s = min(1.0f, 1.45f / float(deg));
  float3 dx = float3(
      as_type<float>(atomic_load_explicit(&dx_acc[i * 3 + 0], memory_order_relaxed)),
      as_type<float>(atomic_load_explicit(&dx_acc[i * 3 + 1], memory_order_relaxed)),
      as_type<float>(atomic_load_explicit(&dx_acc[i * 3 + 2], memory_order_relaxed)));
  float3 xn = load3(x_cand, i) + dx * s;
  if (u.has_floor != 0 && xn.z < u.floor_z && (u.soft_attach != 0 || pinned[i] == 0)) {
    xn.z = u.floor_z;
  }
  store3(x_cand, i, xn);
  wake[sp.next_off + i] = 1u;
  proj_flag[i] = 1;
}

/* 11. Post-substep velocity update */
kernel void k_update_vel(
    constant StepUniforms &u [[buffer(0)]],
    const device float *x [[buffer(1)]],
    const device float *x_prev_sub [[buffer(2)]],
    const device uchar *pinned [[buffer(3)]],
    device float *vel [[buffer(4)]],
    device float *prev_vel [[buffer(5)]],
    const device uchar *proj_flag [[buffer(6)]],
    uint tid [[thread_position_in_grid]]) {
  int i = int(tid);
  if (i >= u.num_verts) return;
  store3(prev_vel, i, load3(vel, i));
  if (u.soft_attach == 0 && pinned[i] != 0) {
    store3(vel, i, float3(0.0f));
    return;
  }
  float3 v = (load3(x, i) - load3(x_prev_sub, i)) / max(u.sub_dt, 1e-6f);
  if (u.settle_damping > 0.0f && proj_flag[i] != 0) {
    v *= (1.0f - 0.85f * u.settle_damping);
  }
  float spd = length(v);
  if (u.vel_sleep_eps > 0.0f && spd < u.vel_sleep_eps) {
    v *= (spd / u.vel_sleep_eps);
    spd = length(v);
  }
  if (spd > 6.0f) v *= (6.0f / spd);
  store3(vel, i, v);
}

/* 12. Native Metal meshlet-knn GPU Broadphase (MIT LuckyIYI/fast-collision-detection algorithm) */
inline half to_half_min(float v) {
  float c = clamp(v, -65504.0f, 65504.0f);
  half h = half(c);
  return (float(h) > c) ? half(max(-65504.0f, c - max(1e-3f, abs(c) * 2e-3f))) : h;
}

inline half to_half_max(float v) {
  float c = clamp(v, -65504.0f, 65504.0f);
  half h = half(c);
  return (float(h) < c) ? half(min(65504.0f, c + max(1e-3f, abs(c) * 2e-3f))) : h;
}

inline bool box16_contains_pt(MeshletBox16 b, float3 p) {
  return p.x >= float(b.minx) && p.x <= float(b.maxx) &&
         p.y >= float(b.miny) && p.y <= float(b.maxy) &&
         p.z >= float(b.minz) && p.z <= float(b.maxz);
}

inline bool box16_overlaps_seg(MeshletBox16 b, float3 pa, float3 pb) {
  float3 slo = min(pa, pb), shi = max(pa, pb);
  return !(shi.x < float(b.minx) || slo.x > float(b.maxx) ||
           shi.y < float(b.miny) || slo.y > float(b.maxy) ||
           shi.z < float(b.minz) || slo.z > float(b.maxz));
}

inline bool is_tri_excluded_gpu(int vi, int fi, const device int *excl_off, const device int *excl_tris,
                                const device uchar *torn_faces) {
  if (torn_faces[fi]) return true;
  int beg = excl_off[vi], end = excl_off[vi + 1];
  for (int k = beg; k < end; ++k) {
    if (excl_tris[k] == fi) return true;
  }
  return false;
}

inline bool is_edge_excluded_gpu(int ei, int ej, const device int *excl_off, const device int *excl_edges,
                                 const device uchar *edge_dead) {
  if (edge_dead[ei] || edge_dead[ej]) return true;
  int beg = excl_off[ei], end = excl_off[ei + 1];
  for (int k = beg; k < end; ++k) {
    if (excl_edges[k] == ej) return true;
  }
  return false;
}

inline void insert_topk4(int idx, float d2, thread int best_id[4], thread float best_d2[4]) {
  for (int i = 0; i < 4; ++i) {
    if (best_id[i] == idx) {
      if (d2 < best_d2[i]) best_d2[i] = d2;
      return;
    }
  }
  if (d2 > best_d2[3] + 1e-10f) return;
  if (abs(d2 - best_d2[3]) <= 1e-10f && (best_id[3] >= 0 && idx >= best_id[3])) return;
  int p = 3;
  while (p > 0) {
    bool better = (d2 < best_d2[p - 1] - 1e-10f) ||
                  (abs(d2 - best_d2[p - 1]) <= 1e-10f && (best_id[p - 1] < 0 || idx < best_id[p - 1]));
    if (!better) break;
    best_d2[p] = best_d2[p - 1];
    best_id[p] = best_id[p - 1];
    --p;
  }
  best_d2[p] = d2;
  best_id[p] = idx;
}

kernel void k_meshlet_cfl_init(
    constant MeshletUniforms &m [[buffer(0)]],
    device atomic_uint *cfl_state [[buffer(1)]],
    uint tid [[thread_position_in_grid]]) {
  if (tid > 0) return;
  atomic_store_explicit(&cfl_state[0], 0u, memory_order_relaxed);
  atomic_store_explicit(&cfl_state[1], 0u, memory_order_relaxed);
  uint age = atomic_load_explicit(&cfl_state[3], memory_order_relaxed);
  uint rebuild = (m.force_rebuild != 0 || age == 0u || age >= 6u) ? 1u : 0u;
  atomic_store_explicit(&cfl_state[2], rebuild, memory_order_relaxed);
}

kernel void k_meshlet_cfl_check(
    constant MeshletUniforms &m [[buffer(0)]],
    const device float *pos [[buffer(1)]],
    const device float *pos_snap [[buffer(2)]],
    device atomic_uint *cfl_state [[buffer(3)]],
    uint tid [[thread_position_in_grid]]) {
  int i = int(tid);
  if (i >= m.num_verts) return;
  float3 d = load3(pos, i) - load3(pos_snap, i);
  if (dot(d, d) > m.cfl_thresh2) {
    atomic_store_explicit(&cfl_state[2], 1u, memory_order_relaxed);
  }
}

kernel void k_meshlet_tri_boxes(
    constant MeshletUniforms &m [[buffer(0)]],
    const device float *pos [[buffer(1)]],
    const device int *tris [[buffer(2)]],
    const device int *ml_off [[buffer(3)]],
    const device int *ml_cnt [[buffer(4)]],
    const device int *ml_tris [[buffer(5)]],
    const device atomic_uint *cfl_state [[buffer(6)]],
    device MeshletBox16 *out_boxes [[buffer(7)]],
    uint tid [[thread_position_in_grid]]) {
  int mi = int(tid);
  if (mi >= m.num_meshlets) return;
  if (atomic_load_explicit(&cfl_state[2], memory_order_relaxed) == 0u) return;
  int off = ml_off[mi], cnt = ml_cnt[mi];
  float3 bmin = float3(1e30f), bmax = float3(-1e30f);
  for (int k = 0; k < cnt; ++k) {
    int f = ml_tris[off + k];
    for (int c = 0; c < 3; ++c) {
      float3 p = load3(pos, tris[f * 3 + c]);
      bmin = min(bmin, p);
      bmax = max(bmax, p);
    }
  }
  bmin -= float3(m.broad_r);
  bmax += float3(m.broad_r);
  out_boxes[mi] = {to_half_min(bmin.x), to_half_min(bmin.y), to_half_min(bmin.z), half(0.0f),
                   to_half_max(bmax.x), to_half_max(bmax.y), to_half_max(bmax.z), half(0.0f)};
}

kernel void k_meshlet_tri_superboxes(
    constant MeshletUniforms &m [[buffer(0)]],
    const device MeshletBox16 *ml_boxes [[buffer(1)]],
    const device atomic_uint *cfl_state [[buffer(2)]],
    device MeshletBox16 *sb_boxes [[buffer(3)]],
    uint tid [[thread_position_in_grid]]) {
  int sb = int(tid);
  if (sb >= m.num_superboxes) return;
  if (atomic_load_explicit(&cfl_state[2], memory_order_relaxed) == 0u) return;
  int m0 = sb * 32, m1 = min(m.num_meshlets, m0 + 32);
  float3 bmin = float3(1e30f), bmax = float3(-1e30f);
  for (int mi = m0; mi < m1; ++mi) {
    MeshletBox16 b = ml_boxes[mi];
    bmin = min(bmin, float3(float(b.minx), float(b.miny), float(b.minz)));
    bmax = max(bmax, float3(float(b.maxx), float(b.maxy), float(b.maxz)));
  }
  sb_boxes[sb] = {to_half_min(bmin.x), to_half_min(bmin.y), to_half_min(bmin.z), half(0.0f),
                  to_half_max(bmax.x), to_half_max(bmax.y), to_half_max(bmax.z), half(0.0f)};
}

kernel void k_meshlet_edge_boxes(
    constant MeshletUniforms &m [[buffer(0)]],
    const device float *pos [[buffer(1)]],
    const device int *edges [[buffer(2)]],
    const device int *ml_e_off [[buffer(3)]],
    const device int *ml_e_cnt [[buffer(4)]],
    const device int *ml_edges [[buffer(5)]],
    const device atomic_uint *cfl_state [[buffer(6)]],
    device MeshletBox16 *out_boxes [[buffer(7)]],
    uint tid [[thread_position_in_grid]]) {
  int mi = int(tid);
  if (mi >= m.num_edge_meshlets) return;
  if (atomic_load_explicit(&cfl_state[2], memory_order_relaxed) == 0u) return;
  int off = ml_e_off[mi], cnt = ml_e_cnt[mi];
  float3 bmin = float3(1e30f), bmax = float3(-1e30f);
  for (int k = 0; k < cnt; ++k) {
    int e = ml_edges[off + k];
    float3 pa = load3(pos, edges[e * 2 + 0]);
    float3 pb = load3(pos, edges[e * 2 + 1]);
    bmin = min(bmin, min(pa, pb));
    bmax = max(bmax, max(pa, pb));
  }
  bmin -= float3(m.broad_r);
  bmax += float3(m.broad_r);
  out_boxes[mi] = {to_half_min(bmin.x), to_half_min(bmin.y), to_half_min(bmin.z), half(0.0f),
                   to_half_max(bmax.x), to_half_max(bmax.y), to_half_max(bmax.z), half(0.0f)};
}

kernel void k_meshlet_edge_superboxes(
    constant MeshletUniforms &m [[buffer(0)]],
    const device MeshletBox16 *ml_e_boxes [[buffer(1)]],
    const device atomic_uint *cfl_state [[buffer(2)]],
    device MeshletBox16 *sb_e_boxes [[buffer(3)]],
    uint tid [[thread_position_in_grid]]) {
  int sb = int(tid);
  if (sb >= m.num_edge_superboxes) return;
  if (atomic_load_explicit(&cfl_state[2], memory_order_relaxed) == 0u) return;
  int m0 = sb * 32, m1 = min(m.num_edge_meshlets, m0 + 32);
  float3 bmin = float3(1e30f), bmax = float3(-1e30f);
  for (int mi = m0; mi < m1; ++mi) {
    MeshletBox16 b = ml_e_boxes[mi];
    bmin = min(bmin, float3(float(b.minx), float(b.miny), float(b.minz)));
    bmax = max(bmax, float3(float(b.maxx), float(b.maxy), float(b.maxz)));
  }
  sb_e_boxes[sb] = {to_half_min(bmin.x), to_half_min(bmin.y), to_half_min(bmin.z), half(0.0f),
                    to_half_max(bmax.x), to_half_max(bmax.y), to_half_max(bmax.z), half(0.0f)};
}

kernel void k_meshlet_vt_knn(
    constant MeshletUniforms &m [[buffer(0)]],
    const device float *pos [[buffer(1)]],
    const device int *tris [[buffer(2)]],
    const device int *ml_off [[buffer(3)]],
    const device int *ml_cnt [[buffer(4)]],
    const device int *ml_tris [[buffer(5)]],
    const device MeshletBox16 *ml_boxes [[buffer(6)]],
    const device MeshletBox16 *sb_boxes [[buffer(7)]],
    const device int *vert_graph8 [[buffer(8)]],
    const device int *face_adj4 [[buffer(9)]],
    const device int *excl_off [[buffer(10)]],
    const device int *excl_tris [[buffer(11)]],
    const device int *vt_knn_in [[buffer(12)]],
    device int *vt_pairs [[buffer(13)]],
    device atomic_uint *cfl_state [[buffer(14)]],
    device int *vt_knn_out [[buffer(15)]],
    const device uchar *torn_faces [[buffer(16)]],
    uint tid [[thread_position_in_grid]]) {
  int vi = int(tid);
  if (vi >= m.num_verts || m.num_tris <= 0) return;
  float3 pv = load3(pos, vi);
  float broad_r2 = m.broad_r * m.broad_r;
  float r2 = m.radius * m.radius;
  uint rebuild = atomic_load_explicit(&cfl_state[2], memory_order_relaxed);

  int best_id[4] = {-1, -1, -1, -1};
  float best_d2[4] = {1e30f, 1e30f, 1e30f, 1e30f};

  for (int s = 0; s < 4; ++s) {
    int pf = vt_knn_in[vi * 4 + s];
    if (pf >= 0 && pf < m.num_tris) {
      int t0 = tris[pf * 3 + 0], t1 = tris[pf * 3 + 1], t2 = tris[pf * 3 + 2];
      if (vi != t0 && vi != t1 && vi != t2 && !is_tri_excluded_gpu(vi, pf, excl_off, excl_tris, torn_faces)) {
        float3 bary;
        float3 cp = closest_point_tri(load3(pos, t0), load3(pos, t1), load3(pos, t2), pv, bary);
        float d2 = dot(pv - cp, pv - cp);
        if (d2 < broad_r2) insert_topk4(pf, d2, best_id, best_d2);
      }
      for (int a = 0; a < 4; ++a) {
        int nf = face_adj4[pf * 4 + a];
        if (nf >= 0 && nf < m.num_tris) {
          int n0 = tris[nf * 3 + 0], n1 = tris[nf * 3 + 1], n2 = tris[nf * 3 + 2];
          if (vi != n0 && vi != n1 && vi != n2 && !is_tri_excluded_gpu(vi, nf, excl_off, excl_tris, torn_faces)) {
            float3 bary;
            float3 cp = closest_point_tri(load3(pos, n0), load3(pos, n1), load3(pos, n2), pv, bary);
            float d2 = dot(pv - cp, pv - cp);
            if (d2 < broad_r2) insert_topk4(nf, d2, best_id, best_d2);
          }
        }
      }
    }
  }
  for (int s = 0; s < 8; ++s) {
    int nb = vert_graph8[vi * 8 + s];
    if (nb < 0) break;
    int nf = vt_knn_in[nb * 4 + 0];
    if (nf >= 0 && nf < m.num_tris) {
      int n0 = tris[nf * 3 + 0], n1 = tris[nf * 3 + 1], n2 = tris[nf * 3 + 2];
      if (vi != n0 && vi != n1 && vi != n2 && !is_tri_excluded_gpu(vi, nf, excl_off, excl_tris, torn_faces)) {
        float3 bary;
        float3 cp = closest_point_tri(load3(pos, n0), load3(pos, n1), load3(pos, n2), pv, bary);
        float d2 = dot(pv - cp, pv - cp);
        if (d2 < broad_r2) insert_topk4(nf, d2, best_id, best_d2);
      }
    }
  }

  if (rebuild != 0u) {
    for (int sb = 0; sb < m.num_superboxes; ++sb) {
      if (!box16_contains_pt(sb_boxes[sb], pv)) continue;
      int m0 = sb * 32, m1 = min(m.num_meshlets, m0 + 32);
      for (int mi = m0; mi < m1; ++mi) {
        if (!box16_contains_pt(ml_boxes[mi], pv)) continue;
        int off = ml_off[mi], cnt = ml_cnt[mi];
        for (int k = 0; k < cnt; ++k) {
          int fi = ml_tris[off + k];
          int t0 = tris[fi * 3 + 0], t1 = tris[fi * 3 + 1], t2 = tris[fi * 3 + 2];
          if (vi == t0 || vi == t1 || vi == t2) continue;
          if (is_tri_excluded_gpu(vi, fi, excl_off, excl_tris, torn_faces)) continue;
          float3 bary;
          float3 cp = closest_point_tri(load3(pos, t0), load3(pos, t1), load3(pos, t2), pv, bary);
          float d2 = dot(pv - cp, pv - cp);
          if (d2 < broad_r2) insert_topk4(fi, d2, best_id, best_d2);
        }
      }
    }
  }

  for (int s = 0; s < 4; ++s) {
    vt_knn_out[vi * 4 + s] = best_id[s];
    if (best_id[s] >= 0 && best_d2[s] < r2) {
      uint idx = atomic_fetch_add_explicit(&cfl_state[0], 1u, memory_order_relaxed);
      if (idx < uint(m.max_vt_pairs)) {
        vt_pairs[int(idx) * 2 + 0] = vi;
        vt_pairs[int(idx) * 2 + 1] = best_id[s];
      }
    }
  }
}

kernel void k_meshlet_ee_knn(
    constant MeshletUniforms &m [[buffer(0)]],
    const device float *pos [[buffer(1)]],
    const device int *edges [[buffer(2)]],
    const device int *ml_e_off [[buffer(3)]],
    const device int *ml_e_cnt [[buffer(4)]],
    const device int *ml_edges [[buffer(5)]],
    const device MeshletBox16 *ml_e_boxes [[buffer(6)]],
    const device MeshletBox16 *sb_e_boxes [[buffer(7)]],
    const device int *edge_adj8 [[buffer(8)]],
    const device int *ee_knn_in [[buffer(9)]],
    device int *ee_pairs [[buffer(10)]],
    device atomic_uint *cfl_state [[buffer(11)]],
    const device int *e_excl_off [[buffer(12)]],
    const device int *e_excl_edges [[buffer(13)]],
    device int *ee_knn_out [[buffer(14)]],
    const device uchar *edge_dead [[buffer(15)]],
    uint tid [[thread_position_in_grid]]) {
  int ei = int(tid);
  if (ei >= m.num_edges || m.num_edges <= 0) return;
  int a0 = edges[ei * 2 + 0], a1 = edges[ei * 2 + 1];
  float3 pa = load3(pos, a0), pb = load3(pos, a1);
  float broad_r2 = m.broad_r * m.broad_r;
  float r2 = m.radius * m.radius;
  uint rebuild = atomic_load_explicit(&cfl_state[2], memory_order_relaxed);

  int best_id[4] = {-1, -1, -1, -1};
  float best_d2[4] = {1e30f, 1e30f, 1e30f, 1e30f};

  for (int s = 0; s < 4; ++s) {
    int pe = ee_knn_in[ei * 4 + s];
    if (pe > ei && pe < m.num_edges) {
      int b0 = edges[pe * 2 + 0], b1 = edges[pe * 2 + 1];
      if (a0 != b0 && a0 != b1 && a1 != b0 && a1 != b1 && !is_edge_excluded_gpu(ei, pe, e_excl_off, e_excl_edges, edge_dead)) {
        float st_s = 0.0f, st_t = 0.0f;
        closest_edge_edge(pa, pb, load3(pos, b0), load3(pos, b1), st_s, st_t);
        float3 d = (pa + (pb - pa) * st_s) - (load3(pos, b0) + (load3(pos, b1) - load3(pos, b0)) * st_t);
        float d2 = dot(d, d);
        if (d2 < broad_r2) insert_topk4(pe, d2, best_id, best_d2);
      }
      for (int a = 0; a < 8; ++a) {
        int ne = edge_adj8[pe * 8 + a];
        if (ne > ei && ne < m.num_edges) {
          int b0 = edges[ne * 2 + 0], b1 = edges[ne * 2 + 1];
          if (a0 != b0 && a0 != b1 && a1 != b0 && a1 != b1 && !is_edge_excluded_gpu(ei, ne, e_excl_off, e_excl_edges, edge_dead)) {
            float st_s = 0.0f, st_t = 0.0f;
            closest_edge_edge(pa, pb, load3(pos, b0), load3(pos, b1), st_s, st_t);
            float3 d = (pa + (pb - pa) * st_s) - (load3(pos, b0) + (load3(pos, b1) - load3(pos, b0)) * st_t);
            float d2 = dot(d, d);
            if (d2 < broad_r2) insert_topk4(ne, d2, best_id, best_d2);
          }
        }
      }
    }
  }
  for (int a = 0; a < 8; ++a) {
    int nbe = edge_adj8[ei * 8 + a];
    if (nbe < 0) break;
    int ne = ee_knn_in[nbe * 4 + 0];
    if (ne > ei && ne < m.num_edges) {
      int b0 = edges[ne * 2 + 0], b1 = edges[ne * 2 + 1];
      if (a0 != b0 && a0 != b1 && a1 != b0 && a1 != b1 && !is_edge_excluded_gpu(ei, ne, e_excl_off, e_excl_edges, edge_dead)) {
        float st_s = 0.0f, st_t = 0.0f;
        closest_edge_edge(pa, pb, load3(pos, b0), load3(pos, b1), st_s, st_t);
        float3 d = (pa + (pb - pa) * st_s) - (load3(pos, b0) + (load3(pos, b1) - load3(pos, b0)) * st_t);
        float d2 = dot(d, d);
        if (d2 < broad_r2) insert_topk4(ne, d2, best_id, best_d2);
      }
    }
  }

  if (rebuild != 0u) {
    for (int sb = 0; sb < m.num_edge_superboxes; ++sb) {
      if (!box16_overlaps_seg(sb_e_boxes[sb], pa, pb)) continue;
      int m0 = sb * 32, m1 = min(m.num_edge_meshlets, m0 + 32);
      for (int mi = m0; mi < m1; ++mi) {
        if (!box16_overlaps_seg(ml_e_boxes[mi], pa, pb)) continue;
        int off = ml_e_off[mi], cnt = ml_e_cnt[mi];
        for (int k = 0; k < cnt; ++k) {
          int ej = ml_edges[off + k];
          if (ej <= ei) continue;
          int b0 = edges[ej * 2 + 0], b1 = edges[ej * 2 + 1];
          if (a0 == b0 || a0 == b1 || a1 == b0 || a1 == b1) continue;
          if (is_edge_excluded_gpu(ei, ej, e_excl_off, e_excl_edges, edge_dead)) continue;
          float st_s = 0.0f, st_t = 0.0f;
          closest_edge_edge(pa, pb, load3(pos, b0), load3(pos, b1), st_s, st_t);
          float3 d = (pa + (pb - pa) * st_s) - (load3(pos, b0) + (load3(pos, b1) - load3(pos, b0)) * st_t);
          float d2 = dot(d, d);
          if (d2 < broad_r2) insert_topk4(ej, d2, best_id, best_d2);
        }
      }
    }
  }

  for (int s = 0; s < 4; ++s) {
    ee_knn_out[ei * 4 + s] = best_id[s];
    if (best_id[s] > ei && best_d2[s] < r2) {
      uint idx = atomic_fetch_add_explicit(&cfl_state[1], 1u, memory_order_relaxed);
      if (idx < uint(m.max_ee_pairs)) {
        ee_pairs[int(idx) * 2 + 0] = ei;
        ee_pairs[int(idx) * 2 + 1] = best_id[s];
      }
    }
  }
}

kernel void k_meshlet_finalize(
    constant MeshletUniforms &m [[buffer(0)]],
    device atomic_uint *cfl_state [[buffer(1)]],
    device IndirectDispatchArgs *ind_vt [[buffer(2)]],
    device IndirectDispatchArgs *ind_ee [[buffer(3)]],
    uint tid [[thread_position_in_grid]]) {
  if (tid > 0) return;
  uint n_vt = min(atomic_load_explicit(&cfl_state[0], memory_order_relaxed), uint(m.max_vt_pairs));
  uint n_ee = min(atomic_load_explicit(&cfl_state[1], memory_order_relaxed), uint(m.max_ee_pairs));
  atomic_store_explicit(&cfl_state[0], n_vt, memory_order_relaxed);
  atomic_store_explicit(&cfl_state[1], n_ee, memory_order_relaxed);
  ind_vt[0] = {(n_vt + 63u) / 64u, 1u, 1u};
  ind_ee[0] = {(n_ee + 63u) / 64u, 1u, 1u};
  uint rebuilt = atomic_load_explicit(&cfl_state[2], memory_order_relaxed);
  uint age = atomic_load_explicit(&cfl_state[3], memory_order_relaxed);
  atomic_store_explicit(&cfl_state[3], (rebuilt != 0u) ? 1u : (age + 1u), memory_order_relaxed);
}

kernel void k_meshlet_snap_pos(
    constant MeshletUniforms &m [[buffer(0)]],
    const device float *pos [[buffer(1)]],
    device float *pos_snap [[buffer(2)]],
    const device atomic_uint *cfl_state [[buffer(3)]],
    uint tid [[thread_position_in_grid]]) {
  int i = int(tid);
  if (i >= m.num_verts) return;
  if (atomic_load_explicit(&cfl_state[2], memory_order_relaxed) != 0u) {
    store3(pos_snap, i, load3(pos, i));
  }
}

/* 13. Multi-layer degree-averaged Jacobi XPBD kernels (anisotropic per-edge compliance). */
struct MlConstraintUniforms {
  int32_t num_verts;
  int32_t num_constraints;
  float boost;
  float clamp_lo;
  float clamp_hi;
  float len_eps;
};

kernel void k_ml_zero_accum(
    constant MlConstraintUniforms &u [[buffer(0)]],
    device atomic_uint *dx_acc [[buffer(1)]],
    device atomic_uint *deg_acc [[buffer(2)]],
    uint tid [[thread_position_in_grid]]) {
  int i = int(tid);
  if (i >= u.num_verts) return;
  atomic_store_explicit(&dx_acc[i * 3 + 0], 0u, memory_order_relaxed);
  atomic_store_explicit(&dx_acc[i * 3 + 1], 0u, memory_order_relaxed);
  atomic_store_explicit(&dx_acc[i * 3 + 2], 0u, memory_order_relaxed);
  atomic_store_explicit(&deg_acc[i], 0u, memory_order_relaxed);
}

kernel void k_ml_dist_accum(
    constant MlConstraintUniforms &u [[buffer(0)]],
    const device float *x [[buffer(1)]],
    const device float *inv_mass [[buffer(2)]],
    const device int *pairs [[buffer(3)]],
    const device float *rest_len [[buffer(4)]],
    const device float *alpha_arr [[buffer(5)]],
    device float *lam [[buffer(6)]],
    device atomic_uint *dx_acc [[buffer(7)]],
    device atomic_uint *deg_acc [[buffer(8)]],
    uint tid [[thread_position_in_grid]]) {
  int ci = int(tid);
  if (ci >= u.num_constraints) return;
  int a = pairs[ci * 2 + 0];
  int b = pairs[ci * 2 + 1];
  float w0 = inv_mass[a];
  float w1 = inv_mass[b];
  float wsum = w0 + w1;
  if (wsum <= 1e-12f) return;
  float3 p0 = load3(x, a);
  float3 p1 = load3(x, b);
  float3 diff = p1 - p0;
  float dist = length(diff);
  if (dist <= u.len_eps) return;
  float rl = rest_len[ci];
  float target = rl;
  if (u.clamp_lo > 0.0f && u.clamp_hi > 0.0f && rl > u.len_eps) {
    float r = dist / rl;
    if (r >= u.clamp_lo && r <= u.clamp_hi) return;
    target = (r < u.clamp_lo) ? (rl * u.clamp_lo) : (rl * u.clamp_hi);
  }
  float c_val = dist - target;
  float al = alpha_arr[ci];
  float dl = (-c_val - al * lam[ci]) / max(wsum + al, 1e-12f);
  lam[ci] += dl;
  float3 corr = (diff / dist) * dl;
  if (w0 > 0.0f) {
    atomic_add_v3(dx_acc, a, corr * (-w0));
    atomic_fetch_add_explicit(&deg_acc[a], 1u, memory_order_relaxed);
  }
  if (w1 > 0.0f) {
    atomic_add_v3(dx_acc, b, corr * w1);
    atomic_fetch_add_explicit(&deg_acc[b], 1u, memory_order_relaxed);
  }
}

kernel void k_ml_dist_apply(
    constant MlConstraintUniforms &u [[buffer(0)]],
    device float *x [[buffer(1)]],
    const device atomic_uint *dx_acc [[buffer(2)]],
    const device atomic_uint *deg_acc [[buffer(3)]],
    uint tid [[thread_position_in_grid]]) {
  int i = int(tid);
  if (i >= u.num_verts) return;
  uint deg = atomic_load_explicit(&deg_acc[i], memory_order_relaxed);
  if (deg == 0u) return;
  float s = u.boost / float(deg);
  float3 dx = float3(
      as_type<float>(atomic_load_explicit(&dx_acc[i * 3 + 0], memory_order_relaxed)),
      as_type<float>(atomic_load_explicit(&dx_acc[i * 3 + 1], memory_order_relaxed)),
      as_type<float>(atomic_load_explicit(&dx_acc[i * 3 + 2], memory_order_relaxed)));
  float3 p = load3(x, i) + dx * s;
  store3(x, i, p);
}
)MSL";

} /* namespace angelo_def */
