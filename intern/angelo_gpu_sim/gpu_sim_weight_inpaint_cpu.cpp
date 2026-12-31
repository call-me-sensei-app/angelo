/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 * SPDX-License-Identifier: GPL-2.0-or-later
 *
 * v4.1.0 Cross-Platform Native C++17 Eigen Robust Skin Weight Inpainting Solver.
 * Implements positive-conductance harmonic weight inpainting (K_UU + Lambda) W_U = -K_UA W_A + Lambda W_hat
 * using single-factorization Eigen::SimplicialLDLT (AMD ordering + symmetric diagonal equilibration)
 * with parallel multi-column block solves across active bones, plus an optional equilibrated sparse PCG
 * fallback and fast clamped cotangent Laplacian assembly.
 */

#include "angelo_weight_inpaint_api.h"
#include "gpu_sim_parallel.hh"

#include <Eigen/Sparse>
#include <Eigen/SparseCholesky>

#include <algorithm>
#include <atomic>
#include <chrono>
#include <cmath>
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <limits>
#include <mutex>
#include <numeric>
#include <string>
#include <vector>

static_assert(sizeof(AngeloWeightInpaintInputV1) == 96,
              "AngeloWeightInpaintInputV1 ABI size mismatch");
static_assert(offsetof(AngeloWeightInpaintInputV1, edge_vertices) == 32,
              "AngeloWeightInpaintInputV1.edge_vertices offset mismatch");
static_assert(offsetof(AngeloWeightInpaintInputV1, output_weights) == 88,
              "AngeloWeightInpaintInputV1.output_weights offset mismatch");
static_assert(sizeof(AngeloWeightInpaintStatsV1) == 88,
              "AngeloWeightInpaintStatsV1 ABI size mismatch");
static_assert(offsetof(AngeloWeightInpaintStatsV1, matrix_nnz) == 24,
              "AngeloWeightInpaintStatsV1.matrix_nnz offset mismatch");
static_assert(offsetof(AngeloWeightInpaintStatsV1, used_pcg) == 80,
              "AngeloWeightInpaintStatsV1.used_pcg offset mismatch");

