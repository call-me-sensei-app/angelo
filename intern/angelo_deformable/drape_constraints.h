/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

#include "deformable_internal.h"

#include <functional>
#include <queue>
#include <unordered_map>

namespace angelo_def {

/* Shared CPU stage for both multilayer backends. The local XPBD sweeps handle seams,
 * contact-scale distortions and large folds. They only communicate tension a few edges
 * per step, so a finely tessellated hem can otherwise fall almost freely under gravity. */
class DrapeConstraints {
  struct Edge {
    int a, b;
    float rest, k;
    bool isotropic;
    Vec3 axis;
  };

  struct Hinge {
    int v[4];
    float c[4], alpha, denominator;
    Vec3 lambda;
  };

  std::vector<Edge> edges;
  std::vector<Hinge> hinges;
  std::vector<int> anchors;
  struct Tether {
    int root = -1;
    float length = 0;
  };
  std::vector<Tether> tethers;
  std::vector<float> weight, inertia, limit, precond;
  std::vector<Vec3> delta, residual, direction, product;

  static Vec3 read(const float *x, int i)
  {
    return {x[3 * i], x[3 * i + 1], x[3 * i + 2]};
  }

  static void add(float *x, int i, Vec3 v)
  {
    x[3 * i] += v.x;
    x[3 * i + 1] += v.y;
    x[3 * i + 2] += v.z;
  }

  void add_hinge(const float *x, int a, int b, int c, int d, float compliance)
  {
    if (c == d) {
      return;
    }
    const Vec3 e = read(x, b) - read(x, a);
    const float length = len3(e);
    if (length < 1e-6f) {
      return;
    }
    const Vec3 u = read(x, c) - read(x, a), v = read(x, d) - read(x, a);
    const float t = dot3(u, e) / len_sq3(e), s = dot3(v, e) / len_sq3(e);
    const Vec3 h = u - e * t, g = v - e * s;
    const float l = len3(h), r = len3(g);
    /* Keep turned hems and sharp construction creases. Ignore slivers. */
    if (std::min(l, r) < 0.05f * length || dot3(h, g) > -0.2f * l * r) {
      return;
    }
    /* Sum of the two unit co-normals, linearized in the undeformed metric.
     * Zero for an unfolded patch in any orientation. Integrated squared curvature
     * over the two incident triangle thirds gives 3 * edge / (height1 + height2). */
    Hinge f = {{a, b, c, d},
               {(t - 1) / l + (s - 1) / r, -t / l - s / r, 1 / l, 1 / r},
               compliance * (l + r) / (3 * length),
               0,
               {}};
    f.denominator = f.alpha;
    for (int j = 0; j < 4; ++j) {
      f.denominator += weight[f.v[j]] * f.c[j] * f.c[j];
    }
    if (f.denominator > f.alpha) {
      hinges.push_back(f);
    }
  }