namespace {

using SparseMat = Eigen::SparseMatrix<double, Eigen::ColMajor, int64_t>;
using Triplet = Eigen::Triplet<double, int64_t>;
using SolverLDLT = Eigen::SimplicialLDLT<SparseMat, Eigen::Lower, Eigen::AMDOrdering<int64_t>>;

struct BudgetedLDLT : SolverLDLT {
  int64_t predicted_factor_nnz() const
  {
    /* Safe after analyzePattern() in both Debug and Release (matrixL() asserts m_factorizationIsOk). */
    return static_cast<int64_t>(this->m_matrix.nonZeros());
  }
};

constexpr int32_t kMaxVertices = 1000000;
constexpr int32_t kMaxEdges = 8000000;
constexpr int32_t kMaxBones = 4096;
constexpr int64_t kMaxFactorNnz = 80000000;
constexpr double kNegTolerance = -1e-4;
constexpr double kPartitionTolerance = 1e-4;
constexpr double kBackwardErrorTolerance = 1e-4;
constexpr double kMaxCotClamp = 1e4;

void write_error(char *buf, uint32_t cap, const char *msg)
{
  if (buf == nullptr || cap == 0u) {
    return;
  }
  if (msg == nullptr) {
    buf[0] = '\0';
    return;
  }
  std::snprintf(buf, static_cast<size_t>(cap), "%s", msg);
}

struct Dsu {
  std::vector<int32_t> parent;
  explicit Dsu(int32_t n) : parent(static_cast<size_t>(n))
  {
    std::iota(parent.begin(), parent.end(), 0);
  }
  int32_t find(int32_t x)
  {
    while (parent[x] != x) {
      parent[x] = parent[parent[x]];
      x = parent[x];
    }
    return x;
  }
  void unite(int32_t a, int32_t b)
  {
    a = find(a);
    b = find(b);
    if (a != b) {
      if (a < b) {
        parent[b] = a;
      }
      else {
        parent[a] = b;
      }
    }
  }
};

/* Rowwise scaled backward error max_i |(Ax - b)_i| / (|A||x| + |b|)_i (scale-invariant per component). */
double compute_rowwise_backward_error(const SparseMat &A_abs,
                                      const SparseMat &A,
                                      const Eigen::MatrixXd &X,
                                      const Eigen::MatrixXd &B)
{
  const Eigen::Index n = A.rows();
  const Eigen::Index ncols = B.cols();
  double max_err = 0.0;
  for (Eigen::Index c = 0; c < ncols; ++c) {
    const Eigen::VectorXd x = X.col(c);
    const Eigen::VectorXd b = B.col(c);
    const Eigen::VectorXd r = A * x - b;
    const Eigen::VectorXd denom = A_abs * x.cwiseAbs() + b.cwiseAbs();
    for (Eigen::Index i = 0; i < n; ++i) {
      const double ri = std::fabs(r[i]);
      const double di = denom[i];
      if (!std::isfinite(ri) || !std::isfinite(di)) {
        return std::numeric_limits<double>::infinity();
      }
      if (di > 0.0) {
        max_err = std::max(max_err, ri / di);
      }
      else if (ri > 0.0) {
        return std::numeric_limits<double>::infinity();
      }
    }
  }
  return max_err;
}

/* Equilibrated Conjugate Gradient on A_tilde = D^(-1/2) A D^(-1/2) (unit diagonal, component-scale invariant). */
bool solve_pcg_equilibrated_block(const SparseMat &A_tilde,
                                  const Eigen::VectorXd &inv_sqrt_d,
                                  const SparseMat &A,
                                  const SparseMat &A_abs,
                                  const Eigen::MatrixXd &B,
                                  Eigen::MatrixXd &X,
                                  int32_t max_iters,
                                  double rel_tol,
                                  double &out_max_res)
{
  const Eigen::Index n = A_tilde.rows();
  const Eigen::Index ncols = B.cols();
  X.setZero(n, ncols);
  if (n == 0 || ncols == 0) {
    out_max_res = 0.0;
    return true;
  }
  for (Eigen::Index c = 0; c < ncols; ++c) {
    const Eigen::VectorXd b_tilde = B.col(c).array() * inv_sqrt_d.array();
    const double b_inf = b_tilde.lpNorm<Eigen::Infinity>();
    if (!std::isfinite(b_inf)) {
      return false;
    }
    if (b_inf == 0.0) {
      X.col(c).setZero();
      continue;
    }
    Eigen::VectorXd x_t = Eigen::VectorXd::Zero(n);
    Eigen::VectorXd r = b_tilde;
    Eigen::VectorXd p = r;
    double rr = r.squaredNorm();
    const double tol_sq = std::pow(rel_tol, 2.0) * rr;
    auto col_bw_ok = [&]() -> bool {
      const Eigen::VectorXd x_cur = x_t.array() * inv_sqrt_d.array();
      const Eigen::VectorXd res = A * x_cur - B.col(c);
      const Eigen::VectorXd denom = A_abs * x_cur.cwiseAbs() + B.col(c).cwiseAbs();
      double err = 0.0;
      for (Eigen::Index i = 0; i < n; ++i) {
        const double ri = std::fabs(res(i));
        const double di = denom(i);
        if (!std::isfinite(ri) || !std::isfinite(di)) {
          return false;
        }
        if (di > 0.0) {
          err = std::max(err, ri / di);
        }
        else if (ri > 0.0) {
          return false;
        }
      }
      return err <= kBackwardErrorTolerance;
    };
    for (int32_t it = 0; it < max_iters; ++it) {
      if (rr <= tol_sq) {
        if (col_bw_ok()) {
          break;
        }
        r = b_tilde - A_tilde * x_t;
        p = r;
        rr = r.squaredNorm();
        if (!std::isfinite(rr) || rr == 0.0) {
          break;
        }
      }
      const Eigen::VectorXd Ap = A_tilde * p;
      const double pAp = p.dot(Ap);
      if (!std::isfinite(pAp) || pAp <= 0.0) {
        break;
      }
      const double alpha = rr / pAp;
      x_t.noalias() += alpha * p;
      r.noalias() -= alpha * Ap;
      const double rr_new = r.squaredNorm();
      if (!std::isfinite(rr_new)) {
        return false;
      }
      if (rr_new <= tol_sq) {
        if (col_bw_ok()) {
          break;
        }
        r = b_tilde - A_tilde * x_t;
        p = r;
        rr = r.squaredNorm();
        continue;
      }
      const double beta = rr_new / rr;
      p = r + beta * p;
      rr = rr_new;
    }
    X.col(c) = x_t.array() * inv_sqrt_d.array();
  }
  const double bw_err = compute_rowwise_backward_error(A_abs, A, X, B);
  if (!std::isfinite(bw_err) || bw_err > kBackwardErrorTolerance) {
    return false;
  }
  out_max_res = bw_err;
  return true;
}

}  // namespace