  void build_layer(const AngeloDefMultilayerDesc &desc, const AngeloDefLayerDesc &ld, float dt2,
                   const float *bend_alpha)
  {
    const float *x = desc.init_pos;
    std::vector<float> area(ld.vert_count, 0.0f);
    for (int i = 0; i < ld.tri_count; ++i) {
      const int *tri = desc.tris + (ld.tri_offset + i) * 3;
      const Vec3 a = read(x, tri[0]);
      const float share = len3(cross3(read(x, tri[1]) - a, read(x, tri[2]) - a)) / 6;
      for (int j = 0; j < 3; ++j) {
        const int local = tri[j] - ld.vert_offset;
        if (local >= 0 && local < ld.vert_count) {
          area[local] += share;
        }
      }
    }
    /* Undo compute_vertex_masses' per-layer normalization. The diagonal of the
     * implicit step is m/dt², in the same N/m units as the tensile stiffness. */
    area.erase(std::remove_if(area.begin(), area.end(), [](float a) { return a <= 1e-10f; }),
               area.end());
    auto mid = area.begin() + area.size() / 2;
    std::nth_element(area.begin(), mid, area.end());
    const float scale = (area.empty() ? 1e-4f : *mid) / dt2;
    for (int i = ld.vert_offset; i < ld.vert_offset + ld.vert_count; ++i) {
      if (!desc.cloth_mask[i]) {
        continue;
      }
      if (desc.pin_weights[i] >= 0.9999f) {
        anchors.push_back(i);
      }
      else if (desc.inv_mass[i] > 0) {
        weight[i] = desc.inv_mass[i];
        inertia[i] = scale / weight[i];
      }
    }
    float max_edge_k = 1000.0f;
    for (int i = ld.edge_offset; i < ld.edge_offset + ld.edge_count; ++i) {
      const int a = desc.edges[2 * i], b = desc.edges[2 * i + 1];
      const float rest = desc.edge_rest_len[i];
      if (rest < 1e-6f || !desc.cloth_mask[a] || !desc.cloth_mask[b] || (!weight[a] && !weight[b]))
      {
        continue;
      }
      /* Bridge stores 0.012 / (directional tensile stiffness * dt²). */
      const float k = 0.012f / std::max(1e-6f, desc.edge_alpha[i] * dt2);
      max_edge_k = std::max(max_edge_k, k);
      edges.push_back({a, b, rest, k, false, {}});
      limit[a] = std::min(limit[a], rest * 0.4f);
      limit[b] = std::min(limit[b], rest * 0.4f);
    }
    /* Include pattern seams in PCG stretch & long-range tethers so panels pull closed globally.
     * Zero-rest-length seams use exact isotropic k*I_3 energy so coincident seams never lose
     * transverse resistance or split apart during stretch projection. */
    if (ld.seam_count > 0 && desc.seams && desc.seam_rest_len) {
      const float raw_k = 0.012f / std::max(1e-6f, ld.seam_alpha * dt2);
      const float k_seam = std::min(30000.0f, std::max(std::max(6000.0f, max_edge_k * 4.0f), raw_k));
      for (int i = ld.seam_offset; i < ld.seam_offset + ld.seam_count; ++i) {
        const int a = desc.seams[2 * i], b = desc.seams[2 * i + 1];
        if (!desc.cloth_mask[a] || !desc.cloth_mask[b] || (!weight[a] && !weight[b])) {
          continue;
        }
        const float rest = std::max(0.0f, desc.seam_rest_len[i]);
        edges.push_back({a, b, rest, k_seam, rest <= 1e-6f, {}});
        limit[a] = std::max(limit[a], 0.018f);
        limit[b] = std::max(limit[b], 0.018f);
      }
    }
    if (ld.bend_count == 0 || ld.bend_alpha <= 0) {
      return;
    }
    /* Bridge bend_alpha = 0.003 * 4 / (rigidity in µN m * dt²); honor per-bend alpha when provided. */
    const float compliance = scale * ld.bend_alpha * dt2 / 1.2e-8f;
    std::vector<float> vert_bend_ratio;
    if (bend_alpha && ld.bend_alpha > 1e-12f) {
      vert_bend_ratio.assign(ld.vert_count, 1.0f);
      for (int i = ld.bend_offset; i < ld.bend_offset + ld.bend_count; ++i) {
        const float ratio = std::max(0.01f, std::min(4.0f, bend_alpha[i] / ld.bend_alpha));
        const int ba = desc.bends[2 * i] - ld.vert_offset;
        const int bb = desc.bends[2 * i + 1] - ld.vert_offset;
        if (ba >= 0 && ba < ld.vert_count) vert_bend_ratio[ba] = std::min(vert_bend_ratio[ba], ratio);
        if (bb >= 0 && bb < ld.vert_count) vert_bend_ratio[bb] = std::min(vert_bend_ratio[bb], ratio);
      }
    }
    std::unordered_map<uint64_t, int> opposite;
    for (int i = 0; i < ld.tri_count; ++i) {
      const int *tri = desc.tris + (ld.tri_offset + i) * 3;
      for (int j = 0; j < 3; ++j) {
        const int a = tri[j], b = tri[(j + 1) % 3], c = tri[(j + 2) % 3];
        const uint64_t key = (uint64_t(std::min(a, b)) << 32) | uint32_t(std::max(a, b));
        auto p = opposite.emplace(key, c);
        if (!p.second && p.first->second >= 0) {
          float local_comp = compliance;
          if (!vert_bend_ratio.empty()) {
            const int la = a - ld.vert_offset, lb = b - ld.vert_offset;
            const float ra = (la >= 0 && la < ld.vert_count) ? vert_bend_ratio[la] : 1.0f;
            const float rb = (lb >= 0 && lb < ld.vert_count) ? vert_bend_ratio[lb] : 1.0f;
            local_comp *= 0.5f * (ra + rb);
          }
          add_hinge(x, a, b, c, p.first->second, local_comp);
          p.first->second = -1;
        }
      }
    }
  }

  /* Long range attachments (Kim et al., 2012). A finite number of local iterations cannot
   * transmit loads through arbitrarily long panels. Use the shortest rest-length path
   * along the fabric to the nearest full anchor
   * as a unilateral reach limit. Never tether across air gaps, slits or rigid trim. */
  void build_tethers(const AngeloDefMultilayerDesc &desc)
  {
    if (anchors.empty()) {
      return;
    }
    tethers.resize(weight.size());
    std::vector<std::vector<int>> graph(weight.size());
    for (int i = 0; i < int(edges.size()); ++i) {
      graph[edges[i].a].push_back(i);
      graph[edges[i].b].push_back(i);
    }
    using Entry = std::pair<float, int>;
    std::priority_queue<Entry, std::vector<Entry>, std::greater<Entry>> queue;
    for (int i : anchors) {
      tethers[i] = {i, 0};
      queue.emplace(0, i);
    }
    std::vector<float> load(weight.size());
    for (int l = 0; l < desc.num_layers; ++l) {
      const auto &ld = desc.layers[l];
      std::fill_n(load.begin() + ld.vert_offset,
                  ld.vert_count,
                  0.5f * std::abs(desc.gravity_z) * ld.area_density);
    }
    while (!queue.empty()) {
      const auto [distance, a] = queue.top();
      queue.pop();
      if (distance > tethers[a].length) {
        continue;
      }
      for (int idx : graph[a]) {
        const Edge &e = edges[idx];
        const int b = a == e.a ? e.b : e.a;
        /* Extension of a hanging strip under its own distributed weight. */
        const float reach = distance + e.rest * (1.0f + load[b] * (2 * distance + e.rest) / e.k);
        if (tethers[b].root < 0 || reach < tethers[b].length) {
          tethers[b] = {tethers[a].root, reach};
          queue.emplace(reach, b);
        }
      }
    }
  }

  void bend(Hinge &h, float *x)
  {
    const Vec3 origin = read(x, h.v[0]);
    Vec3 q = h.lambda * h.alpha;
    for (int j = 1; j < 4; ++j) {
      q = q + (read(x, h.v[j]) - origin) * h.c[j];
    }
    const Vec3 dl = q * (-1.0f / h.denominator);
    h.lambda = h.lambda + dl;
    for (int j = 0; j < 4; ++j) {
      add(x, h.v[j], dl * (weight[h.v[j]] * h.c[j]));
    }
  }