extern "C" {

ANGELO_GPUSIM_API int32_t angelo_weight_inpaint_v1(
    const AngeloWeightInpaintInputV1 *input,
    AngeloWeightInpaintStatsV1 *stats,
    char *error_buffer,
    uint32_t error_buffer_bytes)
{
  try {
    write_error(error_buffer, error_buffer_bytes, "");
    if (stats != nullptr) {
      if (stats->struct_bytes != sizeof(AngeloWeightInpaintStatsV1) ||
          stats->abi_version != ANGELO_WEIGHT_INPAINT_ABI_V1)
      {
        write_error(error_buffer, error_buffer_bytes, "Invalid stats struct size or ABI version");
        return ANGELO_WEIGHT_INPAINT_INVALID_ARGUMENT;
      }
      const uint32_t sb = stats->struct_bytes;
      const uint32_t av = stats->abi_version;
      std::memset(stats, 0, sizeof(*stats));
      stats->struct_bytes = sb;
      stats->abi_version = av;
    }

    if (input == nullptr || input->struct_bytes != sizeof(AngeloWeightInpaintInputV1) ||
        input->abi_version != ANGELO_WEIGHT_INPAINT_ABI_V1)
    {
      write_error(error_buffer, error_buffer_bytes, "Invalid input struct size or ABI version");
      return ANGELO_WEIGHT_INPAINT_INVALID_ARGUMENT;
    }

    const int32_t n = input->vertex_count;
    const int32_t m = input->edge_count;
    const int32_t nb = input->bone_count;
    const int32_t nnz_s = input->sample_nnz;

    if (n < 0 || n > kMaxVertices || m < 0 || m > kMaxEdges || nb < 0 || nb > kMaxBones ||
        nnz_s < 0)
    {
      write_error(error_buffer, error_buffer_bytes, "Input dimensions out of allowed bounds");
      return ANGELO_WEIGHT_INPAINT_INVALID_ARGUMENT;
    }
    if (n == 0 || nb == 0) {
      return ANGELO_WEIGHT_INPAINT_OK;
    }
    if (input->constraint_kind == nullptr || input->sample_offsets == nullptr ||
        input->output_weights == nullptr)
    {
      write_error(error_buffer, error_buffer_bytes, "Required input/output pointers are null");
      return ANGELO_WEIGHT_INPAINT_INVALID_ARGUMENT;
    }
    if (m > 0 && (input->edge_vertices == nullptr || input->edge_weights == nullptr)) {
      write_error(error_buffer, error_buffer_bytes, "Edge pointers are null with edge_count > 0");
      return ANGELO_WEIGHT_INPAINT_INVALID_ARGUMENT;
    }
    if (nnz_s > 0 && (input->sample_bones == nullptr || input->sample_weights == nullptr)) {
      write_error(error_buffer, error_buffer_bytes, "Sample CSR pointers are null");
      return ANGELO_WEIGHT_INPAINT_INVALID_ARGUMENT;
    }
    if (input->sample_offsets[0] != 0 || input->sample_offsets[n] != nnz_s) {
      write_error(error_buffer, error_buffer_bytes, "Invalid sample_offsets CSR bounds");
      return ANGELO_WEIGHT_INPAINT_INVALID_ARGUMENT;
    }

    /* Validate CSR rows, hard/soft constraints, and check anchor sums. */
    std::vector<int32_t> solve_id(static_cast<size_t>(n), -1);
    std::vector<int32_t> solve_verts;
    solve_verts.reserve(static_cast<size_t>(n));
    int32_t unknown_cnt = 0;
    int32_t soft_cnt = 0;

    for (int32_t i = 0; i < n; ++i) {
      const int32_t off0 = input->sample_offsets[i];
      const int32_t off1 = input->sample_offsets[i + 1];
      if (off0 < 0 || off1 < off0 || off1 > nnz_s) {
        write_error(error_buffer, error_buffer_bytes, "Non-monotone or out-of-range sample_offsets");
        return ANGELO_WEIGHT_INPAINT_INVALID_ARGUMENT;
      }
      const uint8_t kind = input->constraint_kind[i];
      if (kind > ANGELO_WEIGHT_SOFT_ANCHOR) {
        write_error(error_buffer, error_buffer_bytes, "Unknown constraint_kind value");
        return ANGELO_WEIGHT_INPAINT_INVALID_ARGUMENT;
      }
      if (kind == ANGELO_WEIGHT_HARD_ANCHOR || kind == ANGELO_WEIGHT_SOFT_ANCHOR) {
        double row_sum = 0.0;
        for (int32_t k = off0; k < off1; ++k) {
          const int32_t b = input->sample_bones[k];
          const double w = input->sample_weights[k];
          if (b < 0 || b >= nb || !std::isfinite(w) || w < 0.0) {
            write_error(error_buffer, error_buffer_bytes, "Invalid bone index or negative/nonfinite sample weight");
            return ANGELO_WEIGHT_INPAINT_INVALID_ARGUMENT;
          }
          row_sum += w;
        }
        if (!std::isfinite(row_sum) || row_sum <= 1e-12) {
          write_error(error_buffer, error_buffer_bytes, "Anchored vertex has zero or non-finite total sample weight");
          return ANGELO_WEIGHT_INPAINT_INVALID_ARGUMENT;
        }
      }
      if (kind == ANGELO_WEIGHT_SOFT_ANCHOR) {
        if (input->constraint_strength == nullptr ||
            !std::isfinite(input->constraint_strength[i]) ||
            input->constraint_strength[i] <= 0.0)
        {
          write_error(error_buffer, error_buffer_bytes, "Soft anchor requires positive finite constraint_strength");
          return ANGELO_WEIGHT_INPAINT_INVALID_ARGUMENT;
        }
        solve_id[i] = static_cast<int32_t>(solve_verts.size());
        solve_verts.push_back(i);
        ++soft_cnt;
      }
      else if (kind == ANGELO_WEIGHT_UNKNOWN) {
        solve_id[i] = static_cast<int32_t>(solve_verts.size());
        solve_verts.push_back(i);
        ++unknown_cnt;
      }
    }

    /* Validate edges & check connected component anchoring BEFORE assembling sparse matrix. */
    Dsu dsu(n);
    for (int32_t e = 0; e < m; ++e) {
      const int32_t u = input->edge_vertices[size_t(e) * 2u + 0u];
      const int32_t v = input->edge_vertices[size_t(e) * 2u + 1u];
      const double c = input->edge_weights[e];
      if (u < 0 || u >= n || v < 0 || v >= n || !std::isfinite(c) || c < 0.0) {
        write_error(error_buffer, error_buffer_bytes, "Invalid edge vertex index or negative/nonfinite conductance");
        return ANGELO_WEIGHT_INPAINT_INVALID_GRAPH;
      }
      if (u != v && c > 0.0) {
        dsu.unite(u, v);
      }
    }

    std::vector<uint8_t> comp_seen(static_cast<size_t>(n), 0u);
    std::vector<uint8_t> comp_anchored(static_cast<size_t>(n), 0u);
    for (int32_t i = 0; i < n; ++i) {
      const int32_t r = dsu.find(i);
      comp_seen[r] = 1u;
      if (input->constraint_kind[i] != ANGELO_WEIGHT_UNKNOWN) {
        comp_anchored[r] = 1u;
      }
    }
    int32_t comp_cnt = 0;
    int32_t unanchored_cnt = 0;
    for (int32_t i = 0; i < n; ++i) {
      if (comp_seen[i]) {
        ++comp_cnt;
        if (!comp_anchored[i]) {
          ++unanchored_cnt;
        }
      }
    }
    if (stats != nullptr) {
      stats->unknown_count = unknown_cnt;
      stats->soft_anchor_count = soft_cnt;
      stats->component_count = comp_cnt;
      stats->unanchored_component_count = unanchored_cnt;
    }
    if (unanchored_cnt > 0) {
      write_error(error_buffer, error_buffer_bytes, "One or more connected components have zero anchors");
      return ANGELO_WEIGHT_INPAINT_UNANCHORED_COMPONENT;
    }

    const int32_t ns = static_cast<int32_t>(solve_verts.size());

    /* Fast path: every vertex is a hard anchor. */
    if (ns == 0) {
      std::memset(input->output_weights, 0, size_t(n) * size_t(nb) * sizeof(double));
      double min_w = 1.0;
      double max_part_err = 0.0;
      for (int32_t i = 0; i < n; ++i) {
        const int32_t off0 = input->sample_offsets[i];
        const int32_t off1 = input->sample_offsets[i + 1];
        double s = 0.0;
        for (int32_t k = off0; k < off1; ++k) {
          s += input->sample_weights[k];
        }
        const double inv_s = 1.0 / s;
        double check_s = 0.0;
        for (int32_t k = off0; k < off1; ++k) {
          const int32_t b = input->sample_bones[k];
          const double w = std::max(0.0, input->sample_weights[k] * inv_s);
          input->output_weights[size_t(i) * size_t(nb) + size_t(b)] += w;
          check_s += w;
          min_w = std::min(min_w, w);
        }
        max_part_err = std::max(max_part_err, std::fabs(check_s - 1.0));
      }
      if (stats != nullptr) {
        stats->minimum_weight = min_w;
        stats->maximum_partition_error = max_part_err;
      }
      if (!std::isfinite(max_part_err) || max_part_err > kPartitionTolerance) {
        write_error(error_buffer, error_buffer_bytes, "All-hard partition-of-unity residual exceeded tolerance");
        return ANGELO_WEIGHT_INPAINT_NUMERICAL_VALIDATION_FAILED;
      }
      return ANGELO_WEIGHT_INPAINT_OK;
    }

    /* Assemble reduced SPD matrix A (ns x ns) and record hard-anchor boundary edges for RHS assembly. */
    struct HardEdge {
      int32_t s_row;
      int32_t anchor_v;
      double c;
    };
    std::vector<Triplet> triplets;
    triplets.reserve(size_t(ns) + size_t(m) * 2u);
    std::vector<double> diag(static_cast<size_t>(ns), 0.0);
    std::vector<HardEdge> hard_edges;
    hard_edges.reserve(size_t(m) / 4u + 16u);

    for (int32_t e = 0; e < m; ++e) {
      const int32_t u = input->edge_vertices[size_t(e) * 2u + 0u];
      const int32_t v = input->edge_vertices[size_t(e) * 2u + 1u];
      const double c = input->edge_weights[e];
      if (u == v || c <= 0.0) {
        continue;
      }
      const int32_t su = solve_id[u];
      const int32_t sv = solve_id[v];
      if (su >= 0 && sv >= 0) {
        diag[su] += c;
        diag[sv] += c;
        triplets.emplace_back(su, sv, -c);
        triplets.emplace_back(sv, su, -c);
      }
      else if (su >= 0 && sv < 0) {
        diag[su] += c;
        hard_edges.push_back({su, v, c});
      }
      else if (sv >= 0 && su < 0) {
        diag[sv] += c;
        hard_edges.push_back({sv, u, c});
      }
    }

    for (int32_t s = 0; s < ns; ++s) {
      const int32_t v = solve_verts[s];
      if (input->constraint_kind[v] == ANGELO_WEIGHT_SOFT_ANCHOR) {
        diag[s] += input->constraint_strength[v];
      }
    }

    /* Symmetric diagonal equilibration D^(-1/2) A D^(-1/2). */
    Eigen::VectorXd inv_sqrt_d(ns);
    for (int32_t s = 0; s < ns; ++s) {
      if (!std::isfinite(diag[s]) || diag[s] <= 0.0) {
        write_error(error_buffer, error_buffer_bytes, "Non-positive diagonal in reduced Laplacian");
        return ANGELO_WEIGHT_INPAINT_INVALID_GRAPH;
      }
      inv_sqrt_d[s] = 1.0 / std::sqrt(diag[s]);
      triplets.emplace_back(s, s, diag[s]);
    }

    SparseMat A(ns, ns);
    A.setFromTriplets(triplets.begin(), triplets.end());
    A.makeCompressed();

    SparseMat A_tilde = A;
    for (int32_t col = 0; col < A_tilde.outerSize(); ++col) {
      const double sc = inv_sqrt_d[col];
      for (SparseMat::InnerIterator it(A_tilde, col); it; ++it) {
        it.valueRef() *= inv_sqrt_d[it.row()] * sc;
      }
    }

    /* Precompute normalized row sums for anchored vertices so RHS assembly is exact. */
    std::vector<double> anchor_inv_sum(static_cast<size_t>(n), 0.0);
    for (int32_t i = 0; i < n; ++i) {
      if (input->constraint_kind[i] != ANGELO_WEIGHT_UNKNOWN) {
        double s = 0.0;
        for (int32_t k = input->sample_offsets[i]; k < input->sample_offsets[i + 1]; ++k) {
          s += input->sample_weights[k];
        }
        anchor_inv_sum[i] = 1.0 / s;
      }
    }

    /* Build |A| for scale-invariant rowwise backward-error checks on both LDLT and PCG. */
    SparseMat A_abs = A;
    for (int64_t k = 0; k < A_abs.nonZeros(); ++k) {
      A_abs.valuePtr()[k] = std::fabs(A_abs.valuePtr()[k]);
    }

    /* Factor ONCE with Eigen::SimplicialLDLT (unless FORCE_PCG). */
    const bool force_pcg = (input->flags & ANGELO_WEIGHT_INPAINT_FLAG_FORCE_PCG) != 0u;
    const bool allow_pcg = (input->flags & ANGELO_WEIGHT_INPAINT_FLAG_ALLOW_PCG_FALLBACK) != 0u;
    bool use_pcg = force_pcg;
    BudgetedLDLT solver;

    const auto t0 = std::chrono::steady_clock::now();
    if (!use_pcg && A_tilde.nonZeros() > (kMaxFactorNnz / 4)) {
      if (allow_pcg) {
        use_pcg = true;
      }
      else {
        write_error(error_buffer, error_buffer_bytes, "Input sparse matrix exceeded direct Cholesky memory budget");
        return ANGELO_WEIGHT_INPAINT_MEMORY_BUDGET_EXCEEDED;
      }
    }
    if (!use_pcg) {
      solver.analyzePattern(A_tilde);
      bool ok_factor = (solver.info() == Eigen::Success);
      if (ok_factor && solver.predicted_factor_nnz() > kMaxFactorNnz) {
        if (allow_pcg) {
          use_pcg = true;
        }
        else {
          write_error(error_buffer, error_buffer_bytes, "Sparse Cholesky fill-in exceeded memory budget");
          return ANGELO_WEIGHT_INPAINT_MEMORY_BUDGET_EXCEEDED;
        }
      }
      if (!use_pcg && ok_factor) {
        solver.factorize(A_tilde);
        ok_factor = (solver.info() == Eigen::Success);
      }
      if (!use_pcg && ok_factor) {
        const Eigen::VectorXd &Dvec = solver.vectorD();
        if (Dvec.size() != ns || !Dvec.allFinite() || Dvec.minCoeff() <= 1e-14) {
          ok_factor = false;
        }
      }
      if (!use_pcg && !ok_factor) {
        if (allow_pcg) {
          use_pcg = true;
        }
        else {
          write_error(error_buffer, error_buffer_bytes, "SimplicialLDLT factorization failed or non-positive pivot");
          return ANGELO_WEIGHT_INPAINT_FACTORIZATION_FAILED;
        }
      }
    }
    const auto t1 = std::chrono::steady_clock::now();

    /* Initialize output buffer (hard anchors copied directly; solved rows filled per block). */
    std::memset(input->output_weights, 0, size_t(n) * size_t(nb) * sizeof(double));
    for (int32_t i = 0; i < n; ++i) {
      if (input->constraint_kind[i] == ANGELO_WEIGHT_HARD_ANCHOR) {
        const double inv_s = anchor_inv_sum[i];
        for (int32_t k = input->sample_offsets[i]; k < input->sample_offsets[i + 1]; ++k) {
          const int32_t b = input->sample_bones[k];
          input->output_weights[size_t(i) * size_t(nb) + size_t(b)] += input->sample_weights[k] * inv_s;
        }
      }
    }

    constexpr uint64_t kMaxScratchBytes = 512ull * 1024ull * 1024ull;
    const uint64_t bytes_per_col = std::max<uint64_t>(1ull, uint64_t(ns)) * 4ull * sizeof(double);
    const int32_t req_blk = input->rhs_block_columns > 0u ? int32_t(input->rhs_block_columns) : 16;
    const int32_t budget_blk = int32_t(std::clamp<uint64_t>(
        kMaxScratchBytes / std::max<uint64_t>(1ull, bytes_per_col * 4ull), 1ull, 32ull));
    const int32_t blk_sz = std::max<int32_t>(1, std::min<int32_t>(budget_blk, req_blk));
    const int32_t num_blocks = (nb + blk_sz - 1) / blk_sz;
    const int32_t max_par_blocks = int32_t(
        std::max<uint64_t>(1ull, kMaxScratchBytes / std::max<uint64_t>(1ull, uint64_t(blk_sz) * bytes_per_col)));

    std::atomic<int32_t> failed_code{ANGELO_WEIGHT_INPAINT_OK};
    auto record_fail = [&](int32_t code) {
      int32_t expected = ANGELO_WEIGHT_INPAINT_OK;
      failed_code.compare_exchange_strong(expected, code, std::memory_order_relaxed);
    };
    std::mutex stat_mtx;
    double global_max_res = 0.0;
    double global_min_w = 1.0;

    auto solve_block_fn = [&](int32_t b0_idx, int32_t b1_idx) {
      for (int32_t blk = b0_idx; blk < b1_idx; ++blk) {
        if (failed_code.load(std::memory_order_relaxed) != ANGELO_WEIGHT_INPAINT_OK) {
          return;
        }
        const int32_t c0 = blk * blk_sz;
        const int32_t c1 = std::min<int32_t>(nb, c0 + blk_sz);
        const int32_t cols = c1 - c0;

        Eigen::MatrixXd B = Eigen::MatrixXd::Zero(ns, cols);
        for (const HardEdge &he : hard_edges) {
          const int32_t av = he.anchor_v;
          const double scale = he.c * anchor_inv_sum[av];
          for (int32_t k = input->sample_offsets[av]; k < input->sample_offsets[av + 1]; ++k) {
            const int32_t b = input->sample_bones[k];
            if (b >= c0 && b < c1) {
              B(he.s_row, b - c0) += scale * input->sample_weights[k];
            }
          }
        }
        for (int32_t s = 0; s < ns; ++s) {
          const int32_t v = solve_verts[s];
          if (input->constraint_kind[v] == ANGELO_WEIGHT_SOFT_ANCHOR) {
            const double scale = input->constraint_strength[v] * anchor_inv_sum[v];
            for (int32_t k = input->sample_offsets[v]; k < input->sample_offsets[v + 1]; ++k) {
              const int32_t b = input->sample_bones[k];
              if (b >= c0 && b < c1) {
                B(s, b - c0) += scale * input->sample_weights[k];
              }
            }
          }
        }

        Eigen::MatrixXd X(ns, cols);
        double blk_res = 0.0;
        if (!use_pcg) {
          Eigen::MatrixXd B_tilde = B;
          for (int32_t c = 0; c < cols; ++c) {
            B_tilde.col(c).array() *= inv_sqrt_d.array();
          }
          Eigen::MatrixXd X_tilde = solver.solve(B_tilde);
          if (solver.info() != Eigen::Success || !X_tilde.allFinite()) {
            record_fail(ANGELO_WEIGHT_INPAINT_SOLVE_FAILED);
            return;
          }
          for (int32_t c = 0; c < cols; ++c) {
            X.col(c) = X_tilde.col(c).array() * inv_sqrt_d.array();
          }
          blk_res = compute_rowwise_backward_error(A_abs, A, X, B);
          if (!std::isfinite(blk_res) || blk_res > kBackwardErrorTolerance) {
            record_fail(ANGELO_WEIGHT_INPAINT_NUMERICAL_VALIDATION_FAILED);
            return;
          }
        }
        else {
          if (!solve_pcg_equilibrated_block(A_tilde, inv_sqrt_d, A, A_abs, B, X, 6000, 1e-9, blk_res)) {
            record_fail(ANGELO_WEIGHT_INPAINT_SOLVE_FAILED);
            return;
          }
        }

        if (!X.allFinite() || !std::isfinite(blk_res)) {
          record_fail(ANGELO_WEIGHT_INPAINT_NONFINITE_RESULT);
          return;
        }
        const double blk_min = X.minCoeff();
        if (blk_min < kNegTolerance) {
          record_fail(ANGELO_WEIGHT_INPAINT_NUMERICAL_VALIDATION_FAILED);
          return;
        }

        for (int32_t s = 0; s < ns; ++s) {
          const int32_t v = solve_verts[s];
          double *dst = input->output_weights + size_t(v) * size_t(nb) + size_t(c0);
          for (int32_t c = 0; c < cols; ++c) {
            const double val = X(s, c);
            dst[c] = val < 0.0 ? 0.0 : val;
          }
        }

        std::lock_guard<std::mutex> lk(stat_mtx);
        global_max_res = std::max(global_max_res, blk_res);
        global_min_w = std::min(global_min_w, blk_min);
      }
    };

    if (max_par_blocks <= 1 || num_blocks <= 1) {
      solve_block_fn(0, num_blocks);
    }
    else {
      const int32_t grain = std::max<int32_t>(1, (num_blocks + max_par_blocks - 1) / max_par_blocks);
      angelo_gpu_sim::ThreadPool::instance().parallel_for(num_blocks, solve_block_fn, grain);
    }

    const int32_t rc = failed_code.load(std::memory_order_relaxed);
    if (rc != ANGELO_WEIGHT_INPAINT_OK) {
      write_error(error_buffer, error_buffer_bytes, "Linear solve or numerical validation failed");
      return rc;
    }

    /* Validate partition of unity across all vertices & gently normalize numerical roundoff. */
    double max_part_err = 0.0;
    for (int32_t i = 0; i < n; ++i) {
      double *row = input->output_weights + size_t(i) * size_t(nb);
      double rsum = 0.0;
      for (int32_t b = 0; b < nb; ++b) {
        rsum += row[b];
      }
      if (!std::isfinite(rsum) || rsum <= 1e-12) {
        write_error(error_buffer, error_buffer_bytes, "Solved weight row has zero or non-finite sum");
        return ANGELO_WEIGHT_INPAINT_NUMERICAL_VALIDATION_FAILED;
      }
      max_part_err = std::max(max_part_err, std::fabs(rsum - 1.0));
      const double inv = 1.0 / rsum;
      for (int32_t b = 0; b < nb; ++b) {
        row[b] *= inv;
      }
    }

    const auto t2 = std::chrono::steady_clock::now();
    if (stats != nullptr) {
      stats->matrix_nnz = static_cast<uint64_t>(A.nonZeros());
      stats->factor_nnz = use_pcg
                              ? 0u
                              : static_cast<uint64_t>(solver.matrixL().nestedExpression().nonZeros());
      stats->maximum_residual = global_max_res;
      stats->minimum_weight = global_min_w;
      stats->maximum_partition_error = max_part_err;
      stats->factor_ms = std::chrono::duration<double, std::milli>(t1 - t0).count();
      stats->solve_ms = std::chrono::duration<double, std::milli>(t2 - t1).count();
      stats->used_pcg = use_pcg ? 1 : 0;
    }
    if (max_part_err > kPartitionTolerance) {
      write_error(error_buffer, error_buffer_bytes, "Partition-of-unity residual exceeded tolerance");
      return ANGELO_WEIGHT_INPAINT_NUMERICAL_VALIDATION_FAILED;
    }
    return ANGELO_WEIGHT_INPAINT_OK;
  }
  catch (const std::bad_alloc &) {
    write_error(error_buffer, error_buffer_bytes, "Out of memory during sparse harmonic factorization");
    return ANGELO_WEIGHT_INPAINT_MEMORY_BUDGET_EXCEEDED;
  }
  catch (...) {
    write_error(error_buffer, error_buffer_bytes, "Unexpected native exception in weight inpainting");
    return ANGELO_WEIGHT_INPAINT_SOLVE_FAILED;
  }
}

ANGELO_GPUSIM_API int32_t angelo_weight_cotangent_graph_v1(
    int32_t vertex_count,
    const double *vertices_xyz,
    int32_t tri_count,
    const int32_t *tris_ijk,
    int32_t edge_capacity,
    int32_t *out_edge_count,
    int32_t *out_edge_vertices,
    double *out_edge_weights,
    double *out_vertex_mass)
{
  try {
    if (out_edge_count == nullptr || vertex_count < 0 || vertex_count > kMaxVertices ||
        tri_count < 0 || tri_count > kMaxEdges)
    {
      return ANGELO_WEIGHT_INPAINT_INVALID_ARGUMENT;
    }
    if (vertex_count == 0 || tri_count == 0) {
      *out_edge_count = 0;
      if (out_vertex_mass != nullptr && vertex_count > 0) {
        std::memset(out_vertex_mass, 0, size_t(vertex_count) * sizeof(double));
      }
      return ANGELO_WEIGHT_INPAINT_OK;
    }
    if (vertices_xyz == nullptr || tris_ijk == nullptr) {
      return ANGELO_WEIGHT_INPAINT_INVALID_ARGUMENT;
    }

    /* Validate finiteness and compute bounding-box scale for degenerate-area threshold. */
    double min_xyz[3] = {vertices_xyz[0], vertices_xyz[1], vertices_xyz[2]};
    double max_xyz[3] = {vertices_xyz[0], vertices_xyz[1], vertices_xyz[2]};
    for (int32_t i = 0; i < vertex_count; ++i) {
      for (int k = 0; k < 3; ++k) {
        const double c = vertices_xyz[size_t(i) * 3u + size_t(k)];
        if (!std::isfinite(c)) {
          return ANGELO_WEIGHT_INPAINT_INVALID_ARGUMENT;
        }
        min_xyz[k] = std::min(min_xyz[k], c);
        max_xyz[k] = std::max(max_xyz[k], c);
      }
    }
    const double dx = max_xyz[0] - min_xyz[0];
    const double dy = max_xyz[1] - min_xyz[1];
    const double dz = max_xyz[2] - min_xyz[2];
    const double diag = std::max(std::sqrt(dx * dx + dy * dy + dz * dz), 1e-6);
    const double eps_area2 = 1e-14 * diag * diag;

    struct EdgeAccum {
      uint64_t key;
      double cot_sum;
      uint8_t valid_tri;
    };
    std::vector<EdgeAccum> raw;
    raw.reserve(size_t(tri_count) * 3u);
    std::vector<double> mass(static_cast<size_t>(vertex_count), 0.0);

    auto pack_key = [](int32_t a, int32_t b) -> uint64_t {
      const uint32_t lo = static_cast<uint32_t>(a < b ? a : b);
      const uint32_t hi = static_cast<uint32_t>(a < b ? b : a);
      return (uint64_t(lo) << 32u) | uint64_t(hi);
    };

    for (int32_t t = 0; t < tri_count; ++t) {
      const int32_t i0 = tris_ijk[size_t(t) * 3u + 0u];
      const int32_t i1 = tris_ijk[size_t(t) * 3u + 1u];
      const int32_t i2 = tris_ijk[size_t(t) * 3u + 2u];
      if (i0 < 0 || i0 >= vertex_count || i1 < 0 || i1 >= vertex_count ||
          i2 < 0 || i2 >= vertex_count)
      {
        return ANGELO_WEIGHT_INPAINT_INVALID_GRAPH;
      }
      if (i0 == i1 || i1 == i2 || i2 == i0) {
        continue;
      }
      const double *p0 = vertices_xyz + size_t(i0) * 3u;
      const double *p1 = vertices_xyz + size_t(i1) * 3u;
      const double *p2 = vertices_xyz + size_t(i2) * 3u;
      const double e01[3] = {p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]};
      const double e02[3] = {p2[0] - p0[0], p2[1] - p0[1], p2[2] - p0[2]};
      const double e12[3] = {p2[0] - p1[0], p2[1] - p1[1], p2[2] - p1[2]};

      const double cx = e01[1] * e02[2] - e01[2] * e02[1];
      const double cy = e01[2] * e02[0] - e01[0] * e02[2];
      const double cz = e01[0] * e02[1] - e01[1] * e02[0];
      const double dbl_area = std::sqrt(cx * cx + cy * cy + cz * cz);
      if (dbl_area <= eps_area2) {
        /* Skip collinear/degenerate faces so collapsed triangles never become artificial diffusion bridges. */
        continue;
      }
      const double tri_mass = dbl_area / 6.0;
      mass[i0] += tri_mass;
      mass[i1] += tri_mass;
      mass[i2] += tri_mass;

      const double dot0 = e01[0] * e02[0] + e01[1] * e02[1] + e01[2] * e02[2];
      const double dot1 = -(e01[0] * e12[0] + e01[1] * e12[1] + e01[2] * e12[2]);
      const double dot2 = e02[0] * e12[0] + e02[1] * e12[1] + e02[2] * e12[2];

      const double inv2a = 0.5 / dbl_area;
      const double c12 = dot0 * inv2a;
      const double c20 = dot1 * inv2a;
      const double c01 = dot2 * inv2a;
      if (!std::isfinite(c12) || !std::isfinite(c20) || !std::isfinite(c01)) {
        return ANGELO_WEIGHT_INPAINT_NONFINITE_RESULT;
      }

      raw.push_back({pack_key(i1, i2), c12, 1u});
      raw.push_back({pack_key(i2, i0), c20, 1u});
      raw.push_back({pack_key(i0, i1), c01, 1u});
    }

    std::stable_sort(raw.begin(), raw.end(), [](const EdgeAccum &a, const EdgeAccum &b) {
      return a.key < b.key;
    });

    /* Collapse duplicates deterministically, then clamp accumulated conductance >= 0. */
    std::vector<uint64_t> uniq_keys;
    std::vector<double> uniq_vals;
    uniq_keys.reserve(raw.size() / 2u + 1u);
    uniq_vals.reserve(raw.size() / 2u + 1u);
    std::vector<double> pos_vals;
    pos_vals.reserve(raw.size() / 2u + 1u);

    size_t idx = 0;
    while (idx < raw.size()) {
      const uint64_t k = raw[idx].key;
      double s = raw[idx].cot_sum;
      ++idx;
      while (idx < raw.size() && raw[idx].key == k) {
        s += raw[idx].cot_sum;
        ++idx;
      }
      const double clamped = std::max(0.0, std::min(kMaxCotClamp, s));
      uniq_keys.push_back(k);
      uniq_vals.push_back(clamped);
      if (clamped > 1e-12) {
        pos_vals.push_back(clamped);
      }
    }

    /* Preserve topological connectivity on obtuse edges that clamped to 0 via tiny positive floor. */
    double eps_floor = 1e-4;
    if (!pos_vals.empty()) {
      const size_t mid = pos_vals.size() / 2u;
      std::nth_element(pos_vals.begin(), pos_vals.begin() + mid, pos_vals.end());
      eps_floor = std::max(1e-7, 1e-3 * pos_vals[mid]);
    }
    for (double &w : uniq_vals) {
      if (w < eps_floor) {
        w = eps_floor;
      }
    }

    const int32_t ne = static_cast<int32_t>(uniq_keys.size());
    *out_edge_count = ne;
    if (out_vertex_mass != nullptr) {
      std::memcpy(out_vertex_mass, mass.data(), size_t(vertex_count) * sizeof(double));
    }
    if (out_edge_vertices == nullptr || out_edge_weights == nullptr) {
      return ANGELO_WEIGHT_INPAINT_OK;
    }
    if (edge_capacity < ne) {
      return ANGELO_WEIGHT_INPAINT_INVALID_ARGUMENT;
    }
    for (int32_t e = 0; e < ne; ++e) {
      out_edge_vertices[size_t(e) * 2u + 0u] = static_cast<int32_t>(uniq_keys[e] >> 32u);
      out_edge_vertices[size_t(e) * 2u + 1u] = static_cast<int32_t>(uniq_keys[e] & 0xFFFFFFFFu);
      out_edge_weights[e] = uniq_vals[e];
    }
    return ANGELO_WEIGHT_INPAINT_OK;
  }
  catch (...) {
    return ANGELO_WEIGHT_INPAINT_SOLVE_FAILED;
  }
}

}  // extern "C"