  /* Matrix-free preconditioned conjugate gradients on the linearized axial springs.
   * H = M/dt² + Jᵀ K J. Dirichlet rows stay fixed by a zero inverse diagonal. */
  void stretch(float *x)
  {
    const int n = int(weight.size());
    std::fill(delta.begin(), delta.end(), Vec3{});
    std::fill(residual.begin(), residual.end(), Vec3{});
    precond = inertia;
    for (Edge &e : edges) {
      const Vec3 d = read(x, e.b) - read(x, e.a);
      Vec3 f;
      if (e.isotropic) {
        f = d * e.k;
      } else {
        const float len = len3(d);
        e.axis = d * (1.0f / std::max(1e-7f, len));
        f = e.axis * (e.k * (len - e.rest));
      }
      residual[e.a] = residual[e.a] + f;
      residual[e.b] = residual[e.b] - f;
      precond[e.a] += e.k;
      precond[e.b] += e.k;
    }
    double rz = 0;
    for (int i = 0; i < n; ++i) {
      precond[i] = weight[i] > 0 ? 1.0f / precond[i] : 0;
      direction[i] = residual[i] * precond[i];
      rz += dot3(residual[i], direction[i]);
    }
    const double tolerance = std::max(1e-18, rz * 1e-7);
    for (int iter = 0; iter < 24 && rz > tolerance; ++iter) {
      double denom = 0;
      for (int i = 0; i < n; ++i) {
        product[i] = direction[i] * inertia[i];
        denom += dot3(direction[i], product[i]);
      }
      for (const Edge &e : edges) {
        if (e.isotropic) {
          const Vec3 dd = direction[e.b] - direction[e.a];
          const Vec3 df = dd * e.k;
          product[e.a] = product[e.a] - df;
          product[e.b] = product[e.b] + df;
          denom += e.k * len_sq3(dd);
        } else {
          const float length = dot3(e.axis, direction[e.b] - direction[e.a]);
          const Vec3 df = e.axis * (e.k * length);
          product[e.a] = product[e.a] - df;
          product[e.b] = product[e.b] + df;
          denom += e.k * length * length;
        }
      }
      if (!(denom > 0)) {
        break;
      }
      const float step = float(rz / denom);
      double next = 0;
      for (int i = 0; i < n; ++i) {
        delta[i] = delta[i] + direction[i] * step;
        residual[i] = residual[i] - product[i] * step;
        next += precond[i] * len_sq3(residual[i]);
      }
      const float beta = float(next / rz);
      for (int i = 0; i < n; ++i) {
        direction[i] = residual[i] * precond[i] + direction[i] * beta;
      }
      rz = next;
    }
    for (int i = 0; i < n; ++i) {
      /* Bound the linearization near collisions and severely distorted starting meshes. */
      const float d = len3(delta[i]);
      add(x, i, delta[i] * (d > limit[i] ? limit[i] / d : 1.0f));
    }
  }

 public:
  DrapeConstraints(const AngeloDefMultilayerDesc &desc, float dt2, const float *bend_alpha = nullptr)
  {
    const int n = desc.total_verts;
    weight.resize(n);
    inertia.resize(n);
    limit.resize(n, 0.006f);
    precond.resize(n);
    delta.resize(n);
    residual.resize(n);
    direction.resize(n);
    product.resize(n);
    for (int i = 0; i < desc.num_layers; ++i) {
      build_layer(desc, desc.layers[i], dt2, bend_alpha);
    }
    build_tethers(desc);
  }

  void project(float *x, const float *target)
  {
    for (int i : anchors) {
      std::copy_n(target + 3 * i, 3, x + 3 * i);
    }
    for (Hinge &h : hinges) {
      h.lambda = {};
    }
    /* Forward/backward sweeps reduce dependence on tessellation order. Accumulate
     * XPBD multipliers across the sweeps to retain physical compliance. */
    for (int pass = 0; pass < 4; ++pass) {
      for (Hinge &h : hinges) {
        bend(h, x);
      }
      for (auto i = hinges.rbegin(); i != hinges.rend(); ++i) {
        bend(*i, x);
      }
    }
    stretch(x);
    for (int i = 0; i < int(tethers.size()); ++i) {
      const Tether &t = tethers[i];
      if (t.root < 0 || !weight[i]) {
        continue;
      }
      const Vec3 offset = read(x, i) - read(target, t.root);
      const float d = len3(offset);
      if (d > t.length) {
        add(x, i, offset * ((t.length - d) / d));
      }
    }
  }
};

}  // namespace angelo_def
