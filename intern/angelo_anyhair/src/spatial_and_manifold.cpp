#include "groom_internal.hpp"

#include <algorithm>
#include <bit>
#include <chrono>
#include <ostream>
#include <cmath>
#include <exception>
#include <limits>
#include <mutex>
#include <numeric>
#include <numbers>
#include <thread>
#include <tuple>
#include <unordered_set>
#ifdef MTG_USE_TBB
#include <oneapi/tbb/parallel_for.h>
#include <oneapi/tbb/task_arena.h>
#endif
#if defined(__SSE2__) || defined(_M_X64) || defined(_M_AMD64)
#include <xmmintrin.h>
#define MTG_HAS_SSE2 1
#elif defined(__aarch64__) || defined(_M_ARM64)
#include <arm_neon.h>
#define MTG_HAS_NEON 1
#endif

namespace mtg {
// The callback owns disjoint index ranges. Exceptions on workers are rethrown on
// the calling thread, including when only part of a thread team can be started.
namespace group1 {
using RangeFn = void (*)(void *, std::size_t, std::size_t);
void ranges(std::size_t n, std::size_t grain, unsigned requested, void *context, RangeFn run) {
    if (!n)
        return;
#if defined(__EMSCRIPTEN__) && !defined(__EMSCRIPTEN_PTHREADS__)
    (void)grain;
    (void)requested;
    run(context, 0, n);
    return;
#elif defined(MTG_USE_TBB)
    const auto budget = requested ? requested : std::max(1u, std::thread::hardware_concurrency());
    const auto teams = std::min<std::size_t>({budget, (n + grain - 1) / grain, 64});
    if (teams == 1) {
        run(context, 0, n);
        return;
    }
    const std::size_t step = std::max<std::size_t>(1, grain);
    oneapi::tbb::task_arena arena(static_cast<int>(budget));
    arena.execute([&] {
        oneapi::tbb::parallel_for(
            oneapi::tbb::blocked_range<std::size_t>(0, n, step),
            [&](const oneapi::tbb::blocked_range<std::size_t> &r) {
                run(context, r.begin(), r.end());
            });
    });
#else
    const auto budget = requested ? requested : std::max(1u, std::thread::hardware_concurrency());
    const auto teams = std::min<std::size_t>({budget, (n + grain - 1) / grain, 64});
    if (teams == 1) {
        run(context, 0, n);
        return;
    }
    std::mutex mutex;
    std::exception_ptr error;
    auto slice = [&](std::size_t t) {
        try {
            run(context, t * n / teams, (t + 1) * n / teams);
        } catch (...) {
            std::lock_guard guard(mutex);
            if (!error)
                error = std::current_exception();
        }
    };
    {
        // Modified by Hyperbond Studio Pte. Ltd. (2026, Apache-2.0): portable RAII thread join.
        struct JoinGuard {
            std::vector<std::thread> threads;
            ~JoinGuard() {
                for (auto &th : threads) {
                    if (th.joinable())
                        th.join();
                }
            }
        } guard;
        guard.threads.reserve(teams - 1);
        for (std::size_t t = 1; t < teams; ++t)
            guard.threads.emplace_back(slice, t);
        slice(0);
    }
    if (error)
        std::rethrow_exception(error);
#endif
}
} // namespace group1
namespace {
template <class F> void parallel(std::size_t n, unsigned threads, F fn, std::size_t grain = 4096) {
    group1::ranges(n, grain, threads, &fn, [](void *ctx, std::size_t a, std::size_t b) {
        for (; a < b; ++a)
            (*static_cast<F *>(ctx))(a);
    });
}
constexpr float inf = std::numeric_limits<float>::infinity();
constexpr float pi = std::numbers::pi_v<float>;
constexpr Vec3f mid_bary{1.f / 3, 1.f / 3, 1.f / 3};
Vec3f operator+(Vec3f a, Vec3f b) {
    return {a.x + b.x, a.y + b.y, a.z + b.z};
}
Vec3f operator-(Vec3f a, Vec3f b) {
    return {a.x - b.x, a.y - b.y, a.z - b.z};
}
Vec3f operator*(Vec3f a, float s) {
    return {a.x * s, a.y * s, a.z * s};
}
float dot(Vec3f a, Vec3f b) {
    return a.x * b.x + a.y * b.y + a.z * b.z;
}
Vec3f cross(Vec3f a, Vec3f b) {
    return {a.y * b.z - a.z * b.y, a.z * b.x - a.x * b.z, a.x * b.y - a.y * b.x};
}
float length(Vec3f a) {
    return std::sqrt(dot(a, a));
}
Vec3f unit(Vec3f a) {
    const float d = length(a);
    return d > 0 ? a * (1 / d) : Vec3f{};
}
float axis(Vec3f a, int k) {
    return k == 0 ? a.x : (k == 1 ? a.y : a.z);
}
float saturate(float x) {
    return std::clamp(x, 0.f, 1.f);
}
Aabb empty_box() {
    return {{inf, inf, inf}, {-inf, -inf, -inf}};
}
void include(Aabb &b, Vec3f v) {
    b.min = {std::min(b.min.x, v.x), std::min(b.min.y, v.y), std::min(b.min.z, v.z)};
    b.max = {std::max(b.max.x, v.x), std::max(b.max.y, v.y), std::max(b.max.z, v.z)};
}
void include(Aabb &b, const Aabb &rhs) {
    if (rhs.min.x <= rhs.max.x) {
        include(b, rhs.min);
        include(b, rhs.max);
    }
}
float area(const Aabb &b) {
    if (b.min.x > b.max.x)
        return 0;
    const auto d = b.max - b.min;
    return d.x * d.y + d.x * d.z + d.y * d.z;
}
#ifdef MTG_HAS_NEON
inline float32x4_t neon_xyz(Vec3f v) noexcept {
    const float lanes[4]{v.x, v.y, v.z, 0.f};
    return vld1q_f32(lanes);
}
inline float32x4_t neon_box_gap(float32x4_t lo, float32x4_t hi, float32x4_t p) noexcept {
    return vmaxq_f32(vmaxq_f32(vsubq_f32(lo, p), vsubq_f32(p, hi)), vdupq_n_f32(0.f));
}
inline int neon_lane_mask(uint32x4_t comparisons) noexcept {
    const std::uint32_t bits[4]{1u, 2u, 4u, 8u};
    return static_cast<int>(vaddvq_u32(vandq_u32(comparisons, vld1q_u32(bits))));
}
inline uint32x4_t neon_nonempty_lanes(const Bvh4Node &n) noexcept {
    return vmvnq_u32(vceqq_u32(vld1q_u32(n.child), vdupq_n_u32(~0u)));
}
#endif

inline float box_distance2(const Aabb &b, Vec3f p) noexcept {
#ifdef __clang__
#pragma clang fp contract(off)
#endif
#ifdef MTG_HAS_SSE2
    const __m128 vp = _mm_set_ps(0.f, p.z, p.y, p.x);
    const __m128 vmin = _mm_set_ps(0.f, b.min.z, b.min.y, b.min.x);
    const __m128 vmax = _mm_set_ps(0.f, b.max.z, b.max.y, b.max.x);
    const __m128 clamped = _mm_min_ps(_mm_max_ps(vp, vmin), vmax);
    const __m128 diff = _mm_sub_ps(vp, clamped);
    const __m128 sq = _mm_mul_ps(diff, diff);
    alignas(16) float out[4];
    _mm_store_ps(out, sq);
    return out[0] + out[1] + out[2];
#elif defined(MTG_HAS_NEON)
    const float32x4_t d = neon_box_gap(neon_xyz(b.min), neon_xyz(b.max), neon_xyz(p));
    const float32x4_t sq = vmulq_f32(d, d);
    return vgetq_lane_f32(sq, 0) + vgetq_lane_f32(sq, 1) + vgetq_lane_f32(sq, 2);
#else
    const Vec3f v{std::max({b.min.x - p.x, p.x - b.max.x, 0.f}),
                  std::max({b.min.y - p.y, p.y - b.max.y, 0.f}),
                  std::max({b.min.z - p.z, p.z - b.max.z, 0.f})};
    return v.x * v.x + v.y * v.y + v.z * v.z;
#endif
}
Vec3f position(const CanonicalMesh &m, FaceId f, Vec3f w = mid_bary) {
    const auto &t = m.triangles[f];
    return m.vertices[t[0]] * w.x + m.vertices[t[1]] * w.y + m.vertices[t[2]] * w.z;
}
Vec3f face_cross(const CanonicalMesh &m, FaceId f) {
    const auto &t = m.triangles[f];
    return cross(m.vertices[t[1]] - m.vertices[t[0]], m.vertices[t[2]] - m.vertices[t[0]]);
}
struct Primitive {
    Aabb bounds;
    Vec3f center;
    FaceId face;
};
struct SplitWork {
    unsigned node, begin, end;
};
struct Bin {
    Aabb bounds = empty_box();
    unsigned count{};
};

// Breadth-first construction keeps siblings adjacent and lets each worker
// partition an independent range. Limits on skew and depth bound query stacks.
void build_bvh4(TriangleBvh &tree) {
    tree.nodes4.clear();
    if (tree.nodes.empty()) {
        tree.root_bounds = empty_box();
        return;
    }
    tree.root_bounds = tree.nodes[0].bounds;
    constexpr std::uint32_t empty_slot = ~0u;
    const auto init_empty = [&](Bvh4Node &out) {
        for (int k = 0; k < 4; ++k) {
            out.min_x[k] = inf;
            out.min_y[k] = inf;
            out.min_z[k] = inf;
            out.max_x[k] = -inf;
            out.max_y[k] = -inf;
            out.max_z[k] = -inf;
            out.child[k] = empty_slot;
            out.count[k] = 0;
        }
    };
    if (tree.nodes[0].count) {
        tree.nodes4.resize(1);
        init_empty(tree.nodes4[0]);
        const auto &r = tree.nodes[0];
        tree.nodes4[0].min_x[0] = r.bounds.min.x;
        tree.nodes4[0].min_y[0] = r.bounds.min.y;
        tree.nodes4[0].min_z[0] = r.bounds.min.z;
        tree.nodes4[0].max_x[0] = r.bounds.max.x;
        tree.nodes4[0].max_y[0] = r.bounds.max.y;
        tree.nodes4[0].max_z[0] = r.bounds.max.z;
        tree.nodes4[0].child[0] = r.first;
        tree.nodes4[0].count[0] = r.count;
        return;
    }
    tree.nodes4.reserve(tree.nodes.size() / 2 + 16);
    tree.nodes4.emplace_back();
    struct Work {
        std::uint32_t dst;
        std::uint32_t src;
    };
    std::vector<Work> stack;
    stack.reserve(128);
    stack.push_back({0u, 0u});
    while (!stack.empty()) {
        const auto [dst, src] = stack.back();
        stack.pop_back();
        std::array<std::uint32_t, 4> kids{};
        int count = 2;
        kids[0] = tree.nodes[src].first;
        kids[1] = tree.nodes[src].first + 1;
        while (count < 4) {
            int best = -1;
            float best_area = -1.f;
            for (int k = 0; k < count; ++k) {
                const auto &bn = tree.nodes[kids[k]];
                if (bn.count)
                    continue;
                const float a = area(bn.bounds);
                if (a > best_area) {
                    best_area = a;
                    best = k;
                }
            }
            if (best < 0)
                break;
            const auto left = tree.nodes[kids[best]].first;
            kids[best] = left;
            kids[count++] = left + 1;
        }
        Bvh4Node out;
        init_empty(out);
        for (int k = 0; k < count; ++k) {
            const auto bn_idx = kids[k];
            const auto &bn = tree.nodes[bn_idx];
            out.min_x[k] = bn.bounds.min.x;
            out.min_y[k] = bn.bounds.min.y;
            out.min_z[k] = bn.bounds.min.z;
            out.max_x[k] = bn.bounds.max.x;
            out.max_y[k] = bn.bounds.max.y;
            out.max_z[k] = bn.bounds.max.z;
            if (bn.count) {
                out.child[k] = bn.first;
                out.count[k] = bn.count;
            } else {
                const auto next_dst = static_cast<std::uint32_t>(tree.nodes4.size());
                tree.nodes4.emplace_back();
                out.child[k] = next_dst;
                out.count[k] = 0;
                stack.push_back({next_dst, bn_idx});
            }
        }
        tree.nodes4[dst] = out;
    }
}

TriangleBvh make_bvh(const CanonicalMesh &m, std::span<const FaceId> faces, unsigned threads, bool with_bvh4 = true) {
    TriangleBvh tree;
    if (faces.empty())
        return tree;
    std::vector<Primitive> p(faces.size());
    parallel(p.size(), threads, [&](std::size_t i) {
        auto &q = p[i];
        q.face = faces[i];
        q.bounds = empty_box();
        for (auto v : m.triangles[q.face])
            include(q.bounds, m.vertices[v]);
        q.center = (q.bounds.min + q.bounds.max) * .5f;
    });
    tree.nodes.resize(1);
    std::vector<SplitWork> level{{0, 0, static_cast<unsigned>(p.size())}};
    for (unsigned depth = 0; !level.empty(); ++depth) {
        std::vector<unsigned> split(level.size());
        parallel(
            level.size(), threads,
            [&](std::size_t i) {
                const auto [node, begin, end] = level[i];
                const unsigned count = end - begin;
                Aabb box = empty_box(), centers = empty_box();
                for (unsigned j = begin; j < end; ++j) {
                    include(box, p[j].bounds);
                    include(centers, p[j].center);
                }
                tree.nodes[node] = {box, begin, count};
                if (count <= 6 || depth >= 56)
                    return;
                const auto ext = centers.max - centers.min;
                const int k = ext.x >= ext.y && ext.x >= ext.z ? 0 : (ext.y >= ext.z ? 1 : 2);
                const float lo = axis(centers.min, k), span = axis(ext, k);
                constexpr int bins = 12;
                auto bin = [&](const Primitive &q) {
                    return std::clamp(static_cast<int>(((axis(q.center, k) - lo) / span) * bins), 0,
                                      bins - 1);
                };
                unsigned pivot = begin;
                if (span > 1e-15f) {
                    std::array<Bin, bins> hist;
                    for (unsigned j = begin; j < end; ++j) {
                        auto &b = hist[bin(p[j])];
                        ++b.count;
                        include(b.bounds, p[j].bounds);
                    }
                    std::array<float, bins> cost{};
                    Aabb right = empty_box();
                    unsigned nr = 0;
                    for (int j = bins - 1; j > 0; --j) {
                        nr += hist[j].count;
                        include(right, hist[j].bounds);
                        cost[j] = area(right) * static_cast<float>(nr);
                    }
                    Aabb left = empty_box();
                    unsigned nl = 0;
                    float best = inf;
                    int cut = 1;
                    for (int j = 1; j < bins; ++j) {
                        nl += hist[j - 1].count;
                        include(left, hist[j - 1].bounds);
                        const float c = cost[j] + area(left) * static_cast<float>(nl);
                        if (nl && nl < count && c < best) {
                            best = c;
                            cut = j;
                        }
                    }
                    if (count <= 12 && best >= area(box) * static_cast<float>(count - 1))
                        return;
                    pivot = static_cast<unsigned>(
                        std::partition(p.begin() + begin, p.begin() + end,
                                       [&](const Primitive &q) { return bin(q) < cut; }) -
                        p.begin());
                }
                if (pivot == begin || pivot == end ||
                    (depth > 24 && std::min(end - pivot, pivot - begin) < count / 8)) {
                    pivot = begin + count / 2;
                    std::nth_element(p.begin() + begin, p.begin() + pivot, p.begin() + end,
                                     [&](const Primitive &a, const Primitive &b) {
                                         return std::pair{axis(a.center, k), a.face} <
                                                std::pair{axis(b.center, k), b.face};
                                     });
                }
                split[i] = pivot;
            },
            2);
        std::vector<SplitWork> next;
        next.reserve(level.size() * 2);
        auto first = static_cast<unsigned>(tree.nodes.size());
        for (std::size_t i = 0; i < level.size(); ++i)
            if (split[i]) {
                auto [node, begin, end] = level[i];
                auto child = first + static_cast<unsigned>(next.size());
                tree.nodes[node].first = child;
                tree.nodes[node].count = 0;
                next.push_back({child, begin, split[i]});
                next.push_back({child + 1, split[i], end});
            }
        tree.nodes.resize(tree.nodes.size() + next.size());
        level.swap(next);
    }
    tree.primitives.resize(p.size());
    tree.leaf_tris.resize(p.size());
    parallel(p.size(), threads, [&](std::size_t i) {
        const auto f = p[i].face;
        tree.primitives[i] = f;
        const auto &t = m.triangles[f];
        const auto v0 = m.vertices[t[0]];
        const auto e1 = m.vertices[t[1]] - v0;
        const auto e2 = m.vertices[t[2]] - v0;
        const auto n = cross(e1, e2);
        tree.leaf_tris[i] = {v0, f, e1, e2, dot(n, n)};
    });
    if (with_bvh4)
        build_bvh4(tree);
    else if (!tree.nodes.empty())
        tree.root_bounds = tree.nodes[0].bounds;
    return tree;
}

// Reuse the partition after classification. Empty subtrees disappear, and
// bounds stay tight even when a nested mannequin was spatially interleaved.
template <class Keep> TriangleBvh filtered_tree(const TriangleBvh &in, const CanonicalMesh &mesh, Keep keep) {
    TriangleBvh out;
    if (in.nodes.empty())
        return out;
    out.primitives.reserve(in.primitives.size());
    out.leaf_tris.reserve(in.primitives.size());
    std::vector<BvhNode> work(in.nodes.size());
    for (std::size_t i = in.nodes.size(); i--;) {
        const auto &n = in.nodes[i];
        auto &v = work[i];
        v.bounds = empty_box();
        if (n.count) {
            v.first = static_cast<unsigned>(out.primitives.size());
            for (unsigned j = n.first; j < n.first + n.count; ++j) {
                auto f = in.primitives[j];
                if (!keep(f))
                    continue;
                out.primitives.push_back(f);
                const auto &t = mesh.triangles[f];
                const auto v0 = mesh.vertices[t[0]];
                const auto v1 = mesh.vertices[t[1]];
                const auto v2 = mesh.vertices[t[2]];
                const auto e1 = v1 - v0;
                const auto e2 = v2 - v0;
                const auto cr = cross(e1, e2);
                out.leaf_tris.push_back({v0, f, e1, e2, dot(cr, cr)});
                ++v.count;
                include(v.bounds, v0);
                include(v.bounds, v1);
                include(v.bounds, v2);
            }
        } else {
            v.first = n.first;
            include(v.bounds, work[n.first].bounds);
            include(v.bounds, work[n.first + 1].bounds);
        }
    }
    if (work[0].bounds.min.x > work[0].bounds.max.x)
        return out;
    out.nodes.resize(1);
    auto emit = [&](auto &&self, unsigned src, unsigned dst) -> void {
        auto n = work[src];
        while (!n.count) {
            const auto &a = work[n.first].bounds;
            const auto &b = work[n.first + 1].bounds;
            if (a.min.x <= a.max.x && b.min.x <= b.max.x)
                break;
            n = work[n.first + (a.min.x > a.max.x ? 1 : 0)];
        }
        out.nodes[dst] = n;
        if (!n.count) {
            const auto child = static_cast<unsigned>(out.nodes.size());
            out.nodes.resize(child + 2);
            out.nodes[dst].first = child;
            self(self, n.first, child);
            self(self, n.first + 1, child + 1);
        }
    };
    emit(emit, 0, 0);
    out.primitives.shrink_to_fit();
    out.leaf_tris.shrink_to_fit();
    build_bvh4(out);
    return out;
}

// Closest point in the seven Voronoi regions using precomputed edges (ab = b-a, ac = c-a).
inline Vec3f closest_weights_edges(Vec3f a, Vec3f ab, Vec3f ac, Vec3f p) noexcept {
    const auto ap = p - a;
    const float d1 = dot(ab, ap), d2 = dot(ac, ap);
    if (d1 <= 0 && d2 <= 0)
        return {1, 0, 0};
    const auto bp = ap - ab;
    const float d3 = dot(ab, bp), d4 = dot(ac, bp);
    if (d3 >= 0 && d4 <= d3)
        return {0, 1, 0};
    const float vc = d1 * d4 - d3 * d2;
    if (vc <= 0 && d1 >= 0 && d3 <= 0) {
        float v = d1 / (d1 - d3);
        return {1 - v, v, 0};
    }
    const auto cp = ap - ac;
    const float d5 = dot(ab, cp), d6 = dot(ac, cp);
    if (d6 >= 0 && d5 <= d6)
        return {0, 0, 1};
    const float vb = d5 * d2 - d1 * d6;
    if (vb <= 0 && d2 >= 0 && d6 <= 0) {
        float w = d2 / (d2 - d6);
        return {1 - w, 0, w};
    }
    const float va = d3 * d6 - d5 * d4;
    if (va <= 0 && d4 >= d3 && d5 >= d6) {
        float w = (d4 - d3) / ((d4 - d3) + (d5 - d6));
        return {0, 1 - w, w};
    }
    const float inv = 1 / (va + vb + vc);
    float v = vb * inv, w = vc * inv;
    return {1 - v - w, v, w};
}

template <class Distance, class Leaf>
void traverse_slots(const TriangleBvh &b, Distance distance, Leaf visit, float &limit) {
    if (b.nodes.empty())
        return;
    struct Entry {
        unsigned node;
        float distance;
    };
    std::array<Entry, 64> stack;
    int top = 1;
    stack[0] = {0, distance(b.nodes[0].bounds)};
    while (top) {
        const auto e = stack[--top];
        if (e.distance > limit || !std::isfinite(e.distance))
            continue;
        const auto &n = b.nodes[e.node];
        if (n.count) {
            for (unsigned j = n.first; j < n.first + n.count; ++j)
                visit(j);
            continue;
        }
        Entry a{n.first, distance(b.nodes[n.first].bounds)},
            c{n.first + 1, distance(b.nodes[n.first + 1].bounds)};
        if (a.distance < c.distance)
            std::swap(a, c);
        if (a.distance <= limit)
            stack[top++] = a;
        if (c.distance <= limit)
            stack[top++] = c;
    }
}

struct Entry4 {
    std::uint32_t idx;
    std::uint32_t count;
    float dist;
};

// Only entries below top are live. Enumerate set bits in lane order so
// equal distances retain the same front-to-back traversal order.
inline void push_sorted4(std::array<Entry4, 128> &stack, int &top, const Bvh4Node &node,
                         unsigned mask, const float distances[4]) noexcept {
    if (!mask)
        return;
    if (std::has_single_bit(mask)) {
        const auto k = std::countr_zero(mask);
        if (node.child[k] != ~0u)
            stack[top++] = {node.child[k], node.count[k], distances[k]};
        return;
    }
    Entry4 hits[4];
    int nhit = 0;
    for (; mask; mask &= mask - 1) {
        const auto k = std::countr_zero(mask);
        if (node.child[k] != ~0u)
            hits[nhit++] = {node.child[k], node.count[k], distances[k]};
    }
    // Sort ascending by dist, then push farthest first so closest sits on top of stack.
    for (int i = 1; i < nhit; ++i) {
        const auto key = hits[i];
        int j = i - 1;
        while (j >= 0 && hits[j].dist > key.dist) {
            hits[j + 1] = hits[j];
            --j;
        }
        hits[j + 1] = key;
    }
    for (int i = nhit - 1; i >= 0; --i)
        stack[top++] = hits[i];
}

inline int box4_distance2(const Bvh4Node &n, Vec3f p, float limit, float out_d2[4]) noexcept {
#ifdef __clang__
#pragma clang fp contract(off)
#endif
#ifdef MTG_HAS_SSE2
    const __m128 px = _mm_set1_ps(p.x), py = _mm_set1_ps(p.y), pz = _mm_set1_ps(p.z);
    const __m128 zero = _mm_setzero_ps();
    const __m128 dx = _mm_max_ps(_mm_max_ps(_mm_sub_ps(_mm_load_ps(n.min_x), px), _mm_sub_ps(px, _mm_load_ps(n.max_x))), zero);
    const __m128 dy = _mm_max_ps(_mm_max_ps(_mm_sub_ps(_mm_load_ps(n.min_y), py), _mm_sub_ps(py, _mm_load_ps(n.max_y))), zero);
    const __m128 dz = _mm_max_ps(_mm_max_ps(_mm_sub_ps(_mm_load_ps(n.min_z), pz), _mm_sub_ps(pz, _mm_load_ps(n.max_z))), zero);
    const __m128 d2 = _mm_add_ps(_mm_add_ps(_mm_mul_ps(dx, dx), _mm_mul_ps(dy, dy)), _mm_mul_ps(dz, dz));
    _mm_storeu_ps(out_d2, d2);
    return _mm_movemask_ps(_mm_cmple_ps(d2, _mm_set1_ps(limit)));
#elif defined(MTG_HAS_NEON)
    const float32x4_t dx = neon_box_gap(vld1q_f32(n.min_x), vld1q_f32(n.max_x), vdupq_n_f32(p.x));
    const float32x4_t dy = neon_box_gap(vld1q_f32(n.min_y), vld1q_f32(n.max_y), vdupq_n_f32(p.y));
    const float32x4_t dz = neon_box_gap(vld1q_f32(n.min_z), vld1q_f32(n.max_z), vdupq_n_f32(p.z));
    const float32x4_t d2 = vaddq_f32(vaddq_f32(vmulq_f32(dx, dx), vmulq_f32(dy, dy)), vmulq_f32(dz, dz));
    vst1q_f32(out_d2, d2);
    return neon_lane_mask(vandq_u32(vcleq_f32(d2, vdupq_n_f32(limit)), neon_nonempty_lanes(n)));
#else
    int mask = 0;
    for (int k = 0; k < 4; ++k) {
        const float dx = std::max({n.min_x[k] - p.x, p.x - n.max_x[k], 0.f});
        const float dy = std::max({n.min_y[k] - p.y, p.y - n.max_y[k], 0.f});
        const float dz = std::max({n.min_z[k] - p.z, p.z - n.max_z[k], 0.f});
        const float d2 = dx * dx + dy * dy + dz * dz;
        out_d2[k] = d2;
        if (d2 <= limit)
            mask |= (1 << k);
    }
    return mask;
#endif
}

// Signed zero is parallel. For a nonzero component with an overflowing
// reciprocal, divide the deltas directly: a point on the slab must not form 0*inf.
inline bool clip_ray_box(const Aabb &b, Vec3f origin, Vec3f dir, Vec3f inv_dir,
                         float limit, float &lo) noexcept {
    lo = 0.f;
    float hi = limit;
    for (int ax = 0; ax < 3; ++ax) {
        const float x = axis(origin, ax), d = axis(dir, ax), a = axis(b.min, ax), c = axis(b.max, ax);
        if (d == 0.f) {
            if (x < a || x > c)
                return false;
            continue;
        }
        const float inv = axis(inv_dir, ax);
        const bool multiply = std::isfinite(inv);
        float u = multiply ? (a - x) * inv : (a - x) / d;
        float v = multiply ? (c - x) * inv : (c - x) / d;
        if (u > v)
            std::swap(u, v);
        lo = std::max(lo, u);
        hi = std::min(hi, v);
        if (lo > hi)
            return false;
    }
    return lo <= hi;
}

#if defined(MTG_HAS_SSE2) || defined(MTG_HAS_NEON)
inline bool can_multiply_all_slabs(Vec3f dir, Vec3f inv_dir) noexcept {
    return dir.x != 0.f && dir.y != 0.f && dir.z != 0.f &&
           std::isfinite(inv_dir.x) && std::isfinite(inv_dir.y) && std::isfinite(inv_dir.z);
}
#endif

inline int ray_box4_entry(const Bvh4Node &n, Vec3f origin, Vec3f dir, Vec3f inv_dir, float limit, float out_t[4]) noexcept {
#if defined(MTG_HAS_NEON)
    float32x4_t lo = vdupq_n_f32(0.f), hi = vdupq_n_f32(limit);
    uint32x4_t valid = neon_nonempty_lanes(n);
    const auto clip_axis = [&](const float *min, const float *max, float x, float d, float inv) {
        const float32x4_t lower = vld1q_f32(min), upper = vld1q_f32(max), o = vdupq_n_f32(x);
        if (d == 0.f) {
            valid = vandq_u32(valid, vandq_u32(vcleq_f32(lower, o), vcleq_f32(o, upper)));
            return;
        }
        const float32x4_t a = vsubq_f32(lower, o), b = vsubq_f32(upper, o);
        const bool multiply = std::isfinite(inv);
        const float32x4_t u = multiply ? vmulq_n_f32(a, inv) : vdivq_f32(a, vdupq_n_f32(d));
        const float32x4_t v = multiply ? vmulq_n_f32(b, inv) : vdivq_f32(b, vdupq_n_f32(d));
        lo = vmaxq_f32(lo, vminq_f32(u, v));
        hi = vminq_f32(hi, vmaxq_f32(u, v));
    };
    clip_axis(n.min_x, n.max_x, origin.x, dir.x, inv_dir.x);
    clip_axis(n.min_y, n.max_y, origin.y, dir.y, inv_dir.y);
    clip_axis(n.min_z, n.max_z, origin.z, dir.z, inv_dir.z);
    const uint32x4_t hits = vandq_u32(valid, vcleq_f32(lo, hi));
    vst1q_f32(out_t, vbslq_f32(hits, lo, vdupq_n_f32(inf)));
    return neon_lane_mask(hits);
#else
#ifdef MTG_HAS_SSE2
    if (can_multiply_all_slabs(dir, inv_dir)) {
        const __m128 ox = _mm_set1_ps(origin.x), oy = _mm_set1_ps(origin.y), oz = _mm_set1_ps(origin.z);
        const __m128 ix = _mm_set1_ps(inv_dir.x), iy = _mm_set1_ps(inv_dir.y), iz = _mm_set1_ps(inv_dir.z);
        const __m128 tx0 = _mm_mul_ps(_mm_sub_ps(_mm_load_ps(n.min_x), ox), ix);
        const __m128 tx1 = _mm_mul_ps(_mm_sub_ps(_mm_load_ps(n.max_x), ox), ix);
        const __m128 ty0 = _mm_mul_ps(_mm_sub_ps(_mm_load_ps(n.min_y), oy), iy);
        const __m128 ty1 = _mm_mul_ps(_mm_sub_ps(_mm_load_ps(n.max_y), oy), iy);
        const __m128 tz0 = _mm_mul_ps(_mm_sub_ps(_mm_load_ps(n.min_z), oz), iz);
        const __m128 tz1 = _mm_mul_ps(_mm_sub_ps(_mm_load_ps(n.max_z), oz), iz);
        const __m128 tmin = _mm_max_ps(_mm_max_ps(_mm_setzero_ps(), _mm_min_ps(tx0, tx1)),
                                       _mm_max_ps(_mm_min_ps(ty0, ty1), _mm_min_ps(tz0, tz1)));
        const __m128 tmax = _mm_min_ps(_mm_min_ps(_mm_set1_ps(limit), _mm_max_ps(tx0, tx1)),
                                       _mm_min_ps(_mm_max_ps(ty0, ty1), _mm_max_ps(tz0, tz1)));
        _mm_storeu_ps(out_t, tmin);
        return _mm_movemask_ps(_mm_cmple_ps(tmin, tmax));
    }
    // Axis-aligned roof and cavity rays still clip four boxes at once.
    // Keep the scalar division path for overflowing reciprocals.
    if (std::isfinite(inv_dir.x) && std::isfinite(inv_dir.y) && std::isfinite(inv_dir.z) &&
        std::isfinite(dir.x) && std::isfinite(dir.y) && std::isfinite(dir.z) &&
        std::isfinite(origin.x) && std::isfinite(origin.y) && std::isfinite(origin.z)) {
        __m128 lo = _mm_setzero_ps(), hi = _mm_set1_ps(limit);
        __m128 valid = _mm_cmpeq_ps(lo, lo);
        const auto clip = [&](const float *lower, const float *upper, float x, float d, float inv) {
            const auto a = _mm_load_ps(lower), b = _mm_load_ps(upper), o = _mm_set1_ps(x);
            if (d == 0.f) {
                valid = _mm_and_ps(valid, _mm_and_ps(_mm_cmple_ps(a, o), _mm_cmple_ps(o, b)));
                return;
            }
            const auto u = _mm_mul_ps(_mm_sub_ps(a, o), _mm_set1_ps(inv));
            const auto v = _mm_mul_ps(_mm_sub_ps(b, o), _mm_set1_ps(inv));
            lo = _mm_max_ps(lo, _mm_min_ps(u, v));
            hi = _mm_min_ps(hi, _mm_max_ps(u, v));
        };
        clip(n.min_x, n.max_x, origin.x, dir.x, inv_dir.x);
        clip(n.min_y, n.max_y, origin.y, dir.y, inv_dir.y);
        clip(n.min_z, n.max_z, origin.z, dir.z, inv_dir.z);
        _mm_storeu_ps(out_t, lo);
        return _mm_movemask_ps(_mm_and_ps(valid, _mm_cmple_ps(lo, hi)));
    }
#endif
    int mask = 0;
    for (int k = 0; k < 4; ++k) {
        if (n.child[k] == ~0u) {
            out_t[k] = inf;
            continue;
        }
        const Aabb b{{n.min_x[k], n.min_y[k], n.min_z[k]}, {n.max_x[k], n.max_y[k], n.max_z[k]}};
        float lo;
        const bool hit = clip_ray_box(b, origin, dir, inv_dir, limit, lo);
        out_t[k] = hit ? lo : inf;
        if (hit)
            mask |= (1 << k);
    }
    return mask;
#endif
}

template <class Accept>
bool has_within(const CanonicalMesh &m, const TriangleBvh &b, Vec3f p, float reach, Accept accept) {
    if (b.nodes.empty() || !(reach >= 0.f))
        return false;
    const float limit = reach * reach;
    const bool packed = b.leaf_tris.size() == b.primitives.size();
    const float root_d = box_distance2(b.nodes[0].bounds, p);
    if (root_d > limit || !std::isfinite(root_d))
        return false;
    auto check_leaf = [&](std::uint32_t first, std::uint32_t count) -> bool {
        for (std::uint32_t j = first; j < first + count; ++j) {
            if (packed) {
                const auto &tri = b.leaf_tris[j];
                if (!accept(tri.face))
                    continue;
                const auto w = closest_weights_edges(tri.v0, tri.e1, tri.e2, p);
                const auto q = tri.v0 + tri.e1 * w.y + tri.e2 * w.z;
                const auto diff = q - p;
                if (dot(diff, diff) <= limit)
                    return true;
            } else {
                const auto f = b.primitives[j];
                if (!accept(f))
                    continue;
                const auto &t = m.triangles[f];
                const auto v0 = m.vertices[t[0]];
                const auto e1 = m.vertices[t[1]] - v0;
                const auto e2 = m.vertices[t[2]] - v0;
                const auto w = closest_weights_edges(v0, e1, e2, p);
                const auto q = v0 + e1 * w.y + e2 * w.z;
                const auto diff = q - p;
                if (dot(diff, diff) <= limit)
                    return true;
            }
        }
        return false;
    };
    if (!b.nodes4.empty()) {
        std::array<Entry4, 128> stack;
        int top = 1;
        stack[0] = {0u, 0u, root_d};
        while (top) {
            const auto e = stack[--top];
            if (e.dist > limit)
                continue;
            if (e.count) {
                if (check_leaf(e.idx, e.count))
                    return true;
                continue;
            }
            const auto &n = b.nodes4[e.idx];
            float d2[4];
            const int mask = box4_distance2(n, p, limit, d2);
            push_sorted4(stack, top, n, mask, d2);
        }
        return false;
    }
    struct Entry {
        unsigned node;
        float distance;
    };
    std::array<Entry, 64> stack;
    int top = 1;
    stack[0] = {0, root_d};
    while (top) {
        const auto e = stack[--top];
        if (e.distance > limit)
            continue;
        const auto &n = b.nodes[e.node];
        if (n.count) {
            if (check_leaf(n.first, n.count))
                return true;
            continue;
        }
        Entry a{n.first, box_distance2(b.nodes[n.first].bounds, p)},
            c{n.first + 1, box_distance2(b.nodes[n.first + 1].bounds, p)};
        if (a.distance < c.distance)
            std::swap(a, c);
        if (a.distance <= limit)
            stack[top++] = a;
        if (c.distance <= limit)
            stack[top++] = c;
    }
    return false;
}

Vec3f closest_scalp_weights(Vec3f a, Vec3f b, Vec3f c, Vec3f p) noexcept;
Vec3f scalp_interpolant(const std::vector<Vec3f> &vertices, Triangle t, Vec3f w) noexcept;

template <bool ExplicitScalp = false, bool PinOnly = false, class Accept>
std::optional<SurfaceHit> nearest(const CanonicalMesh &m, const TriangleBvh &b, Vec3f p, float reach,
                                  Accept accept, FaceId seed_face = invalid_id) {
    std::optional<SurfaceHit> hit;
    if (!(reach >= 0) || b.nodes.empty())
        return hit;
    float limit = reach * reach;
    const auto weights = [&](FaceId face, Vec3f a, Vec3f ab, Vec3f ac) {
        if constexpr (ExplicitScalp) {
            const auto &t = m.triangles[face];
            return closest_scalp_weights(a, m.vertices[t[1]], m.vertices[t[2]], p);
        } else {
            return closest_weights_edges(a, ab, ac, p);
        }
    };
    const auto closest_point = [&](FaceId face, Vec3f a, Vec3f ab, Vec3f ac, Vec3f w) {
        if constexpr (ExplicitScalp)
            return scalp_interpolant(m.vertices, m.triangles[face], w);
        else
            return a + ab * w.y + ac * w.z;
    };
    if (seed_face >= 0 && static_cast<std::size_t>(seed_face) < m.triangles.size() && accept(seed_face)) {
        const auto &t = m.triangles[seed_face];
        const auto v0 = m.vertices[t[0]];
        const auto e1 = m.vertices[t[1]] - v0;
        const auto e2 = m.vertices[t[2]] - v0;
        const auto w = weights(seed_face, v0, e1, e2);
        const auto q = closest_point(seed_face, v0, e1, e2, w);
        const float d = dot(q - p, q - p);
        if (d <= limit) {
            limit = d;
            hit = SurfaceHit{{seed_face, w}, q, {}, 0};
        }
    }
    const bool packed = b.leaf_tris.size() == b.primitives.size();
    auto visit_slot = [&](unsigned j) {
        if (packed) {
            const auto &tri = b.leaf_tris[j];
            if (!accept(tri.face))
                return;
            const auto w = weights(tri.face, tri.v0, tri.e1, tri.e2);
            const auto q = closest_point(tri.face, tri.v0, tri.e1, tri.e2, w);
            const float d = dot(q - p, q - p);
            if (d < limit || (d == limit && (!hit || tri.face < hit->ref.face))) {
                limit = d;
                hit = SurfaceHit{{tri.face, w}, q, {}, 0};
            }
        } else {
            const auto f = b.primitives[j];
            if (!accept(f))
                return;
            const auto &t = m.triangles[f];
            const auto v0 = m.vertices[t[0]];
            const auto e1 = m.vertices[t[1]] - v0;
            const auto e2 = m.vertices[t[2]] - v0;
            const auto w = weights(f, v0, e1, e2);
            const auto q = closest_point(f, v0, e1, e2, w);
            const float d = dot(q - p, q - p);
            if (d < limit || (d == limit && (!hit || f < hit->ref.face))) {
                limit = d;
                hit = SurfaceHit{{f, w}, q, {}, 0};
            }
        }
    };
    if (!b.nodes4.empty()) {
        const float root_d = box_distance2(b.root_bounds, p);
        if (root_d <= limit && std::isfinite(root_d)) {
            std::array<Entry4, 128> stack;
            int top = 1;
            stack[0] = {0u, 0u, root_d};
            while (top) {
                const auto e = stack[--top];
                if (e.dist > limit)
                    continue;
                if (e.count) {
                    for (std::uint32_t j = e.idx; j < e.idx + e.count; ++j)
                        visit_slot(j);
                    continue;
                }
                const auto &n = b.nodes4[e.idx];
                float d2[4];
                const int mask = box4_distance2(n, p, limit, d2);
                push_sorted4(stack, top, n, mask, d2);
            }
        }
    } else {
        traverse_slots(b, [&](const Aabb &box) { return box_distance2(box, p); }, visit_slot, limit);
    }
    if (hit && !PinOnly) {
        hit->distance = std::sqrt(limit);
        hit->normal = unit(face_cross(m, hit->ref.face));
    }
    return hit;
}
bool accepts(const FaceInfo &info, FaceId f, const SurfaceFilter &filter) {
    return (filter.component < 0 || info.component == filter.component) &&
           (filter.feature < 0 || (static_cast<std::size_t>(f) < filter.feature_by_face.size() &&
                                   filter.feature_by_face[f] == filter.feature)) &&
           (filter.min_normal_dot <= -1 || dot(info.normal, filter.normal) >= filter.min_normal_dot);
}

// Parallel sorted runs and disjoint merges; stable keys also make representative
// selection independent of the worker count. No concurrent hash table per edge.
template <class T, class Less> void sort_runs(std::vector<T> &v, Less less, unsigned threads) {
    constexpr std::size_t run = 131072;
    if (v.size() <= run || threads == 1) {
        std::sort(v.begin(), v.end(), less);
        return;
    }
    parallel((v.size() + run - 1) / run, threads,
             [&](std::size_t k) {
                 auto a = k * run;
                 std::sort(v.begin() + a, v.begin() + std::min(a + run, v.size()), less);
             },
             1);
    std::vector<T> scratch(v.size());
    for (std::size_t w = run; w < v.size(); w *= 2) {
        parallel((v.size() + 2 * w - 1) / (2 * w), threads,
                 [&](std::size_t k) {
                     auto a = k * 2 * w, b = std::min(a + w, v.size()), c = std::min(b + w, v.size());
                     std::merge(v.begin() + a, v.begin() + b, v.begin() + b, v.begin() + c,
                                scratch.begin() + a, less);
                 },
                 1);
        v.swap(scratch);
    }
}
ManifoldTopology topology(const CanonicalMesh &m, std::span<const FaceInfo> faces, unsigned threads) {
    ManifoldTopology out;
    out.welded_vertex.resize(m.vertices.size());
    out.twin.assign(faces.size() * 3, -1);
    // Exact geometric seams share representatives. Near-coincident petals keep their own vertices.
    {
        std::vector<VertexId> order(m.vertices.size());
        std::iota(order.begin(), order.end(), 0);
        sort_runs(
            order,
            [&](VertexId a, VertexId b) {
                const auto p = m.vertices[a], q = m.vertices[b];
                return std::tie(p.x, p.y, p.z, a) < std::tie(q.x, q.y, q.z, b);
            },
            threads);
        VertexId rep = -1;
        for (auto id : order) {
            const auto p = m.vertices[id];
            if (rep < 0 ||
                std::tie(p.x, p.y, p.z) != std::tie(m.vertices[rep].x, m.vertices[rep].y, m.vertices[rep].z))
                rep = id;
            out.welded_vertex[id] = rep;
        }
    }
    struct Edge {
        VertexId lo, hi;
        HalfEdgeId directed;
    };
    std::vector<Edge> edges(out.twin.size());
    parallel(faces.size(), threads, [&](std::size_t i) {
        const auto t = m.triangles[i];
        for (int k = 0; k < 3; ++k) {
            auto a = out.welded_vertex[t[(k + 1) % 3]], b = out.welded_vertex[t[(k + 2) % 3]];
            auto h = static_cast<HalfEdgeId>(3 * i + k);
            edges[h] = {std::min(a, b), std::max(a, b), a < b ? h : ~h};
        }
    });
    sort_runs(
        edges,
        [](Edge a, Edge b) { return std::tie(a.lo, a.hi, a.directed) < std::tie(b.lo, b.hi, b.directed); },
        threads);
    for (std::size_t i = 0; i < edges.size();) {
        const auto first = edges[i++];
        auto e = first;
        int used = 0;
        HalfEdgeId a = 0, b = 0;
        for (;;) {
            const auto h = e.directed < 0 ? ~e.directed : e.directed;
            if (faces[h / 3].classification != FaceClass::degenerate) {
                if (!used)
                    a = e.directed;
                else
                    b = e.directed;
                ++used;
            }
            if (i == edges.size() || edges[i].lo != first.lo || edges[i].hi != first.hi)
                break;
            e = edges[i++];
        }
        if (used != 2 || (a < 0) == (b < 0))
            continue;
        if (a < 0)
            a = ~a;
        else
            b = ~b;
        if (faces[a / 3].classification == FaceClass::exterior &&
            faces[b / 3].classification == FaceClass::exterior) {
            out.twin[a] = b;
            out.twin[b] = a;
        }
    }
    return out;
}
} // namespace

TriangleBvh build_sah_bvh(const CanonicalMesh &m, std::span<const FaceId> faces) {
    return make_bvh(m, faces, 1);
}
TriangleBvh build_sah_bvh(const CanonicalMesh &m, std::span<const FaceId> faces, unsigned threads) {
#ifdef __EMSCRIPTEN__
    (void)threads;
    return make_bvh(m, faces, 1);
#else
    return make_bvh(m, faces, threads);
#endif
}
ManifoldTopology build_manifold_topology(const CanonicalMesh &m, std::span<const FaceInfo> faces) {
    return topology(m, faces, 1);
}

inline float ray_box_entry(Vec3f origin, Vec3f dir, Vec3f inv_dir, const Aabb &b, float limit) noexcept {
#ifdef MTG_HAS_SSE2
    if (can_multiply_all_slabs(dir, inv_dir)) {
        const __m128 vo = _mm_set_ps(0.f, origin.z, origin.y, origin.x);
        const __m128 vi = _mm_set_ps(0.f, inv_dir.z, inv_dir.y, inv_dir.x);
        const __m128 t0 = _mm_mul_ps(_mm_sub_ps(_mm_set_ps(0.f, b.min.z, b.min.y, b.min.x), vo), vi);
        const __m128 t1 = _mm_mul_ps(_mm_sub_ps(_mm_set_ps(0.f, b.max.z, b.max.y, b.max.x), vo), vi);
        const __m128 tmin = _mm_min_ps(t0, t1);
        const __m128 tmax = _mm_max_ps(t0, t1);
        alignas(16) float lo_arr[4], hi_arr[4];
        _mm_store_ps(lo_arr, tmin);
        _mm_store_ps(hi_arr, tmax);
        const float lo = std::max({0.f, lo_arr[0], lo_arr[1], lo_arr[2]});
        const float hi = std::min({limit, hi_arr[0], hi_arr[1], hi_arr[2]});
        return lo <= hi ? lo : inf;
    }
#elif defined(MTG_HAS_NEON)
    if (can_multiply_all_slabs(dir, inv_dir)) {
        const float32x4_t o = neon_xyz(origin), inv = neon_xyz(inv_dir);
        const float32x4_t u = vmulq_f32(vsubq_f32(neon_xyz(b.min), o), inv);
        const float32x4_t v = vmulq_f32(vsubq_f32(neon_xyz(b.max), o), inv);
        const float32x4_t near = vminq_f32(u, v), far = vmaxq_f32(u, v);
        const float lo = std::max({0.f, vgetq_lane_f32(near, 0), vgetq_lane_f32(near, 1), vgetq_lane_f32(near, 2)});
        const float hi = std::min({limit, vgetq_lane_f32(far, 0), vgetq_lane_f32(far, 1), vgetq_lane_f32(far, 2)});
        return lo <= hi ? lo : inf;
    }
#endif
    float lo;
    return clip_ray_box(b, origin, dir, inv_dir, limit, lo) ? lo : inf;
}

bool ray_any_hit(const CanonicalMesh &m, const TriangleBvh &tree, Vec3f origin, Vec3f dir,
                 float max_distance, FaceId ignore = invalid_id) {
    if (tree.nodes.empty() || !(max_distance >= 0.f))
        return false;
    const Vec3f inv_dir{dir.x != 0.f ? 1.f / dir.x : 0.f,
                        dir.y != 0.f ? 1.f / dir.y : 0.f,
                        dir.z != 0.f ? 1.f / dir.z : 0.f};
    const float root_t = ray_box_entry(origin, dir, inv_dir, tree.nodes[0].bounds, max_distance);
    if (root_t > max_distance || !std::isfinite(root_t))
        return false;
    const bool packed = tree.leaf_tris.size() == tree.primitives.size();
    auto test_leaf = [&](std::uint32_t first, std::uint32_t count) -> bool {
        for (std::uint32_t j = first; j < first + count; ++j) {
            FaceId f;
            Vec3f a, e1, e2;
            float n2;
            if (packed) {
                const auto &tri = tree.leaf_tris[j];
                f = tri.face;
                a = tri.v0;
                e1 = tri.e1;
                e2 = tri.e2;
                n2 = tri.n2;
            } else {
                f = tree.primitives[j];
                const auto &t = m.triangles[f];
                a = m.vertices[t[0]];
                e1 = m.vertices[t[1]] - a;
                e2 = m.vertices[t[2]] - a;
                const auto cr = cross(e1, e2);
                n2 = dot(cr, cr);
            }
            if (f == ignore)
                continue;
            const auto h = cross(dir, e2);
            const float det = dot(e1, h);
            if (det * det <= 1e-18f * n2)
                continue;
            const float inv_det = 1.f / det;
            const auto s = origin - a;
            const float u = dot(s, h) * inv_det;
            if (u < 0.f || u > 1.f)
                continue;
            const auto q = cross(s, e1);
            const float v = dot(dir, q) * inv_det;
            if (v < 0.f || u + v > 1.f)
                continue;
            const float d = dot(e2, q) * inv_det;
            if (d >= 0.f && d <= max_distance)
                return true;
        }
        return false;
    };
    if (!tree.nodes4.empty()) {
        std::array<Entry4, 128> stack;
        int top = 1;
        stack[0] = {0u, 0u, root_t};
        while (top) {
            const auto e = stack[--top];
            if (e.dist > max_distance)
                continue;
            if (e.count) {
                if (test_leaf(e.idx, e.count))
                    return true;
                continue;
            }
            const auto &n = tree.nodes4[e.idx];
            float t_ent[4];
            const int mask = ray_box4_entry(n, origin, dir, inv_dir, max_distance, t_ent);
            push_sorted4(stack, top, n, mask, t_ent);
        }
        return false;
    }
    struct Entry {
        unsigned node;
        float distance;
    };
    std::array<Entry, 64> stack;
    int top = 1;
    stack[0] = {0, root_t};
    while (top) {
        const auto e = stack[--top];
        if (e.distance > max_distance)
            continue;
        const auto &n = tree.nodes[e.node];
        if (n.count) {
            if (test_leaf(n.first, n.count))
                return true;
            continue;
        }
        Entry a{n.first, ray_box_entry(origin, dir, inv_dir, tree.nodes[n.first].bounds, max_distance)},
            c{n.first + 1, ray_box_entry(origin, dir, inv_dir, tree.nodes[n.first + 1].bounds, max_distance)};
        if (a.distance < c.distance)
            std::swap(a, c);
        if (a.distance <= max_distance)
            stack[top++] = a;
        if (c.distance <= max_distance)
            stack[top++] = c;
    }
    return false;
}

std::optional<SurfaceHit> ray_cast(const CanonicalMesh &m, const TriangleBvh &tree, Vec3f origin, Vec3f dir,
                                   float max_distance, FaceId ignore) {
    std::optional<SurfaceHit> hit;
    float limit = max_distance;
    if (!(limit >= 0) || tree.nodes.empty())
        return hit;
    const Vec3f inv_dir{dir.x != 0.f ? 1.f / dir.x : 0.f,
                        dir.y != 0.f ? 1.f / dir.y : 0.f,
                        dir.z != 0.f ? 1.f / dir.z : 0.f};
    const bool packed = tree.leaf_tris.size() == tree.primitives.size();
    auto visit_slot = [&](unsigned j) {
        FaceId f;
        Vec3f a, e1, e2;
        float n2;
        if (packed) {
            const auto &tri = tree.leaf_tris[j];
            f = tri.face;
            a = tri.v0;
            e1 = tri.e1;
            e2 = tri.e2;
            n2 = tri.n2;
        } else {
            f = tree.primitives[j];
            const auto &t = m.triangles[f];
            a = m.vertices[t[0]];
            e1 = m.vertices[t[1]] - a;
            e2 = m.vertices[t[2]] - a;
            const auto cr = cross(e1, e2);
            n2 = dot(cr, cr);
        }
        if (f == ignore)
            return;
        const auto h = cross(dir, e2);
        const float det = dot(e1, h);
        if (det * det <= 1e-18f * n2)
            return;
        const float inv_det = 1.f / det;
        const auto s = origin - a;
        const float u = dot(s, h) * inv_det;
        if (u < 0.f || u > 1.f)
            return;
        const auto q = cross(s, e1);
        const float v = dot(dir, q) * inv_det;
        const float uv = u + v;
        if (v < 0.f || uv > 1.f)
            return;
        const float d = dot(e2, q) * inv_det;
        if (d < 0.f || d > limit || (hit && d == limit && f >= hit->ref.face))
            return;
        limit = d;
        // Evaluate the complement of the same sum used by the bounds
        // test. Success on an edge must not give a negative root weight.
        hit = SurfaceHit{{f, {1.f - uv, u, v}}, {}, {}, d};
    };
    if (!tree.nodes4.empty()) {
        const float root_t = ray_box_entry(origin, dir, inv_dir, tree.root_bounds, limit);
        if (root_t <= limit && std::isfinite(root_t)) {
            std::array<Entry4, 128> stack;
            int top = 1;
            stack[0] = {0u, 0u, root_t};
            while (top) {
                const auto e = stack[--top];
                if (e.dist > limit)
                    continue;
                if (e.count) {
                    for (std::uint32_t j = e.idx; j < e.idx + e.count; ++j)
                        visit_slot(j);
                    continue;
                }
                const auto &n = tree.nodes4[e.idx];
                float t_ent[4];
                const int mask = ray_box4_entry(n, origin, dir, inv_dir, limit, t_ent);
                push_sorted4(stack, top, n, mask, t_ent);
            }
        }
    } else {
        traverse_slots(tree, [&](const Aabb &b) { return ray_box_entry(origin, dir, inv_dir, b, limit); }, visit_slot, limit);
    }
    if (hit) {
        hit->position = origin + dir * hit->distance;
        hit->normal = unit(face_cross(m, hit->ref.face));
    }
    return hit;
}
std::optional<SurfaceHit> nearest_exterior(const SourceAnalysis &s, Vec3f p, float d,
                                           const SurfaceFilter &filter) {
    if (filter.component < 0 && filter.feature < 0 && filter.min_normal_dot <= -1.f)
        return nearest(s.mesh, s.exterior_bvh, p, d, [](FaceId) { return true; });
    return nearest(s.mesh, s.exterior_bvh, p, d, [&](FaceId f) { return accepts(s.faces[f], f, filter); });
}
std::optional<SurfaceHit> nearest_exterior_seeded(const SourceAnalysis &s, Vec3f p, float d,
                                                  const SurfaceFilter &filter, FaceId seed_face) {
    if (filter.component < 0 && filter.feature < 0 && filter.min_normal_dot <= -1.f)
        return nearest(s.mesh, s.exterior_bvh, p, d, [](FaceId) { return true; }, seed_face);
    return nearest(s.mesh, s.exterior_bvh, p, d, [&](FaceId f) { return accepts(s.faces[f], f, filter); }, seed_face);
}
bool has_exterior_within(const SourceAnalysis &s, Vec3f p, float d, const SurfaceFilter &filter) {
    if (filter.component < 0 && filter.feature < 0 && filter.min_normal_dot <= -1.f)
        return has_within(s.mesh, s.exterior_bvh, p, d, [](FaceId) { return true; });
    return has_within(s.mesh, s.exterior_bvh, p, d, [&](FaceId f) { return accepts(s.faces[f], f, filter); });
}
bool source_span_supported(const SourceAnalysis &s, Vec3f from, Vec3f to, float reach, ComponentId component) {
    const auto accept = [&](FaceId f) { return component < 0 || s.faces[f].component == component; };
    const auto delta = to - from;
    if (!has_within(s.mesh, s.exterior_bvh, from + delta * .5f, reach, accept))
        return false;
    return length(delta) <= 2.f * reach ||
        (has_within(s.mesh, s.exterior_bvh, from + delta * .25f, reach, accept) &&
         has_within(s.mesh, s.exterior_bvh, from + delta * .75f, reach, accept));
}

bool scalp_approach_supported(const SourceAnalysis &s, Vec3f from, Vec3f to, bool check_cavity) {
    if (check_cavity && crosses_cavity(s, from, to))
        return false;
    const float radius = s.cranial.skull_radius;
    const float shell_reach = s.frame.canonical_mm(4.2f);
    const float bed_reach = std::max(.083f * radius, s.frame.scene_mm(12.f));
    const auto delta = to - from;
    auto supported = [&](float station) {
        const auto p = from + delta * station;
        if (has_within(s.mesh, s.exterior_bvh, p, shell_reach, [](FaceId) { return true; }))
            return true;
        // The follicle is on the inner cap. Allow the local root bed only;
        // a distant roof on the same viewing ray cannot license a jump.
        if (has_within(s.scalp.mesh, s.scalp.bvh, p, bed_reach, [](FaceId) { return true; }))
            return true;
        // In a thick lock resolve the section between outward-facing walls.
        // A chord in a hook's empty center sees inward-facing walls instead.
        const float channel = .32f * radius;
        const auto wall = nearest_exterior(s, p, channel);
        if (!wall || dot(p - wall->position, wall->normal) >= -.6f * shell_reach)
            return false;
        if (wall->distance <= 1.35f * shell_reach)
            return true; // Small inward displacement from a measured sheet.
        std::optional<Vec3f> first_axis;
        for (const auto axis : {wall->normal, Vec3f{1, 0, 0}, Vec3f{0, 1, 0}, Vec3f{0, 0, 1}}) {
            if (first_axis && std::abs(dot(*first_axis, axis)) >= .94f)
                continue;
            const auto front = ray_cast(s.mesh, s.exterior_bvh, p, axis, channel);
            if (!front || !(dot(front->normal, axis) > .22f))
                continue;
            const auto back = ray_cast(s.mesh, s.exterior_bvh, p, axis * -1.f, channel);
            if (back && dot(back->normal, axis) < -.22f) {
                // One pair can straddle an open crescent or a neighboring
                // lock. Require a second independent witness of enclosure.
                if (first_axis)
                    return true;
                first_axis = axis;
            }
        }
        return false;
    };
    if (!supported(.50f))
        return false;
    const float span = length(delta);
    if (span <= 2.f * shell_reach)
        return true;
    if (!supported(.25f) || !supported(.75f))
        return false;
    const int extra = int(std::ceil(span / (4.f * shell_reach)));
    for (int i = 0; extra > 2 && i < extra; ++i) {
        const float station = (i + .5f) / extra;
        if (station != .25f && station != .50f && station != .75f && !supported(station))
            return false;
    }
    return true;
}

bool near_scalp(const ScalpSurface &s, Vec3f p, float max_distance) {
    return has_within(s.mesh, s.bvh, p, max_distance, [](FaceId) { return true; });
}

std::optional<ExplicitScalpProjection> project_explicit_scalp(const ScalpSurface &s, Vec3f p, float reach,
                                                               const ScalpProjectionFilter &filter) {
    if (!s.is_explicit || !std::isfinite(reach) || reach < 0.f)
        return {};
    const auto hit = nearest<true>(s.mesh, s.bvh, p, reach, [&](FaceId f) {
        return filter.island == invalid_id || s.face_binding[f].island == filter.island;
    });
    if (!hit || dot(hit->normal, filter.normal_hint) < filter.min_normal_dot)
        return {};
    const auto &binding = s.face_binding[hit->ref.face];
    const auto b = hit->ref.barycentric;
    const auto w = Vec3f{std::max(0.f, b.x), std::max(0.f, b.y), std::max(0.f, b.z)};
    const auto weights = w * (1.f / (w.x + w.y + w.z));
    unsigned on_edges = 0;
    for (int k = 0; k < 3; ++k)
        if (axis(weights, k) <= 8.f * std::numeric_limits<float>::epsilon())
            on_edges |= 1u << k;
    if (filter.reject_rim && ((binding.boundary_edges & on_edges) ||
        (std::popcount(on_edges) == 2 && (binding.boundary_vertices & (~on_edges & 7u)))))
        return {};
    const ScalpPin pin{hit->ref.face, weights, scalp_pin_uv(s, hit->ref.face, weights)};
    const auto position = scalp_pin_position(s, pin);
    const auto side = local_sheet_side(p, position, hit->normal);
    const auto distance = length(p - position);
    if (side < -filter.backface_tolerance || distance > reach)
        return {};
    return ExplicitScalpProjection{pin, position, hit->normal, distance, side};
}

namespace {
float scalp_interpolant(float a, float b, float c, Vec3f w) noexcept {
    // Normalize in double to keep even extreme finite inputs within the convex hull.
    return float((double(a) * w.x + double(b) * w.y + double(c) * w.z) / (double(w.x) + w.y + w.z));
}
Vec3f scalp_interpolant(const std::vector<Vec3f> &vertices, Triangle t, Vec3f w) noexcept {
    const auto a = vertices[t[0]], b = vertices[t[1]], c = vertices[t[2]];
    return {scalp_interpolant(a.x, b.x, c.x, w), scalp_interpolant(a.y, b.y, c.y, w),
            scalp_interpolant(a.z, b.z, c.z, w)};
}
} // namespace

Vec2f scalp_pin_uv(const ScalpSurface &s, ScalpFaceId face, Vec3f w) noexcept {
    const auto &t = s.mesh.triangles[face];
    const auto a = s.vertex_uv[t[0]], b = s.vertex_uv[t[1]], c = s.vertex_uv[t[2]];
    return {scalp_interpolant(a.x, b.x, c.x, w), scalp_interpolant(a.y, b.y, c.y, w)};
}

float local_sheet_side(Vec3f point, Vec3f seat, Vec3f normal) noexcept {
    return dot(point - seat, normal);
}

std::optional<ScalpPin> pin_to_scalp(const ScalpSurface &s, Vec3f p, float max_reach) {
    const auto any_face = [](FaceId) { return true; };
    const auto h = s.is_explicit ? nearest<true, true>(s.mesh, s.bvh, p, max_reach, any_face)
                                 : nearest<false, true>(s.mesh, s.bvh, p, max_reach, any_face);
    if (!h)
        return {};
    const auto t = s.mesh.triangles[h->ref.face];
    const auto b = h->ref.barycentric;
    auto w = Vec3f{std::max(0.f, b.x), std::max(0.f, b.y), std::max(0.f, b.z)};
    w = w * (1.f / (w.x + w.y + w.z));
    Vec2f uv{};
    if (s.is_explicit) {
        uv = scalp_pin_uv(s, h->ref.face, w);
    } else {
        for (int k = 0; k < 3; ++k) {
            uv.x += s.vertex_uv[t[k]].x * axis(w, k);
            uv.y += s.vertex_uv[t[k]].y * axis(w, k);
        }
    }
    return ScalpPin{h->ref.face, w, uv};
}
Vec3f scalp_pin_position(const ScalpSurface &s, const ScalpPin &pin) noexcept {
    if (pin.triangle < 0 || static_cast<std::size_t>(pin.triangle) >= s.mesh.triangles.size())
        return {};
    if (s.is_explicit)
        return scalp_interpolant(s.mesh.vertices, s.mesh.triangles[pin.triangle], pin.barycentric);
    return position(s.mesh, pin.triangle, pin.barycentric);
}
Vec3f explicit_scalp_world_pin_position(const ScalpSurface &s, const ScalpPin &pin) noexcept {
    return scalp_interpolant(s.world_vertices, s.mesh.triangles[pin.triangle], pin.barycentric);
}
CrownPartKnot PartingProfile::at(float x) const noexcept {
    if (knots.empty())
        return {x, offset_y + slope * x, 0.f};
    if (x <= knots.front().x)
        return knots.front();
    if (x >= knots.back().x)
        return knots.back();
    const auto it = std::upper_bound(knots.begin(), knots.end(), x,
        [](float x, CrownPartKnot knot) { return x < knot.x; });
    const auto &a = *(it - 1), &b = *it;
    const float t = (x - a.x) / (b.x - a.x);
    return {x, std::lerp(a.y, b.y, t), std::lerp(a.z, b.z, t)};
}

bool on_part(const SourceAnalysis &s, Vec3f p) noexcept {
    const auto &part = s.parting;
    if (!part.split() || p.x < part.knots.front().x || p.x > part.knots.back().x)
        return false;
    const float z = part.at(p.x).z;
    const float r = s.cranial.skull_radius;
    return p.z >= z - std::max(.12f * r, s.frame.scene_mm(10.f)) && p.z <= z + .26f * r;
}

bool crosses_part(const SourceAnalysis &s, Vec3f a, Vec3f b) noexcept {
    if (!s.parting.split() || std::max(a.x, b.x) < s.parting.knots.front().x ||
        std::min(a.x, b.x) > s.parting.knots.back().x ||
        std::max(a.z, b.z) < s.cranial.head_center.z + .64f * s.cranial.skull_radius)
        return false;
    const float left = s.parting.distance(a), right = s.parting.distance(b);
    if (left * right >= 0.f)
        return false;
    return on_part(s, a + (b - a) * (left / (left - right)));
}

bool aperture_zone(const SourceAnalysis &s, Vec3f p) noexcept {
    const auto d = p - s.cranial.head_center;
    const float r = s.cranial.skull_radius;
    return d.x > .12f * r && std::abs(d.y) < .84f * r && d.z > -1.48f * r &&
           p.z < s.cavity.brow_hem_z + .12f * r;
}
bool crosses_cavity(const SourceAnalysis &s, Vec3f a, Vec3f b) {
    if (s.cavity_barrier_bvh.nodes.empty())
        return false;
    auto d = b - a;
    float len = length(d);
    if (len <= 1e-8f)
        return false;
    const float eps = std::min(len * .001f, 1e-6f);
    d = d * (1 / len);
    return ray_any_hit(s.mesh, s.cavity_barrier_bvh, a + d * eps, d, len - 2 * eps);
}

namespace {
SurfaceCloud make_cloud(std::vector<SurfaceSample> samples, unsigned threads) {
    SurfaceCloud cloud{std::move(samples), {}};
    const auto n = cloud.samples.size();
    cloud.nodes.resize(n);
    if (!n)
        return cloud;
    std::vector<unsigned> order(n);
    std::iota(order.begin(), order.end(), 0u);
    struct Task {
        std::size_t begin, end, node;
        int axis;
    };
    auto split = [&](Task t) {
        const auto mid = (t.begin + t.end) / 2;
        std::nth_element(order.begin() + t.begin, order.begin() + mid, order.begin() + t.end,
                         [&](unsigned a, unsigned b) {
                             return std::pair{axis(cloud.samples[a].position, t.axis), a} <
                                    std::pair{axis(cloud.samples[b].position, t.axis), b};
                         });
        auto left = t.node + 1, right = left + mid - t.begin;
        cloud.nodes[t.node] = {order[mid], mid > t.begin ? static_cast<int>(left) : -1,
                               mid + 1 < t.end ? static_cast<int>(right) : -1, static_cast<unsigned>(t.axis)};
        return std::array<Task, 2>{
            {{t.begin, mid, left, (t.axis + 1) % 3}, {mid + 1, t.end, right, (t.axis + 1) % 3}}};
    };
    std::vector<Task> tasks{{0, n, 0, 0}};
    while (tasks.size() < 32 && tasks.front().end - tasks.front().begin > 8192) {
        std::vector<Task> next(tasks.size() * 2);
        parallel(
            tasks.size(), threads,
            [&](std::size_t i) {
                auto kids = split(tasks[i]);
                next[2 * i] = kids[0];
                next[2 * i + 1] = kids[1];
            },
            1);
        tasks.swap(next);
    }
    auto descend = [&](auto &&self, Task t) -> void {
        if (t.end > t.begin)
            for (auto child : split(t))
                self(self, child);
    };
    parallel(tasks.size(), threads, [&](std::size_t i) { descend(descend, tasks[i]); }, 1);
    return cloud;
}

struct Component {
    Aabb box = empty_box();
    double area{}, round_area{}, rear_area{}, upper_area{}, upper_round_area{}, upper_back_area{};
    Aabb upper = empty_box(), throat = empty_box(), shoulders = empty_box();
    unsigned faces{};
    bool closed{true};
    int material{-2};
};
std::vector<Component> components(SourceAnalysis &s) {
    for (auto &f : s.faces)
        f.component = -1;
    std::vector<Component> groups;
    std::vector<FaceId> queue;
    for (FaceId f = 0; f < static_cast<FaceId>(s.faces.size()); ++f) {
        auto &face = s.faces[f];
        if (face.classification != FaceClass::exterior || face.component >= 0)
            continue;
        auto id = static_cast<int>(groups.size());
        auto &g = groups.emplace_back();
        face.component = id;
        queue.assign(1, f);
        while (!queue.empty()) {
            const auto here = queue.back();
            queue.pop_back();
            auto &info = s.faces[here];
            ++g.faces;
            g.area += info.twice_area;
            const auto tri = s.mesh.triangles[here];
            for (int k = 0; k < 3; ++k) {
                include(g.box, s.mesh.vertices[tri[k]]);
                auto twin = s.topology.twin[3 * here + k];
                if (twin < 0) {
                    g.closed = false;
                    continue;
                }
                auto &neighbor = s.faces[twin / 3];
                if (neighbor.component >= 0 || neighbor.classification != FaceClass::exterior)
                    continue;
                neighbor.component = id;
                queue.push_back(twin / 3);
            }
        }
    }
    return groups;
}
float quantile(std::vector<float> values, float fraction) {
    if (values.empty())
        return 0;
    auto at = values.begin() + static_cast<std::ptrdiff_t>(static_cast<double>(values.size() - 1) * fraction);
    std::nth_element(values.begin(), at, values.end());
    return *at;
}
CanonicalFrame rough_frame(const MeshView &source, const SolveOptions &o) {
    const auto count = source.world_positions_xyz.size() / 3;
    if (!count || source.triangle_indices.empty())
        throw SolveError(MTG_NO_GROOM, "The source mesh has no triangles");
    std::vector<Vec3f> sample;
    std::array<std::vector<float>, 3> coord;
    auto n = std::min<std::size_t>(count, 65536);
    for (std::size_t i = 0; i < n; ++i) {
        auto k = 3 * static_cast<std::size_t>((static_cast<std::uint64_t>(i) * count) / n);
        const auto p = source.world_positions_xyz.subspan(k, 3);
        sample.push_back({p[0], p[1], p[2]});
        for (int j = 0; j < 3; ++j)
            coord[j].push_back(p[j]);
    }
    float top = quantile(coord[2], .995f);
    float width = .5f * ((quantile(coord[0], .98f) - quantile(coord[0], .02f)) +
                         (quantile(coord[1], .98f) - quantile(coord[1], .02f)));
    for (int pass = 0; pass < 3; ++pass) {
        std::vector<float> x, y;
        for (auto p : sample)
            if (p.z >= top - .58f * width) {
                x.push_back(p.x);
                y.push_back(p.y);
            }
        if (x.size() < 6)
            break;
        auto wx = quantile(x, .98f) - quantile(x, .02f), wy = quantile(y, .98f) - quantile(y, .02f);
        if (wx + wy <= 0 || wx + wy < .45f * width)
            break;
        width = .5f * (wx + wy);
        coord[0].swap(x);
        coord[1].swap(y);
    }
    if (!(width > 0))
        throw SolveError(MTG_NO_GROOM, "The proximal crown has zero width");
    double scale = static_cast<double>(width) / .68;
    return {{(static_cast<double>(quantile(coord[0], .02f)) + quantile(coord[0], .98f)) * .5,
             (static_cast<double>(quantile(coord[1], .02f)) + quantile(coord[1], .98f)) * .5,
             top - .328 * scale},
            scale,
            o.meters_per_world_unit,
            o.front_axis == MTG_FRONT_AUTO ? MtgFrontAxis(MTG_FRONT_POS_X) : o.front_axis,
            1.f};
}
CanonicalMesh canonical_mesh(const MeshView &input, const CanonicalFrame &frame, unsigned threads) {
    CanonicalMesh out;
    out.vertices.resize(input.world_positions_xyz.size() / 3);
    out.triangles.resize(input.triangle_indices.size() / 3);
    parallel(out.vertices.size(), threads, [&](std::size_t i) {
        const auto p = input.world_positions_xyz.subspan(3 * i, 3);
        out.vertices[i] = frame.canonical_position({p[0], p[1], p[2]});
    });
    parallel(out.triangles.size(), threads, [&](std::size_t i) {
        std::copy_n(input.triangle_indices.data() + 3 * i, 3, out.triangles[i].begin());
    });
    return out;
}
std::vector<FaceId> measure_faces(const CanonicalMesh &mesh, std::vector<FaceInfo> &info, unsigned threads) {
    info.resize(mesh.triangles.size());
    parallel(info.size(), threads, [&](std::size_t i) {
        const auto n = face_cross(mesh, static_cast<int>(i));
        auto &f = info[i];
        f.twice_area = length(n);
        if (f.twice_area > 1e-16f) {
            f.normal = n * (1 / f.twice_area);
            f.classification = FaceClass::exterior;
        }
    });
    std::vector<FaceId> ids;
    ids.reserve(info.size());
    for (std::size_t i = 0; i < info.size(); ++i)
        if (info[i].classification == FaceClass::exterior)
            ids.push_back(static_cast<int>(i));
    return ids;
}
void resolve_front(SourceAnalysis &s, TriangleBvh &tree, std::vector<FaceId> &face_ids, unsigned threads) {
    // Multiple interior origins suppress isolated flyaways. Beyond a solid insert,
    // a second outward query can still see a genuine opening or a distant wall.
    constexpr std::array<Vec3f, 4> fronts{{{1, 0, 0}, {-1, 0, 0}, {0, 1, 0}, {0, -1, 0}}};
    constexpr std::array<MtgFrontAxis, 4> modes{MTG_FRONT_POS_X, MTG_FRONT_NEG_X, MTG_FRONT_POS_Y,
                                                MTG_FRONT_NEG_Y};
    std::array<float, 4> scores{};
    for (int k = 0; k < 4; ++k) {
        auto f = fronts[k], l = Vec3f{-f.y, f.x, 0};
        float sum = 0, weights = 0;
        for (int j = -6; j <= 6; ++j)
            for (int h = 0; h < 16; ++h) {
                float angle = static_cast<float>(j) * .082f, down = .02f + static_cast<float>(h) * .064f;
                auto d = (f * std::cos(angle) + l * std::sin(angle)) * std::cos(down) +
                         Vec3f{0, 0, -std::sin(down)};
                float w = std::cos(angle) * (.4f + down);
                std::array<float, 3> escape{};
                for (int i = 0; i < 3; ++i) {
                    Vec3f p = l * (static_cast<float>(i - 1) * .037f);
                    auto hit = ray_cast(s.mesh, tree, p, d, 2.f);
                    if (hit && hit->distance < .40f && dot(hit->normal, d) > .40f) {
                        // Leaving a closed core: check for a separate shell past it.
                        const auto beyond =
                            ray_cast(s.mesh, tree, hit->position + d * .0008f, d, 1.6f, hit->ref.face);
                        escape[i] = beyond ? .06f : .75f;
                    } else
                        escape[i] = hit ? .18f * saturate((hit->distance - .42f) / .22f) : 1.f;
                }
                std::sort(escape.begin(), escape.end());
                sum += escape[1] * w;
                weights += w;
            }
        scores[k] = sum / weights;
    }
    std::array<int, 4> ids{0, 1, 2, 3};
    std::stable_sort(ids.begin(), ids.end(), [&](int a, int b) { return scores[a] > scores[b]; });
    auto margin = scores[ids[0]] - scores[ids[1]];
    if (margin < .065f) {
        if (!s.strips.empty()) {
            // Chart directions do not need a facial aperture. Leave an
            // ambiguous card-only frame unrotated with zero confidence.
            s.frame.front_confidence = 0.f;
            return;
        }
        throw SolveError(MTG_AMBIGUOUS_FRONT, "Facial aperture is ambiguous; select the world front axis");
    }
    s.frame.front_axis = modes[ids[0]];
    s.frame.front_confidence = saturate(margin);
    if (ids[0] == 0)
        return;
    parallel(s.mesh.vertices.size(), threads,
             [&](std::size_t i) { s.mesh.vertices[i] = s.frame.canonical_direction(s.mesh.vertices[i]); });
    // Re-measure face areas/normals and rebuild the BVH in the resolved
    // canonical frame so face_cross/length (which are not invariant under
    // X<->Y swaps when FMA contraction is enabled on ARM64), binary nodes,
    // BVH4 SIMD bounds, leaf_tris, root_bounds, and primitive leaf order are
    // bit-for-bit identical to solving with an explicit front_axis.
    face_ids = measure_faces(s.mesh, s.faces, threads);
    tree = make_bvh(s.mesh, face_ids, threads);
}
void fit_head(SourceAnalysis &s, const TriangleBvh &shell) {
    std::vector<float> rx, ry, rz;
    for (int k = 0; k < 64; ++k) {
        const float phi = 2 * pi * static_cast<float>(k) / 64;
        for (float elevation : {.32f, .65f, 1.08f}) {
            const Vec3f d{std::cos(phi) * std::cos(elevation), std::sin(phi) * std::cos(elevation),
                          std::sin(elevation)};
            const auto h = ray_cast(s.mesh, shell, {}, d, .65f);
            if (!h || h->distance < .14f || (dot(h->normal, d) < -.95f && h->distance < .20f))
                continue;
            (elevation > 1 ? rz : (std::abs(d.x) > std::abs(d.y) ? rx : ry)).push_back(h->distance);
        }
    }
    auto radius = [](const std::vector<float> &r, float fallback) {
        return r.size() < 4 ? fallback : std::clamp(quantile(r, .35f) * .88f, .16f, .40f);
    };
    const auto primary_x = radius(rx, .26f);
    const auto primary_y = radius(ry, .245f);
    const auto primary_z = radius(rz, .29f);

    // Only rescue a demonstrably collapsed fit: one lateral axis has hit the
    // hard .16f floor while the orthogonal/vertical probes are also sparse.
    // Healthy meshes never enter the reverse-ray pass, preserving their fitted
    // head radii bit-for-bit.
    const bool collapsed_inner_curl = primary_x <= .19f && rx.size() < 20 && (ry.size() < 8 || rz.size() < 4);
    if (!collapsed_inner_curl) {
        s.cranial.head_radii = {primary_x, primary_y, primary_z};
        s.cranial.skull_radius = .5f * (primary_x + primary_y);
        s.cranial.crown_center = {0, 0, primary_z};
        return;
    }

    std::vector<float> ox, oy, oz;
    for (int k = 0; k < 64; ++k) {
        const float phi = 2 * pi * static_cast<float>(k) / 64;
        for (float elevation : {.32f, .65f, 1.08f}) {
            const Vec3f d{std::cos(phi) * std::cos(elevation), std::sin(phi) * std::cos(elevation),
                          std::sin(elevation)};
            const auto h = ray_cast(s.mesh, shell, {}, d, .65f);
            const auto outer = ray_cast(s.mesh, shell, d * .65f, d * -1.f, .65f);
            const float reverse_distance = outer ? .65f - outer->distance : 0.f;
            const float measured = std::max(h ? h->distance : 0.f, reverse_distance);
            if ((!h && !outer) || measured < .14f || (h && dot(h->normal, d) < -.95f && h->distance < .20f))
                continue;
            (elevation > 1 ? oz : (std::abs(d.x) > std::abs(d.y) ? ox : oy)).push_back(measured);
        }
    }
    const float sparse = (ox.size() < 48 || oy.size() < 48) ? 1.06f : 1.f;
    s.cranial.head_radii = {radius(ox, primary_x) * sparse, radius(oy, primary_y) * sparse, radius(oz, primary_z)};
    s.cranial.skull_radius = .5f * (s.cranial.head_radii.x + s.cranial.head_radii.y);
    s.cranial.crown_center = {0, 0, s.cranial.head_radii.z};
}

// Sample in geometric space. A closed, approximately ellipsoidal component must
// have a rear surface as well as a face. A dark texel alone cannot remove a bang.
bool nested_in_canopy(const SourceAnalysis &s, const TriangleBvh &raw, const Component &g, int component) {
    // A smooth external dome can satisfy the same ellipsoid fit as a mannequin.
    // Look for a distinct outer sheet above and behind the proposed insert.
    const auto center = (g.box.min + g.box.max) * .5f;
    const auto radii = (g.box.max - g.box.min) * .5f;
    unsigned enclosed = 0;
    for (Vec3f axis_dir : std::array<Vec3f, 7>{{{0, 0, 1},
                                                {-.5f, 0, 1},
                                                {-1, 0, .3f},
                                                {0, 1, .6f},
                                                {0, -1, .6f},
                                                {-.4f, 1, 0},
                                                {-.4f, -1, 0}}}) {
        const auto d = unit(axis_dir);
        const float bound = std::abs(d.x) * radii.x + std::abs(d.y) * radii.y + std::abs(d.z) * radii.z;
        const auto probe = center + d * (bound + .6f * s.cranial.skull_radius);
        auto hit = ray_cast(s.mesh, raw, probe, d * (-1), bound + .6f * s.cranial.skull_radius);
        if (hit && s.faces[hit->ref.face].component != component && dot(hit->normal, d) > .15f)
            ++enclosed;
    }
    return enclosed >= 3;
}
void classify(const MeshView &view, SourceAnalysis &s, const SolveOptions &o, const TriangleBvh &raw,
              std::vector<Component> &groups) {
    const float r = s.cranial.skull_radius;
    std::vector<double> material_area(view.materials.size());
    // A bust often has an open crop at the shoulders. Fit its cranium separately
    // from the throat and require a widening below the throat before removal.
    for (std::size_t i = 0; i < s.faces.size(); ++i) {
        const auto &f = s.faces[i];
        if (f.component < 0)
            continue;
        auto p = position(s.mesh, static_cast<FaceId>(i));
        auto &g = groups[f.component];
        if (p.z > -.82f * r)
            include(g.upper, p);
        else if (p.z > -1.6f * r && p.z < -1.05f * r)
            include(g.throat, p);
        else if (p.z < -1.8f * r)
            include(g.shoulders, p);
    }
    for (std::size_t i = 0; i < s.faces.size(); ++i) {
        const auto &face = s.faces[i];
        if (face.component < 0)
            continue;
        auto &g = groups[face.component];
        const int mat = view.triangle_material_slot.empty() ? (view.materials.empty() ? -1 : 0)
                                                            : view.triangle_material_slot[i];
        if (mat >= 0)
            material_area[mat] += face.twice_area;
        if (g.material == -2)
            g.material = mat;
        else if (mat != g.material)
            g.material = -1;
        const auto point = position(s.mesh, static_cast<FaceId>(i));
        if (point.z > -.82f * r && g.upper.min.x < g.upper.max.x) {
            auto half = (g.upper.max - g.upper.min) * .5f;
            auto offset = point - (g.upper.max + g.upper.min) * .5f;
            if (std::min({half.x, half.y, half.z}) > .35f * r) {
                g.upper_area += face.twice_area;
                Vec3f ell{offset.x / half.x, offset.y / half.y, offset.z / half.z};
                if (std::abs(length(ell) - 1) < .22f &&
                    dot(face.normal, unit({ell.x / half.x, ell.y / half.y, ell.z / half.z})) > .72f) {
                    g.upper_round_area += face.twice_area;
                    if (ell.x < -.45f)
                        g.upper_back_area += face.twice_area;
                }
            }
        }
        auto center = (g.box.min + g.box.max) * .5f, rad = (g.box.max - g.box.min) * .5f;
        if (std::min({rad.x, rad.y, rad.z}) < .1f * r)
            continue;
        auto d = position(s.mesh, static_cast<int>(i)) - center;
        Vec3f q{d.x / rad.x, d.y / rad.y, d.z / rad.z};
        if (std::abs(length(q) - 1) < .16f &&
            dot(face.normal, unit({q.x / rad.x, q.y / rad.y, q.z / rad.z})) > .78f) {
            g.round_area += face.twice_area;
            if (q.x < -.5f)
                g.rear_area += face.twice_area;
        }
    }
    int main_material = material_area.empty()
                            ? -1
                            : static_cast<int>(std::max_element(material_area.begin(), material_area.end()) -
                                               material_area.begin());
    std::vector<FaceClass> whole(groups.size(), FaceClass::exterior);
    for (std::size_t i = 0; i < groups.size(); ++i) {
        const auto &g = groups[i];
        auto c = (g.box.min + g.box.max) * .5f, d = g.box.max - g.box.min;
        if (g.upper_area > r * r && g.upper.min.x < g.upper.max.x && g.throat.min.x < g.throat.max.x &&
            g.shoulders.min.x < g.shoulders.max.x && g.upper_round_area > .68 * g.upper_area &&
            g.upper_back_area > .08 * g.upper_area) {
            auto u = g.upper.max - g.upper.min, t = g.throat.max - g.throat.min,
                 b = g.shoulders.max - g.shoulders.min;
            if (u.y > 1.1f * r && u.y < 2.8f * r && t.y < .77f * u.y && b.y > 1.45f * t.y &&
                std::abs(g.upper.min.y + g.upper.max.y) < .65f * r) {
                Component cap;
                cap.box = g.upper;
                if (nested_in_canopy(s, raw, cap, static_cast<int>(i))) {
                    whole[i] = FaceClass::mannequin;
                    continue;
                }
            }
        }
        if (g.closed && std::abs(c.y) < .36f * r && c.x > -.4f * r && c.x < 1.35f * r &&
            std::abs(c.z) < .95f * r && std::min({d.x, d.y, d.z}) > r * .9f &&
            std::max({d.x, d.y, d.z}) < 3.1f * r && g.round_area > .76 * g.area &&
            g.rear_area > .09 * g.area && nested_in_canopy(s, raw, g, static_cast<int>(i)))
            whole[i] = FaceClass::mannequin;
        else if (g.closed && std::abs(c.y) < .4f * r && std::abs(c.x) < .65f * r && g.box.max.z < -.32f * r &&
                 d.x < 1.42f * r && d.y < 1.42f * r && std::min(d.x, d.y) > .38f * r &&
                 g.box.min.z < -1.15f * r)
            whole[i] = FaceClass::neck_plug;
        else if (g.closed && g.material >= 0 && g.material != main_material && d.z < .3f * r &&
                 d.y > .55f * r && d.x > .55f * r && d.z < .32f * std::min(d.x, d.y) && c.z > .6f * r &&
                 std::abs(c.y) < .35f * r && g.round_area < .48 * g.area)
            whole[i] = FaceClass::accessory;
    }
    parallel(s.faces.size(), o.thread_count, [&](std::size_t i) {
        auto &face = s.faces[i];
        if (face.component < 0)
            return;
        face.classification = whole[face.component];
        if (face.classification != FaceClass::exterior)
            return;
        const auto id = static_cast<int>(i);
        const auto p = position(s.mesh, id), n = face.normal;
        const float radius = length(p);
        if (radius < 1e-6f || std::abs(p.y) > 1.10f * r || p.z > .72f * r || p.z < -2.3f * r)
            return;
        const auto radial = p * (1 / radius);
        float facing = dot(radial, n);
        const bool central = std::abs(p.y) < .72f * r && p.x > -.22f * r && p.x < 1.1f * r;
        const auto piece_extent = groups[face.component].box.max - groups[face.component].box.min;
        if (std::min(piece_extent.x, piece_extent.y) < .21f * r && piece_extent.z > .65f * r)
            return;
        if (p.z < -.70f * r && central && std::hypot(p.x, p.y) < .72f * r && std::abs(n.z) > .84f) {
            const Vec3f origin{0, 0, p.z + .14f * r};
            unsigned sides = 0;
            for (Vec3f d : std::array<Vec3f, 4>{{{1, 0, 0}, {-1, 0, 0}, {0, 1, 0}, {0, -1, 0}}}) {
                auto wall = ray_cast(s.mesh, raw, origin, d, .80f * r);
                if (wall && wall->distance > .15f * r && dot(wall->normal, d) > .50f)
                    ++sides;
            }
            if (sides >= 3) {
                face.classification = FaceClass::neck_plug;
                return;
            }
        }
        if (facing < -.18f && (radius < 1.6f * r || (p.z < -r && std::hypot(p.x, p.y) < r))) {
            float distance = 2.4f * r;
            auto outer = ray_cast(s.mesh, raw, p + radial * distance, radial * (-1), distance - .003f, id);
            const float gap = outer ? distance - outer->distance : 0;
            if (gap > .085f * r && !(p.x < -.12f * r && p.z < -.8f * r && gap < .25f * r)) {
                auto inner = ray_cast(s.mesh, raw, p - radial * .001f, radial * (-1),
                                      std::min(radius * .9f, .34f * r), id);
                if (!inner && (central || facing < -.36f)) {
                    face.classification = FaceClass::cavity;
                    return;
                }
            }
        }
        if (!central || p.z > .22f * r || p.x < .04f * r || n.x < .36f ||
            (view.materials.empty() && view.colors_rgba.empty()))
            return;
        // Require measured pigment and an inset below an independently observed fringe.
        auto rgb = sample_base_color(view, {id, mid_bary}, LinearRgb{1, 1, 1});
        auto [lo, hi] = std::minmax_element(rgb.begin(), rgb.end());
        if (.2126f * rgb[0] + .7152f * rgb[1] + .0722f * rgb[2] > .22f || *hi - *lo > .12f)
            return;
        auto brow = ray_cast(s.mesh, raw, {2 * r, p.y, p.z + .55f * r}, {-1, 0, 0}, 2 * r);
        if (brow && brow->position.x > p.x + .25f * r && radius < .93f * r)
            face.classification = FaceClass::cavity;
    });
}

// The global head fit also encloses the attached part of a mannequin or wig
// lining. Resolve the lower forehead separately, using frontal depth and the
// contrast between the fringe and any matte anatomy within the aperture.
void classify_aperture(const MeshView &view, SourceAnalysis &s, const TriangleBvh &raw, const SolveOptions &o) {
    constexpr int columns = 96, rows = 96;
    const float r = s.cranial.skull_radius;
    auto &cav = s.cavity;
    auto pigment = [&](SurfaceRef ref) {
        auto rgb = sample_base_color(view, ref, LinearRgb{1.f, 1.f, 1.f});
        return std::pair{.2126f * rgb[0] + .7152f * rgb[1] + .0722f * rgb[2],
                         *std::max_element(rgb.begin(), rgb.end()) - *std::min_element(rgb.begin(), rgb.end())};
    };
    const auto bounds = raw.nodes.front().bounds;
    auto front = [&](float y, float z) {
        return ray_cast(s.mesh, raw, {bounds.max.x + .05f * r, y, z}, {-1, 0, 0},
                        bounds.max.x + .23f * r);
    };
    std::vector<float> crest, pigment_samples;
    for (int y = -8; y <= 8; ++y)
        for (int z = 0; z <= 22; ++z) {
            auto hit = front(r * float(y) / 15, r * (-.24f + .058f * float(z)));
            if (hit && hit->normal.x > .26f && hit->position.x > .24f * r &&
                s.faces[hit->ref.face].classification == FaceClass::exterior) {
                crest.push_back(hit->position.x);
                pigment_samples.push_back(pigment(hit->ref).first);
            }
        }
    cav.forehead_x = crest.size() >= 12 ? quantile(std::move(crest), .84f) : r;
    cav.aperture_x = std::max(.18f * r, cav.forehead_x - .46f * r);
    if (pigment_samples.size() < 12)
        return;
    const auto hair_luma = quantile(std::move(pigment_samples), .72f);
    const auto matte = [hair_luma](std::pair<float, float> color) {
        return color.first < std::min(.22f, .38f * hair_luma) && color.second < .13f;
    };
    const float half_width = .96f * r;
    auto y_at = [&](int col) { return std::lerp(-half_width, half_width, (float(col) + .5f) / columns); };
    auto col_at = [&](float y) {
        return std::clamp(int((y / half_width + 1) * (.5f * columns)), 0, columns - 1);
    };
    std::array<float, columns> lip, arch;
    lip.fill(INFINITY);
    parallel(lip.size(), o.thread_count, [&](std::size_t k) {
        const auto y = y_at(int(k));
        for (int i = 0; i < rows; ++i) {
            const float z = r * std::lerp(-1.55f, .92f, float(i) / (rows - 1));
            const auto hit = front(y, z);
            if (hit && hit->position.x >= cav.aperture_x && hit->normal.x > .075f &&
                s.faces[hit->ref.face].classification == FaceClass::exterior && !matte(pigment(hit->ref))) {
                lip[k] = z;
                break;
            }
        }
    }, 4);
    std::vector<float> seen;
    for (auto z : lip)
        if (std::isfinite(z))
            seen.push_back(z);
    if (seen.size() < columns / 4)
        return;
    cav.brow_hem_z = quantile(std::move(seen), .64f);
    for (int k = 0; k < columns; ++k) {
        std::vector<float> window;
        for (int j = std::max(0, k - 6); j <= std::min(columns - 1, k + 6); ++j)
            if (std::isfinite(lip[j]))
                window.push_back(lip[j]);
        arch[k] = window.size() >= 4 ? quantile(std::move(window), .76f) : cav.brow_hem_z;
    }
    parallel(s.faces.size(), o.thread_count, [&](std::size_t i) {
        auto &face = s.faces[i];
        if (face.classification != FaceClass::exterior)
            return;
        const auto p = position(s.mesh, FaceId(i));
        if (std::abs(p.y) > 1.02f * r || p.x < -.30f * r || p.x > cav.forehead_x + .20f * r ||
            p.z > cav.brow_hem_z + .45f * r || p.z < -1.92f * r)
            return;
        const int col = col_at(p.y);
        if (p.z > arch[col] + .16f * r)
            return;
        const bool forward = face.normal.x > .07f && p.x > cav.aperture_x && p.z >= lip[col] - .045f * r;
        const auto color = pigment({FaceId(i), mid_bary});
        if (matte(color) && p.x > -.16f * r && p.z < arch[col] + .09f * r &&
            (p.x < cav.aperture_x + .04f * r || p.z < lip[col] - .045f * r)) {
            face.classification = face.normal.x >= -.12f ? FaceClass::mannequin : FaceClass::cavity;
            return;
        }
        if (forward)
            return;
        const float inset = cav.aperture_x - p.x;
        const float facing = dot(unit({p.x, p.y, 0}), face.normal);
        const bool central = std::abs(p.y) < .64f * r;
        const bool below_arch = p.z < arch[col] + .055f * r;
        // A thin hanging lateral cheek/bang lock curving past the aperture edge
        // has an outward-facing front wall backed closely by its own opposing
        // wall. A mannequin face or wig cavity has no such thin back wall.
        const bool thin_lock = p.x > .15f * r && std::abs(p.y) > .35f * r && facing > .10f && [&] {
            const auto back = ray_cast(s.mesh, raw, p - face.normal * (.002f * r), face.normal * -1.f,
                                       .24f * r, FaceId(i));
            return back && dot(back->normal, face.normal) < -.25f;
        }();
        if (!thin_lock && below_arch && inset > .025f * r &&
            ((central && p.x > -.12f * r) || (facing < -.20f && p.x > -.26f * r)))
            face.classification = FaceClass::cavity;
    });
}

} // namespace

SurfaceCloud build_surface_cloud(std::vector<SurfaceSample> samples) {
    return make_cloud(std::move(samples), 1);
}

PlaneSupport compatible_plane(const SourceAnalysis &s, Vec3f p, float max_distance,
                              const SurfaceFilter &filter) {
    const auto &c = s.exterior_cloud;
    PlaneSupport fit;
    if (c.nodes.empty() || !(max_distance >= 0))
        return fit;
    struct Candidate {
        float d2;
        unsigned id;
    };
    std::array<Candidate, 12> best{};
    std::size_t count = 0;
    float limit = max_distance * max_distance;
    auto search = [&](auto &&self, int node) -> void {
        if (node < 0)
            return;
        const auto &kd = c.nodes[node];
        const auto &q = c.samples[kd.sample];
        auto delta = p - q.position;
        float split = axis(delta, static_cast<int>(kd.axis));
        const int near = split < 0 ? kd.left : kd.right, far = split < 0 ? kd.right : kd.left;
        const float d2 = dot(delta, delta);
        if (d2 <= limit && accepts(s.faces[q.ref.face], q.ref.face, filter) &&
            (filter.min_normal_dot <= -1 || dot(q.normal, filter.normal) >= filter.min_normal_dot)) {
            std::size_t k = 0;
            while (k < count && std::pair{best[k].d2, best[k].id} < std::pair{d2, kd.sample})
                ++k;
            if (k < best.size()) {
                count = std::min(count + 1, best.size());
                std::move_backward(best.begin() + k, best.begin() + count - 1, best.begin() + count);
                best[k] = {d2, kd.sample};
                if (count == best.size())
                    limit = best.back().d2;
            }
        }
        self(self, near);
        if (split * split <= limit)
            self(self, far);
    };
    search(search, 0);
    // Sparse coarse meshes can have a supported query far from any sampled
    // centroid. Use the exact filtered triangle foot in that case.
    auto exact_plane = [&]() {
        PlaneSupport result;
        auto hit = nearest_exterior(s, p, max_distance, filter);
        if (hit) {
            result.ref = hit->ref;
            result.foot = hit->position;
            result.normal = hit->normal;
            result.signed_gap = dot(p - hit->position, hit->normal);
            auto distance = hit->distance / std::max(s.frame.canonical_mm(5.5), 1e-9f);
            result.confidence = std::exp(-distance * distance);
        }
        return result;
    };
    if (count == 0)
        return exact_plane();
    const auto &first = c.samples[best[0].id];
    float d0 = std::sqrt(best[0].d2), sum = 0;
    const auto expected = filter.min_normal_dot <= -1 ? first.normal : filter.normal;
    const float local = std::max(1e-9f, s.frame.canonical_mm(.85)),
                reach = std::max(1e-9f, s.frame.canonical_mm(5.5));
    for (std::size_t i = 0; i < count; ++i) {
        const auto &q = c.samples[best[i].id];
        if (s.faces[q.ref.face].component != s.faces[first.ref.face].component)
            continue;
        float facing = dot(q.normal, expected);
        float rel = (std::sqrt(best[i].d2) - d0) / local;
        float w = saturate((facing - .60f) / .28f) * std::exp(-rel * rel - best[i].d2 / (reach * reach));
        fit.foot = fit.foot + q.position * w;
        fit.normal = fit.normal + q.normal * w;
        sum += w;
    }
    if (sum <= 1e-10f)
        return exact_plane();
    fit.ref = first.ref;
    fit.foot = fit.foot * (1 / sum);
    fit.normal = unit(fit.normal);
    fit.signed_gap = dot(p - fit.foot, fit.normal);
    const float u = saturate(sum / 1.25f);
    fit.confidence = u * u * (3 - 2 * u);
    return fit;
}
namespace {
using HeadClock = std::chrono::steady_clock;
struct HeadTimings {
    double ingest{}, topology{}, bvh{}, scalp{};
};
thread_local HeadTimings head_timings;

double head_elapsed(HeadClock::time_point start) {
    return std::chrono::duration<double, std::milli>(HeadClock::now() - start).count();
}

std::optional<SurfaceHit> head_exit(const MeshBarrier &head, Vec3f p) {
    if (!head.closed_oriented || box_distance2(head.bvh.nodes.front().bounds, p) > 0.f)
        return {};
    static const auto direction = unit({.37139f, .52473f, .76623f});
    const auto hit = ray_cast(head.mesh, head.bvh, p, direction, inf);
    return hit && dot(direction, hit->normal) > 0.f ? hit : std::nullopt;
}

// A local reference normal must separate exterior from interior on both sides.
// Agreeing, non-grazing first-hit rays give a stronger witness than the legacy
// single exit ray. Keep the legacy collider's classification policy separate.
std::optional<bool> reliable_head_inside(const MeshBarrier &head, Vec3f p) {
    if (box_distance2(head.bvh.nodes.front().bounds, p) > 0.f)
        return false;
    static const std::array directions{unit({.37139f, .52473f, .76623f}),
        unit({-.832f, .401f, .383f}), unit({.192f, -.953f, -.235f})};
    std::optional<bool> inside;
    unsigned votes = 0;
    for (const auto dir : directions) {
        const auto hit = ray_cast(head.mesh, head.bvh, p, dir, inf);
        const auto facing = hit ? dot(hit->normal, dir) : -1.f;
        if (std::abs(facing) < .005f)
            continue;
        const bool vote = facing > 0.f;
        if (inside && *inside != vote)
            return {};
        inside = vote;
        ++votes;
    }
    return votes >= 2 ? inside : std::nullopt;
}

float inferred_gap(const SourceAnalysis &s, Vec3f p) {
    auto d = p - s.cranial.head_center, r = s.cranial.head_radii;
    auto q = Vec3f{d.x / r.x, d.y / r.y, d.z / r.z};
    float gap = (length(q) - 1) * std::min({r.x, r.y, r.z});
    if (s.cranial.neck) {
        const auto &neck = *s.cranial.neck;
        float u = saturate((p.z - neck.z_bottom) / (neck.z_top - neck.z_bottom));
        float rx = std::lerp(neck.bottom_radii_xy.x, neck.top_radii_xy.x, u),
              ry = std::lerp(neck.bottom_radii_xy.y, neck.top_radii_xy.y, u);
        float side =
            (std::hypot((p.x - neck.center_xy.x) / rx, (p.y - neck.center_xy.y) / ry) - 1) * std::min(rx, ry);
        float end = std::max(neck.z_bottom - p.z, p.z - neck.z_top);
        gap = std::min(gap, std::min(std::max(side, end), 0.f) +
                                std::hypot(std::max(side, 0.f), std::max(end, 0.f)));
    }
    return gap;
}
} // namespace

namespace {
constexpr float min_crown_up = .25f;

Vec3d widen(Vec3f v) { return {v.x, v.y, v.z}; }
Vec3d subtract(Vec3d a, Vec3d b) { return {a.x - b.x, a.y - b.y, a.z - b.z}; }
Vec3d scaled(Vec3d v, double s) { return {v.x * s, v.y * s, v.z * s}; }
double dot3(Vec3d a, Vec3d b) { return a.x * b.x + a.y * b.y + a.z * b.z; }
Vec3d cross3(Vec3d a, Vec3d b) {
    return {a.y * b.z - a.z * b.y, a.z * b.x - a.x * b.z, a.x * b.y - a.y * b.x};
}

Vec3f closest_scalp_weights(Vec3f a, Vec3f b, Vec3f c, Vec3f p) noexcept {
    const std::array vertices{widen(a), widen(b), widen(c)};
    const auto query = widen(p);
    const auto ab = subtract(vertices[1], vertices[0]), ac = subtract(vertices[2], vertices[0]);
    const auto offset = subtract(query, vertices[0]);
    const auto normal = cross3(ab, ac);
    const auto normal2 = dot3(normal, normal);
    const auto u = dot3(cross3(offset, ac), normal) / normal2;
    const auto v = dot3(cross3(ab, offset), normal) / normal2;
    if (u >= 0. && v >= 0. && u + v <= 1.)
        return {float(1. - u - v), float(u), float(v)};
    Vec3f weights{};
    double best = std::numeric_limits<double>::infinity();
    for (int i = 0; i < 3; ++i) {
        const auto j = (i + 1) % 3;
        const auto edge = subtract(vertices[j], vertices[i]);
        const auto delta = subtract(query, vertices[i]);
        const auto t = std::clamp(dot3(delta, edge) / dot3(edge, edge), 0., 1.);
        const auto gap = subtract(delta, scaled(edge, t));
        const auto distance2 = dot3(gap, gap);
        if (distance2 < best) {
            best = distance2;
            std::array<float, 3> bary{};
            bary[i] = float(1. - t);
            bary[j] = float(t);
            weights = {bary[0], bary[1], bary[2]};
        }
    }
    return weights;
}

bool capsule_hits_triangle(Vec3d from, Vec3d to, double radius, Vec3d a, Vec3d b, Vec3d c) {
    const auto ab = subtract(b, a), ac = subtract(c, a), span = subtract(to, from);
    const auto normal = cross3(ab, ac);
    const auto normal2 = dot3(normal, normal), span2 = dot3(span, span);
    const auto start = subtract(from, a), end = subtract(to, a);
    const auto h0 = dot3(start, normal), h1 = dot3(end, normal);
    const auto roundoff = 32. * std::numeric_limits<double>::epsilon();
    const auto tol = radius + roundoff * std::sqrt(std::max({span2, dot3(ab, ab), dot3(ac, ac)}));
    const auto limit = tol * tol;
    const auto in_face = [&](Vec3d offset) {
        // These triple products ignore displacement along the face normal.
        const double u = dot3(cross3(offset, ac), normal) / normal2;
        const double v = dot3(cross3(ab, offset), normal) / normal2;
        return u >= -roundoff && v >= -roundoff && u + v <= 1. + roundoff;
    };
    if ((h0 * h0 <= normal2 * limit && in_face(start)) ||
        (h1 * h1 <= normal2 * limit && in_face(end)))
        return true;
    if (((h0 < 0. && h1 > 0.) || (h0 > 0. && h1 < 0.)) &&
        in_face(subtract(start, scaled(span, -h0 / (h0 - h1)))))
        return true;
    const auto point_segment = [&](Vec3d delta, Vec3d axis, double axis2) {
        const auto t = axis2 > 0. ? std::clamp(dot3(delta, axis) / axis2, 0., 1.) : 0.;
        const auto gap = subtract(delta, scaled(axis, t));
        return dot3(gap, gap) <= limit;
    };
    const std::array corners{a, b, c};
    for (int i = 0; i < 3; ++i) {
        const auto edge_start = corners[i];
        const auto edge = subtract(corners[(i + 1) % 3], edge_start);
        const auto delta = subtract(edge_start, from);
        const auto edge2 = dot3(edge, edge);
        if (point_segment(delta, span, span2) || point_segment(subtract(from, edge_start), edge, edge2) ||
            point_segment(subtract(to, edge_start), edge, edge2))
            return true;
        const auto perpendicular = cross3(span, edge);
        const auto denom = dot3(perpendicular, perpendicular);
        if (denom == 0.)
            continue; // Parallel closest pairs include an endpoint.
        const auto u = dot3(cross3(delta, edge), perpendicular) / denom;
        const auto v = dot3(cross3(delta, span), perpendicular) / denom;
        if (u >= 0. && u <= 1. && v >= 0. && v <= 1.) {
            const auto gap = dot3(delta, perpendicular);
            if (gap * gap <= denom * limit)
                return true;
        }
    }
    return false;
}

bool sheet_intersects(const CanonicalMesh &mesh, const TriangleBvh &bvh, Vec3f from, Vec3f to, float radius) {
    if (!(radius >= 0.f) || !std::isfinite(radius))
        return false;
    auto query = empty_box();
    include(query, from);
    include(query, to);
    const auto overlaps = [&](const Aabb &bounds) {
        for (int i = 0; i < 3; ++i)
            if (double(axis(query.min, i)) - axis(bounds.max, i) > radius ||
                double(axis(bounds.min, i)) - axis(query.max, i) > radius)
                return inf;
        return 0.f;
    };
    float remaining = 0.f;
    traverse_slots(bvh, overlaps, [&](unsigned slot) {
        if (remaining < 0.f)
            return;
        const auto &t = mesh.triangles[bvh.primitives[slot]];
        if (capsule_hits_triangle(widen(from), widen(to), radius,
            widen(mesh.vertices[t[0]]), widen(mesh.vertices[t[1]]), widen(mesh.vertices[t[2]])))
            remaining = -1.f;
    }, remaining);
    return remaining < 0.f;
}
} // namespace

bool explicit_scalp_sheet_intersects(const ScalpSurface &s, Vec3f from, Vec3f to, float radius) {
    return s.is_explicit && sheet_intersects(s.mesh, s.bvh, from, to, radius);
}

bool open_head_sheet_intersects(const SourceAnalysis &s, Vec3f from, Vec3f to, float radius) {
    return s.explicit_head && !s.explicit_head->closed_oriented &&
        sheet_intersects(s.explicit_head->mesh, s.explicit_head->bvh, from, to, radius);
}

std::optional<SurfaceHit> project_open_head(const SourceAnalysis &s, Vec3f p, float reach) {
    if (!s.explicit_head || s.explicit_head->closed_oriented || !std::isfinite(reach) || reach < 0.f)
        return {};
    const auto &head = *s.explicit_head;
    return nearest<true>(head.mesh, head.bvh, p, reach, [](FaceId) { return true; });
}

std::optional<SurfaceHit> project_open_crown(const SourceAnalysis &s, Vec3f p, float extent) {
    const auto &head = *s.explicit_head;
    const auto floor = s.cranial.head_center.z + .40f * s.cranial.skull_radius;
    if (p.z - extent <= floor || aperture_zone(s, p))
        return {};
    // Start outside, not at p: a buried pin must see the same skin, with
    // negative signed clearance. A miss through an aperture has no authority.
    const auto top = head.bvh.nodes.front().bounds.max.z + s.frame.scene_mm(1.f);
    const auto hit = ray_cast(head.mesh, head.bvh, {p.x, p.y, top}, {0.f, 0.f, -1.f}, top - floor);
    // On the upward patch the height slope is less than 1 / min_crown_up.
    // Keep the entire footprint above the cutoff used to prune rim edges.
    if (!hit || hit->normal.z <= min_crown_up || hit->position.z - floor <= extent / min_crown_up)
        return {};

    // A center ray alone could certify a large Bezier hull spanning a hole.
    // Exclude projected patch boundaries, not ordinary shared triangle edges.
    const auto column_gap = [&](const Aabb &box) {
        return box.max.z < floor ? inf : box_distance2(box, {p.x, p.y, box.max.z});
    };
    float limit = extent * extent;
    traverse_slots(head.bvh, column_gap, [&](unsigned slot) {
        const auto face = head.bvh.primitives[slot];
        const auto mask = head.crown_rim_edges[face];
        if (!mask)
            return;
        const auto t = head.mesh.triangles[face];
        for (int k = 0; k < 3; ++k) {
            if (!(mask & (1u << k)))
                continue;
            const auto a = head.mesh.vertices[t[(k + 1) % 3]], b = head.mesh.vertices[t[(k + 2) % 3]];
            if (std::max(a.z, b.z) < floor)
                continue;
            const Vec3f d{b.x - a.x, b.y - a.y, 0.f}, q{p.x - a.x, p.y - a.y, 0.f};
            const auto gap = q - d * saturate(dot(q, d) / dot(d, d));
            if (dot(gap, gap) <= limit)
                limit = -1.f;
        }
    }, limit);
    return limit < 0.f ? std::nullopt : hit;
}

std::optional<SurfaceHit> local_head_contact(const SourceAnalysis &s, const ScalpPin &pin,
                                             float reach, float min_normal_dot) {
    if (!s.explicit_head || !s.scalp.is_explicit || !std::isfinite(reach) || reach < 0.f)
        return {};
    const auto &head = *s.explicit_head;
    const auto p = scalp_pin_position(s.scalp, pin);
    const auto hit = nearest<true>(head.mesh, head.bvh, p, reach, [](FaceId) { return true; });
    if (!hit || dot(unit(face_cross(s.scalp.mesh, pin.triangle)), hit->normal) < min_normal_dot)
        return {};
    return hit;
}

// These queries use the supplied head as the physical barrier. The inferred
// skull remains useful for source classification and bounds on volume loft.
bool explicit_head_clear(const SourceAnalysis &s, Vec3f p, float clearance) {
    if (!s.explicit_head)
        return true;
    const auto &head = *s.explicit_head;
    const float box_gap2 = box_distance2(head.bvh.nodes.front().bounds, p);
    if (box_gap2 > clearance * clearance)
        return true;
    if (clearance > 0.f && has_within(head.mesh, head.bvh, p, clearance, [](FaceId) { return true; }))
        return false;
    return !head_exit(head, p);
}

HeadBandStatus test_explicit_head_band(const SourceAnalysis &s, Vec3f p, float outer_radius, float inner_radius) {
    if (!s.explicit_head)
        return HeadBandStatus::clear;
    const auto &head = *s.explicit_head;
    const float box_gap2 = box_distance2(head.bvh.nodes.front().bounds, p);
    if (box_gap2 > outer_radius * outer_radius)
        return HeadBandStatus::clear;
    const bool near_outer = outer_radius > 0.f && has_within(head.mesh, head.bvh, p, outer_radius, [](FaceId) { return true; });
    if (!near_outer)
        return head_exit(head, p) ? HeadBandStatus::inside_or_touching : HeadBandStatus::clear;
    if (inner_radius > 0.f && has_within(head.mesh, head.bvh, p, inner_radius, [](FaceId) { return true; }))
        return HeadBandStatus::inside_or_touching;
    if (head_exit(head, p))
        return HeadBandStatus::inside_or_touching;
    return HeadBandStatus::near_outside;
}

namespace {
// Clip against the same open box used by aperture_zone. A short span can
// intersect two of its sides even when neither endpoint is in the aperture.
bool crosses_aperture(const SourceAnalysis &s, Vec3f from, Vec3f to) {
    const float r = s.cranial.skull_radius;
    const auto center = s.cranial.head_center;
    const auto delta = to - from;
    float lo = 0.f, hi = 1.f;
    const auto above = [&](float start, float step, float bound) {
        if (step > 0.f)
            lo = std::max(lo, (bound - start) / step);
        else if (step < 0.f)
            hi = std::min(hi, (bound - start) / step);
        else if (start <= bound)
            return false;
        return lo < hi;
    };
    return above(from.x, delta.x, center.x + .12f * r) &&
           above(from.y, delta.y, center.y - .84f * r) &&
           above(-from.y, -delta.y, -center.y - .84f * r) &&
           above(from.z, delta.z, center.z - 1.48f * r) &&
           above(-from.z, -delta.z, -s.cavity.brow_hem_z - .12f * r);
}

// Only this root-to-entry corridor can cross a peeled lining. The barrier BVH
// also contains mannequin and neck-plug faces, which remain obstructions.
struct AuthoredRootCorridor {
    const SourceAnalysis &source;
    ScalpPin pin;
    Vec3f root, axis, scalp_normal;
    float depth, end_slack;
    ComponentId component;
    unsigned lining_hits{}, head_hits{}, exterior_hits{};
    bool started{};

    bool span(Vec3f from, Vec3f to) {
        const auto &s = source;
        const auto delta = to - from;
        const float distance = length(delta);
        if (!(distance > 0.f) || dot(delta, axis) <= .05f * distance ||
            crosses_aperture(s, from, to) || crosses_part(s, from, to))
            return false;
        const auto dir = delta * (1.f / distance);
        const float eps = std::min(distance * .001f, s.frame.scene_mm(.005f));
        const bool first = !started;
        if (first && dot(dir, scalp_normal) <= .10f)
            return false;
        started = true;
        const auto start = first ? from + dir * eps : from;
        const float reach = first ? distance - eps : distance;
        if (explicit_scalp_sheet_intersects(s.scalp, start, to, 0.f) ||
            open_head_sheet_intersects(s, start, to, 0.f))
            return false;
        if (s.explicit_head && s.explicit_head->closed_oriented) {
            const auto &head = *s.explicit_head;
            if (const auto hit = ray_cast(head.mesh, head.bvh, start, dir, reach)) {
                const float seat_tolerance = s.frame.scene_mm(2.2f);
                if (head_hits++ || length(hit->position - root) > 1.5f * seat_tolerance ||
                    dot(hit->normal, dir) < .35f)
                    return false;
                const auto local = local_head_contact(s, pin, seat_tolerance, .70f);
                if (!local || length(hit->position - local->position) > seat_tolerance)
                    return false;
                const float passed = hit->distance + eps;
                if (passed < reach && ray_cast(head.mesh, head.bvh, start + dir * passed, dir, reach - passed))
                    return false;
            }
        }
        if (const auto hit = ray_cast(s.mesh, s.cavity_barrier_bvh, start, dir, reach)) {
            if (lining_hits++ || s.faces[hit->ref.face].classification != FaceClass::cavity ||
                dot(hit->normal, dir) >= -.08f)
                return false;
            const float passed = hit->distance + eps;
            if (passed < reach && ray_cast(s.mesh, s.cavity_barrier_bvh, start + dir * passed, dir, reach - passed))
                return false;
        }
        // Buried explicit roots may pass through overlapping inner hair sheets
        // (e.g. layered waves or raised ponytail bases), matching Auto mode's
        // buried-stem rule, while still forbidding head/scalp/aperture/part hits.
        return true;
    }
};

std::optional<AuthoredRootCorridor> authored_root_corridor(
    const SourceAnalysis &s, const ScalpPin &pin, const PathSample &entry) {
    const auto face = entry.support.face;
    if (face < 0 || s.faces[face].classification != FaceClass::exterior)
        return {};
    const auto root = scalp_pin_position(s.scalp, pin);
    const auto delta = entry.position - root;
    const float depth = length(delta), r = s.cranial.skull_radius;
    if (depth < s.frame.scene_mm(1.f) || depth > authored_roof_reach * r)
        return {};
    const auto axis = delta * (1.f / depth);
    const auto t = s.scalp.mesh.triangles[pin.triangle];
    const auto &v = s.scalp.mesh.vertices;
    const auto normal = unit(cross(v[t[1]] - v[t[0]], v[t[2]] - v[t[0]]));
    const auto radial = unit(root - s.cranial.head_center);
    const float slack = std::min(.095f * r, s.frame.scene_mm(8.f));
    const auto seat = position(s.mesh, face, entry.support.barycentric);
    if (dot(axis, normal) < .16f || dot(axis, radial) < .05f ||
        length(entry.position - seat) > slack || dot(entry.position - seat, s.faces[face].normal) > .50f * slack)
        return {};
    return AuthoredRootCorridor{s, pin, root, axis, normal, depth, slack, s.faces[face].component};
}
} // namespace

bool authored_root_entry_supported(const SourceAnalysis &s, const ScalpPin &pin, const PathSample &entry) {
    auto corridor = authored_root_corridor(s, pin, entry);
    return corridor && corridor->span(corridor->root, entry.position) &&
        (!s.explicit_head || explicit_head_clear(s, entry.position, 0.f));
}

bool authored_root_prefix_supported(const SourceAnalysis &s, const ScalpPin &pin,
                                    std::span<const DraftPoint> prefix) {
    auto corridor = authored_root_corridor(s, pin, prefix.back().sample);
    if (!corridor || length(prefix.front().sample.position - corridor->root) > s.frame.scene_mm(.005f))
        return false;
    auto previous = corridor->root;
    for (const auto &point : prefix.subspan(1)) {
        const auto p = point.sample.position;
        const auto delta = p - corridor->root;
        const auto along = dot(delta, corridor->axis);
        if (length(delta - corridor->axis * along) > std::min(corridor->depth * .21f, corridor->end_slack) ||
            !corridor->span(previous, p))
            return false;
        previous = p;
    }
    return !s.explicit_head || explicit_head_clear(s, previous, 0.f);
}

float solid_gap(const SourceAnalysis &s, Vec3f p) {
    float gap = inferred_gap(s, p);
    if (!s.explicit_head)
        return gap;
    const auto &head = *s.explicit_head;
    const auto box_gap2 = box_distance2(head.bvh.nodes.front().bounds, p);
    if (box_gap2 > 0.f && (gap <= 0.f || box_gap2 >= gap * gap))
        return gap;
    const auto exit = head_exit(head, p);
    if (!exit && gap <= 0.f)
        return gap;
    if (const auto hit = nearest(head.mesh, head.bvh, p, exit ? exit->distance + 1e-6f : gap, [](FaceId) { return true; }))
        gap = std::min(gap, exit ? -hit->distance : hit->distance);
    return gap;
}

float available_solid_room(const SourceAnalysis &s, Vec3f p, float clearance, float limit) {
    if (!s.explicit_head)
        return std::min(limit, std::max(0.f, inferred_gap(s, p) - clearance));
    const auto &head = *s.explicit_head;
    const float room = std::min(limit, std::max(0.f, inferred_gap(s, p) - clearance));
    if (room == 0.f || head_exit(head, p))
        return 0.f;
    if (const auto hit = nearest(head.mesh, head.bvh, p, clearance + room, [](FaceId) { return true; }))
        return std::clamp(hit->distance - clearance, 0.f, room);
    return room;
}

// A bounded nearest query suffices outside the solid. Inside, an exit ray
// supplies a finite upper bound on the distance to the closest boundary.
Vec3f head_clearance_offset(const SourceAnalysis &s, Vec3f p, float margin) {
    const auto &head = *s.explicit_head;
    if (box_distance2(head.bvh.nodes.front().bounds, p) > margin * margin)
        return {};
    const auto exit = head_exit(head, p);
    const auto hit = nearest(head.mesh, head.bvh, p, exit ? exit->distance + 1e-6f : margin,
        [](FaceId) { return true; });
    if (!hit)
        return {};
    const auto d = exit ? hit->position - p : p - hit->position;
    const auto outward = hit->distance > 1e-6f ? unit(d) : hit->normal;
    return outward * std::max(0.f, margin + (exit ? hit->distance : -hit->distance));
}

// Seat the source before pinning, never relax the final swept tube test.
// Open sheets have no parity sign: require a local, outward facing witness
// from outside the head. A ray through a hole or onto a backface cannot
// promote an interior eye/mouth surface to an exterior launch patch.
Vec3f seat_strip_point(const SourceAnalysis &s, Vec3f p, float margin) {
    if (!s.explicit_head)
        return p;
    const auto &h = *s.explicit_head;
    const float reach = std::min(.28f * s.cranial.skull_radius, s.frame.scene_mm(24.f));
    const auto radial = unit(p - s.cranial.head_center);
    const auto first = ray_cast(h.mesh, h.bvh, p + radial * reach, radial * -1.f, reach + 3.f * margin);
    if (first && dot(first->normal, radial) > .25f) {
        const float side = dot(p - first->position, first->normal);
        if (side < margin)
            p = p + first->normal * (margin - side);
    }
    // At a cheek, seam or grazing contact the radial projection alone may
    // miss or land close to a second triangle. Resolve only supported skin.
    for (int k = 0; k < 3; ++k) {
        const auto hit = nearest<true>(h.mesh, h.bvh, p, k ? margin : reach, [](FaceId) { return true; });
        if (!hit || dot(hit->normal, unit(hit->position - s.cranial.head_center)) <= .25f)
            break;
        const auto gap = dot(p - hit->position, hit->normal);
        if (gap >= margin || (gap > 0 && hit->distance >= margin))
            break;
        p = p + hit->normal * (margin - gap);
    }
    return p;
}

bool inside_inferred_head(const SourceAnalysis &s, Vec3f p) {
    return inferred_gap(s, p) < 0.f;
}

void append_head_stats(std::ostream &json, const SourceAnalysis &s) {
    if (!s.explicit_head)
        return;
    json << ",\"explicit_head_closed\":" << (s.explicit_head->closed_oriented ? "true" : "false")
         << ",\"explicit_head_ingest_ms\":" << head_timings.ingest
         << ",\"explicit_head_topology_ms\":" << head_timings.topology
         << ",\"explicit_head_bvh_ms\":" << head_timings.bvh
         << ",\"explicit_head_scalp_fit_ms\":" << head_timings.scalp;
}

namespace {
// Follow actual manifold crossings inside a narrow 3D corridor between knots.
// This rejects neighboring lips that only meet in the projected front view.
bool connected_lip(const SourceAnalysis &s, const SurfaceHit &a, const SurfaceHit &b, float tolerance,
                   float depth_step) {
    if (a.ref.face == b.ref.face)
        return true;
    std::vector<FaceId> pending{a.ref.face};
    std::unordered_set<FaceId> seen{a.ref.face};
    auto edge = b.position - a.position;
    const float l2 = dot(edge, edge);
    if (l2 <= 0)
        return false;
    while (!pending.empty() && seen.size() < 4096) {
        auto here = pending.back();
        pending.pop_back();
        for (int k = 0; k < 3; ++k) {
            const auto twin = s.topology.twin[3 * here + k];
            if (twin < 0)
                continue;
            auto next = twin / 3;
            if (dot(s.faces[here].normal, s.faces[next].normal) < .40f || seen.contains(next))
                continue;
            const auto tri = s.mesh.triangles[here];
            auto p = s.mesh.vertices[tri[(k + 1) % 3]], q = s.mesh.vertices[tri[(k + 2) % 3]];
            // Clip the shared edge against an expanded swept segment AABB.
            float lo = 0, hi = 1;
            for (int j = 0; j < 3; ++j) {
                const float pad = j == 0 ? std::min(tolerance, depth_step * .25f) : tolerance;
                const float v = axis(p, j), dv = axis(q, j) - v;
                const float mn = std::min(axis(a.position, j), axis(b.position, j)) - pad;
                const float mx = std::max(axis(a.position, j), axis(b.position, j)) + pad;
                if (dv == 0) {
                    if (v < mn || v > mx) {
                        lo = 1;
                        hi = 0;
                        break;
                    }
                } else {
                    float u = (mn - v) / dv, w = (mx - v) / dv;
                    if (w < u)
                        std::swap(u, w);
                    lo = std::max(lo, u);
                    hi = std::min(hi, w);
                }
            }
            if (lo > hi)
                continue;
            if (next == b.ref.face)
                return true;
            seen.insert(next);
            pending.push_back(next);
        }
    }
    return false;
}
void measure_profiles(SourceAnalysis &s, const SolveOptions &o) {
    const auto &geom = s.mesh;
    const float r = s.cranial.skull_radius;
    const float step = o.depth_step_mm > 0 ? s.frame.canonical_mm(o.depth_step_mm) : .01f;
    constexpr int cols = 96;
    std::array<std::optional<SurfaceHit>, cols> rim{};
    // Intersect only the outer fringe with constant-Y planes. Recessed ceiling
    // geometry cannot provide a spline knot for the visible lip.
    auto &cav = s.cavity;
    auto y_at = [&](int k) { return r * ((static_cast<float>(k) + .5f) * 1.9f / cols - .95f); };
    for (std::size_t i = 0; i < s.faces.size(); ++i) {
        const auto &f = s.faces[i];
        if (f.classification != FaceClass::exterior || f.normal.x < .12f)
            continue;
        const auto t = geom.triangles[i];
        std::array<Vec3f, 3> v{geom.vertices[t[0]], geom.vertices[t[1]], geom.vertices[t[2]]};
        for (int edge = 0; edge < 3; ++edge) {
            auto a = v[edge], b = v[(edge + 1) % 3];
            if (a.y > b.y)
                std::swap(a, b);
            if (a.y == b.y || b.y < y_at(0) || a.y > y_at(cols - 1))
                continue;
            int start = static_cast<int>(std::ceil((std::max(a.y, y_at(0)) / r + .95f) * cols / 1.9f - .5f));
            for (int k = std::max(0, start); k < cols && y_at(k) <= b.y; ++k) {
                auto p = a + (b - a) * saturate((y_at(k) - a.y) / (b.y - a.y));
                if (p.x < cav.aperture_x || p.z < -1.5f * r || p.z > .85f * r)
                    continue;
                if (!rim[k] || p.z < rim[k]->position.z)
                    rim[k] = SurfaceHit{{static_cast<int>(i), {}}, p, f.normal, 0};
            }
        }
    }
    unsigned begin = 0;
    std::vector<float> hems;
    auto finish = [&] {
        unsigned end = static_cast<unsigned>(s.bang_rim.knots.size());
        if (end - begin >= 2)
            s.bang_rim.runs.push_back({begin, end - begin});
        else
            s.bang_rim.knots.resize(begin);
        begin = static_cast<unsigned>(s.bang_rim.knots.size());
    };
    for (int k = 0; k < cols; ++k) {
        if (!rim[k]) {
            finish();
            continue;
        }
        const auto h = *rim[k];
        if (k && rim[k - 1]) {
            auto prev = *rim[k - 1];
            auto p = prev.position, q = h.position;
            bool same = s.faces[h.ref.face].component == s.faces[prev.ref.face].component &&
                        std::abs(q.x - p.x) <= step && dot(h.normal, prev.normal) > .40f;
            SurfaceFilter filter{h.normal, .40f, s.faces[h.ref.face].component};
            const float tol = std::min(step * .35f, .24f * (y_at(1) - y_at(0)));
            for (float u : {.25f, .50f, .75f})
                if (same)
                    same = nearest_exterior(s, p + (q - p) * u, tol, filter).has_value();
            if (same)
                same = connected_lip(s, prev, h, tol, step);
            if (!same)
                finish();
        }
        s.bang_rim.knots.push_back({h.position.y, h.position.z, h.position.x});
        hems.push_back(h.position.z);
    }
    finish();
    if (!hems.empty())
        cav.brow_hem_z = quantile(std::move(hems), .64f);
    std::vector<float> plug_z, neck_x, neck_y;
    for (std::size_t i = 0; i < s.faces.size(); ++i) {
        const auto cl = s.faces[i].classification;
        if (cl == FaceClass::exterior || cl == FaceClass::degenerate || cl == FaceClass::accessory)
            continue;
        const auto p = position(geom, static_cast<int>(i));
        if (std::abs(p.y) < r)
            plug_z.push_back(p.z);
        if (cl == FaceClass::neck_plug) {
            neck_x.push_back(p.x);
            neck_y.push_back(p.y);
        }
    }
    cav.z_min = plug_z.empty() ? -1.55f * r : std::min(-1.42f * r, quantile(plug_z, .01f));
    cav.z_max = std::max(cav.z_min + .02f * r, cav.brow_hem_z + .36f * r);
    if (!neck_x.empty()) {
        float x = quantile(neck_x, .5f), y = quantile(neck_y, .5f);
        float rx = std::clamp(.5f * (quantile(neck_x, .95f) - quantile(neck_x, .05f)), .18f * r, .68f * r);
        float ry = std::clamp(.5f * (quantile(neck_y, .95f) - quantile(neck_y, .05f)), .18f * r, .68f * r);
        s.cranial.neck =
            NeckFit{{x, y}, {rx, ry}, {.89f * rx, .89f * ry}, std::min(cav.z_min, -1.1f * r), -.48f * r};
    } else
        s.cranial.neck =
            NeckFit{{-.10f * r, 0}, {.42f * r, .40f * r}, {.33f * r, .32f * r}, -1.95f * r, -.66f * r};
    const auto back_origin = s.exterior_bvh.nodes.front().bounds.min.x - .05f * r;
    for (int h = 0; h < 48; ++h) {
        float z = std::lerp(cav.z_min, cav.z_max, static_cast<float>(h) / 47);
        auto probe = [&](float y) {
            auto hit = ray_cast(geom, s.exterior_bvh, {back_origin, y, z}, {1, 0, 0},
                                -back_origin - .055f * r);
            return hit && hit->normal.x < -.22f ? hit : std::nullopt;
        };
        auto center = probe(0);
        if (!center)
            continue;
        CurtainSlice slice{z, 0, 0};
        for (int sign : {-1, 1}) {
            auto last = *center;
            for (int j = 1; j <= 36; ++j) {
                float y = static_cast<float>(sign * j) * r / 25;
                auto hit = probe(y);
                if (!hit || std::abs(hit->position.x - last.position.x) > .18f * r ||
                    s.faces[last.ref.face].component != s.faces[hit->ref.face].component)
                    break;
                (sign < 0 ? slice.y_min : slice.y_max) = y;
                last = *hit;
            }
        }
        if (slice.y_max - slice.y_min > .2f * r)
            cav.posterior_curtain.push_back(slice);
    }
}

} // namespace

std::optional<SurfaceHit> crown_bed_hit(const SourceAnalysis &s, float x, float y) {
    const float r = s.cranial.skull_radius;
    const float top = s.exterior_bvh.nodes.front().bounds.max.z + .02f * r;
    const float floor = s.cranial.head_center.z + .70f * r;
    const auto roof = ray_cast(s.mesh, s.exterior_bvh, {x, y, top}, {0.f, 0.f, -1.f}, std::max(0.f, top - floor));
    const float air_gap = .065f * r;
    if (!roof || roof->position.z - floor < air_gap)
        return roof;

    // A broad overhang can survive the height-field opening. An outward
    // crossing with a clear interval above it identifies the lower bed even
    // when the upper lock is welded to the crown elsewhere.
    const float epsilon = .0002f * r;
    std::optional<SurfaceHit> lower;
    for (float z = floor; z < roof->position.z;) {
        const auto hit = ray_cast(s.mesh, s.exterior_bvh, {x, y, z}, {0.f, 0.f, 1.f}, roof->position.z - z + epsilon);
        if (!hit)
            break;
        if (lower && hit->position.z - lower->position.z >= air_gap) {
            lower->distance = top - lower->position.z;
            return lower;
        }
        lower = hit->normal.z > .18f ? hit : std::nullopt;
        z = hit->position.z + epsilon;
    }
    return roof;
}

namespace {
// Open the measured bed in coordinates flattened by the fitted skull
// curvature. Opening removes high ridges while retaining valleys and banks.
class CranialRoof {
    static constexpr int half = 46, side = 2 * half + 1, disk_radius = 8;
    const SourceAnalysis &source;
    const float pitch;
    std::vector<float> opened;

    static unsigned index(int i, int j) { return unsigned((i + half) * side + j + half); }

    float curvature(float x, float y) const {
        const auto d = source.cranial.head_radii;
        return .54f * d.z * (x * x / (d.x * d.x) + y * y / (d.y * d.y));
    }

public:
    explicit CranialRoof(const SourceAnalysis &s)
        : source(s), pitch(.027f * s.cranial.skull_radius), opened(side * side, -inf) {
        std::vector<float> samples(side * side, inf), eroded(side * side, inf);
        std::vector<std::pair<int, int>> disk;
        for (int i = -disk_radius; i <= disk_radius; ++i)
            for (int j = -disk_radius; j <= disk_radius; ++j)
                if (i * i + j * j <= disk_radius * disk_radius)
                    disk.emplace_back(i, j);
        for (int i = -half; i <= half; ++i)
            for (int j = -half; j <= half; ++j) {
                const float x = float(i) * pitch, y = float(j) * pitch;
                if (const auto hit = crown_bed_hit(s, x, y))
                    samples[index(i, j)] = hit->position.z + curvature(x, y);
            }
        // An incomplete footprint near the edge of the chart or an aperture
        // cannot establish the height of a broad bank.
        for (int i = -half + disk_radius; i <= half - disk_radius; ++i)
            for (int j = -half + disk_radius; j <= half - disk_radius; ++j) {
                float low = inf;
                unsigned support = 0;
                for (const auto &[dx, dy] : disk) {
                    const float z = samples[index(i + dx, j + dy)];
                    if (std::isfinite(z)) {
                        low = std::min(low, z);
                        ++support;
                    }
                }
                if (support * 5 >= disk.size() * 4)
                    eroded[index(i, j)] = low;
            }
        for (int i = -half + disk_radius; i <= half - disk_radius; ++i)
            for (int j = -half + disk_radius; j <= half - disk_radius; ++j) {
                const float z = eroded[index(i, j)];
                if (!std::isfinite(z))
                    continue;
                for (const auto &[dx, dy] : disk) {
                    auto &out = opened[index(i + dx, j + dy)];
                    out = std::max(out, z);
                }
            }
    }

    float height(float x, float y) const {
        const auto hit = crown_bed_hit(source, x, y);
        if (!hit)
            return -inf;
        const float bed = hit->position.z;
        const float a = x / pitch, b = y / pitch;
        const int i = int(std::floor(a)), j = int(std::floor(b));
        if (i < -half || i >= half || j < -half || j >= half)
            return bed;
        const float l0 = opened[index(i, j)], l1 = opened[index(i + 1, j)];
        const float r0 = opened[index(i, j + 1)], r1 = opened[index(i + 1, j + 1)];
        if (!std::isfinite(l0 + l1 + r0 + r1))
            return bed;
        const float dome = std::lerp(std::lerp(l0, l1, a - float(i)), std::lerp(r0, r1, a - float(i)),
                                     b - float(j)) - curvature(x, y);
        // Allow relief on sculpted lock banks. A high, unsupported roof is
        // limited to the dome across the whole footprint of the projection.
        return std::min(bed, dome + .041f * source.cranial.skull_radius);
    }
};

void measure_parting(SourceAnalysis &s, const SolveOptions &o, const CranialRoof &roof) {
    // Track a valley supported by both banks of the cranial envelope.
    constexpr int rows = 45, cols = 81, mid = cols / 2;
    const float r = s.cranial.skull_radius;
    const float dy = .0125f * r;
    const float relief_min = s.frame.scene_mm(.85f) / r;
    auto x_at = [&](int i) { return std::lerp(-.86f, .86f, float(i) / (rows - 1)) * r; };
    auto y_at = [&](int j) { return float(j - mid) * dy; };
    auto &part = s.parting;
    part.mode = o.parting_mode;
    part.offset_y = o.parting_mode == MTG_PART_LEFT ? .20f * r : o.parting_mode == MTG_PART_RIGHT ? -.20f * r : 0.f;
    std::array<std::array<float, cols>, rows> height{}, relief{};
    std::array<std::array<int, cols>, rows> predecessor{};
    std::array<float, cols> score{};
    for (int i = 0; i < rows; ++i) {
        auto &z = height[i];
        for (int j = 0; j < cols; ++j)
            z[j] = roof.height(x_at(i), y_at(j));
        std::array<float, cols> next{};
        next.fill(-inf);
        for (int j = 10; j < cols - 10; ++j) {
            float depth = 0.f;
            if (std::isfinite(z[j])) {
                for (int k : {5, 8, 10})
                    depth = std::max(depth, (std::min(z[j - k], z[j + k]) - z[j]) / r);
            }
            relief[i][j] = depth;
            const float prior = .077f * std::abs(y_at(j) - part.offset_y) / r;
            const float evidence = std::clamp(depth - relief_min, 0.f, .052f) - prior;
            for (int k = std::max(10, j - 3); k <= std::min(cols - 11, j + 3); ++k) {
                const float value = score[k] + evidence - .0038f * std::abs(k - j);
                if (value > next[j]) {
                    next[j] = value;
                    predecessor[i][j] = k;
                }
            }
        }
        score = next;
    }
    int column = int(std::max_element(score.begin(), score.end()) - score.begin());
    std::vector<CrownPartKnot> evidence;
    for (int i = rows - 1; i >= 0; --i) {
        if (relief[i][column] >= relief_min && std::isfinite(height[i][column]))
            evidence.push_back({x_at(i), y_at(column), height[i][column]});
        column = predecessor[i][column];
    }
    std::reverse(evidence.begin(), evidence.end());
    if (evidence.size() >= 12 && evidence.back().x - evidence.front().x >= .62f * r) {
        const auto raw = evidence;
        for (std::size_t i = 1; i + 1 < evidence.size(); ++i) {
            const auto &p = raw[i - 1], &q = raw[i], &t = raw[i + 1];
            const float u = (q.x - p.x) / (t.x - p.x);
            evidence[i].y = std::lerp(q.y, std::lerp(p.y, t.y, u), .40f);
            evidence[i].z = std::min(q.z, roof.height(q.x, evidence[i].y));
            if (!std::isfinite(evidence[i].z))
                evidence[i] = q;
        }
        part.knots = std::move(evidence);
        const auto middle = part.at(0.f);
        part.whorl_center = {middle.x, middle.y};
        part.offset_y = middle.y;
        const auto &first = part.knots.front(), &last = part.knots.back();
        part.slope = (last.y - first.y) / (last.x - first.x);
    }
    if (part.knots.empty() && part.mode != MTG_PART_AUTO && part.mode != MTG_PART_WHORL) {
        // An explicit part also works on a smooth cap. Limit it to the
        // continuous roof visible on the requested line.
        for (int i = 0; i < rows; ++i) {
            const float z = roof.height(x_at(i), part.offset_y);
            if (std::isfinite(z)) {
                part.knots.push_back({x_at(i), part.offset_y, z});
            } else if (i < rows / 2) {
                part.knots.clear();
            } else {
                break;
            }
        }
    }
    if (part.mode == MTG_PART_AUTO)
        part.mode = part.knots.empty() ? MTG_PART_WHORL : std::abs(part.offset_y) < .14f * r ? MTG_PART_CENTER :
                    part.offset_y > 0 ? MTG_PART_LEFT : MTG_PART_RIGHT;
    if (!part.knots.empty() && o.parting_mode != MTG_PART_AUTO && o.parting_mode != MTG_PART_WHORL) {
        const float requested = o.parting_mode == MTG_PART_LEFT ? .20f * r : o.parting_mode == MTG_PART_RIGHT ? -.20f * r : 0.f;
        const float shift = requested - part.offset_y;
        for (auto &knot : part.knots) {
            knot.y += shift;
            const float z = roof.height(knot.x, knot.y);
            if (std::isfinite(z))
                knot.z = std::min(knot.z, z);
        }
        part.offset_y = requested;
    }
}

// A clear vertex set can still bridge over a convex forehead. Check the
// actual planar faces that root barycentrics will interpolate.
float scalp_face_lift(const SourceAnalysis &s, Vec3f p, Vec3f q, Vec3f r, float margin, unsigned depth) {
    const auto center = (p + q + r) * (1.f / 3);
    const auto extent = std::max({length(p - center), length(q - center), length(r - center)});
    if (explicit_head_clear(s, center, margin + extent))
        return 0.f;
    if (!depth || !explicit_head_clear(s, center, margin)) {
        const auto offset = head_clearance_offset(s, center, margin + (!depth ? extent : 0.f));
        const auto radial = unit(center - s.cranial.head_center);
        return length(offset) / std::max(.25f, dot(unit(offset), radial));
    }
    const auto pq = (p + q) * .5f, qr = (q + r) * .5f, rp = (r + p) * .5f;
    return std::max({scalp_face_lift(s, p, pq, rp, margin, depth - 1),
                     scalp_face_lift(s, pq, q, qr, margin, depth - 1),
                     scalp_face_lift(s, rp, qr, r, margin, depth - 1),
                     scalp_face_lift(s, pq, qr, rp, margin, depth - 1)});
}

void seat_scalp_on_head(const SourceAnalysis &s, const SolveOptions &o, CanonicalMesh &mesh) {
    const auto &head = *s.explicit_head;
    const auto center = s.cranial.head_center;
    const float mm = s.frame.canonical_mm(1.f);
    const float pin_margin = (o.root_radius_mm + .20f) * mm;
    const float vertex_margin = pin_margin + .8f * mm;
    for (auto &p : mesh.vertices) {
        if (explicit_head_clear(s, p, vertex_margin))
            continue;
        const auto direction = unit(p - center);
        if (head_exit(head, p))
            if (const auto exit = ray_cast(head.mesh, head.bvh, p, direction, inf))
                p = exit->position;
        for (int step = 0; step < 8 && !explicit_head_clear(s, p, vertex_margin); ++step) {
            auto offset = head_clearance_offset(s, p, vertex_margin + .05f * mm);
            const auto along = length(offset) / std::max(.25f, dot(unit(offset), direction));
            p = p + direction * along;
        }
    }
    std::vector<float> lift(mesh.vertices.size()), faces(mesh.triangles.size());
    for (unsigned pass = 0; pass < 8; ++pass) {
        parallel(faces.size(), o.thread_count, [&](auto i) {
            const auto t = mesh.triangles[i];
            faces[i] = scalp_face_lift(s, mesh.vertices[t[0]], mesh.vertices[t[1]], mesh.vertices[t[2]],
                                     pin_margin, 5);
        }, 32);
        std::fill(lift.begin(), lift.end(), 0.f);
        for (std::size_t i = 0; i < faces.size(); ++i) {
            const auto t = mesh.triangles[i];
            const auto height = faces[i];
            if (height > 0.f)
                for (const auto v : t)
                    lift[v] = std::max(lift[v], height + .35f * mm);
        }
        if (std::none_of(lift.begin(), lift.end(), [](float height) { return height > 0.f; }))
            break;
        for (std::size_t i = 0; i < lift.size(); ++i)
            mesh.vertices[i] = mesh.vertices[i] + unit(mesh.vertices[i] - center) * lift[i];
    }
}

// Explicit scalp topology is indexed geometry topology, before UV splitting.
// Coincident but separately indexed banks remain separate islands.
struct ScalpBuildFace {
    Triangle vertices;
    std::array<Vec2f, 3> uv;
    std::array<HalfEdgeId, 3> twins{-1, -1, -1};
    ScalpFaceBinding binding;
    Vec3f area_normal;
    int orientation{};
};

float head_orientation_vote(const SourceAnalysis &s, Vec3f p, Vec3f normal, float reach) {
    if (!s.explicit_head || !s.explicit_head->closed_oriented)
        return 0.f;
    const auto &head = *s.explicit_head;
    const auto hit = nearest(head.mesh, head.bvh, p, reach, [](FaceId) { return true; });
    if (!hit || std::abs(dot(normal, hit->normal)) < .35f)
        return 0.f;
    const auto probe = std::max(2e-5f * s.cranial.skull_radius, s.frame.scene_mm(.05f));
    const auto outer = reliable_head_inside(head, hit->position + hit->normal * probe);
    const auto inner = reliable_head_inside(head, hit->position - hit->normal * probe);
    return outer == false && inner == true ? dot(normal, hit->normal) : 0.f;
}

float roof_orientation_vote(const SourceAnalysis &s, Vec3f p, Vec3f normal, float reach) {
    const auto hit = nearest_exterior(s, p, reach);
    if (!hit)
        return 0.f;
    // The hair exterior must lie on the outward side of the selected root bed.
    const auto offset = hit->position - p;
    const auto outward = s.faces[hit->ref.face].normal;
    if (dot(offset, outward) < -.15f * hit->distance)
        return 0.f;
    const auto vote = dot(normal, outward);
    return std::abs(vote) >= .35f ? vote : 0.f;
}

float roof_ray_orientation_vote(const SourceAnalysis &s, Vec3f p, Vec3f normal, float reach) {
    const float eps = std::max(1e-4f * s.cranial.skull_radius, s.frame.scene_mm(.05f));
    const auto probe = [&](Vec3f dir) -> float {
        const auto hit = ray_cast(s.mesh, s.exterior_bvh, p + dir * eps, dir, reach);
        if (!hit)
            return 0.f;
        const auto outward = s.faces[hit->ref.face].normal;
        // Leaving hair volume through an exterior face means dir points outward from scalp into hair.
        const float align = dot(dir, outward);
        return align >= .15f ? align : 0.f;
    };
    const float pos = probe(normal);
    const float neg = probe(normal * -1.f);
    if (pos > 0.f && neg <= 0.f)
        return pos;
    if (neg > 0.f && pos <= 0.f)
        return -neg;
    return 0.f;
}

float cranial_radial_vote(const SourceAnalysis &s, Vec3f p, Vec3f normal, float reach) {
    const auto radial = p - s.cranial.head_center;
    const float dist = length(radial);
    if (!(dist > 1e-4f * s.cranial.skull_radius) || dist > reach)
        return 0.f;
    const float vote = dot(normal, radial * (1.f / dist));
    return std::abs(vote) >= .35f ? vote : 0.f;
}

void orient_scalp_island(const SourceAnalysis &s, const CanonicalMesh &mesh,
                         std::vector<ScalpBuildFace> &faces, std::span<const FaceId> island, bool flip) {
    bool closed_island = !island.empty();
    double total_area = 0.;
    for (auto id : island) {
        if (faces[id].binding.boundary_edges != 0)
            closed_island = false;
        total_area += length(faces[id].area_normal);
    }
    int outward = 0;
    if (closed_island) {
        const auto origin = mesh.vertices[faces[island.front()].vertices[0]];
        double signed_vol6 = 0.;
        for (auto id : island) {
            const auto &face = faces[id];
            const auto a = mesh.vertices[face.vertices[0]] - origin;
            const auto b = mesh.vertices[face.vertices[1]] - origin;
            const auto c = mesh.vertices[face.vertices[2]] - origin;
            signed_vol6 += double(face.orientation) * double(dot(a, cross(b, c)));
        }
        if (std::abs(signed_vol6) > 1e-12)
            outward = signed_vol6 > 0. ? 1 : -1;
    }
    if (!outward) {
        // Deterministic area-stratified witnesses. An island's tessellation density
        // does not give its small faces more influence over the outward sign.
        const auto samples = std::min<std::size_t>(64, island.size());
        std::vector<std::pair<Vec3f, Vec3f>> witnesses;
        witnesses.reserve(samples);
        double cumulative = 0.;
        for (auto id : island) {
            const auto &face = faces[id];
            const auto area = length(face.area_normal);
            cumulative += area;
            while (witnesses.size() < samples && cumulative >= (witnesses.size() + .5) * total_area / samples) {
                const auto t = face.vertices;
                const auto a = mesh.vertices[t[0]], b = mesh.vertices[t[1]], c = mesh.vertices[t[2]];
                const auto center = a + (b - a) * (1.f / 3) + (c - a) * (1.f / 3);
                witnesses.emplace_back(center, face.area_normal * (float(face.orientation) / area));
            }
        }
        const auto decide = [&](auto vote, float reach) {
            double balance = 0., support = 0.;
            for (const auto &[p, normal] : witnesses) {
                const auto v = vote(s, p, normal, reach);
                balance += v;
                support += std::abs(v);
            }
            const auto threshold = std::max(.35, .30 * support);
            return balance >= threshold ? 1 : (balance <= -threshold ? -1 : 0);
        };
        outward = decide(head_orientation_vote, .22f * s.cranial.skull_radius);
        if (!outward)
            outward = decide(roof_orientation_vote, .48f * s.cranial.skull_radius);
        if (!outward)
            outward = decide(roof_ray_orientation_vote, 1.8f * s.cranial.skull_radius);
        if (!outward)
            outward = decide(cranial_radial_vote, 2.2f * s.cranial.skull_radius);
    }
    if (!outward)
        throw SolveError(MTG_INVALID_ARGUMENT, "Cannot resolve explicit scalp island outward orientation from head or hair exterior");
    for (auto id : island)
        faces[id].orientation *= flip ? -outward : outward;
}

ScalpSurface build_explicit_scalp(const SourceAnalysis &s, const ExplicitScalpInput &input, unsigned threads) {
    ScalpSurface scalp;
    scalp.is_explicit = true;
    scalp.is_subset = !input.face_mask.empty();
    scalp.flip_requested = input.flip_normals;
    CanonicalMesh raw;
    std::vector<ScalpBuildFace> faces;
    const auto input_faces = input.triangle_indices.size() / 3;
    const auto input_vertices = input.world_positions_xyz.size() / 3;
    const auto selected = scalp.is_subset ? std::size_t(std::count(input.face_mask.begin(), input.face_mask.end(), 1))
                                          : input_faces;
    faces.reserve(selected);
    std::vector<VertexId> vertex_map(input_vertices, invalid_id);
    std::vector<Vec3f> world;
    for (std::size_t i = 0; i < input_faces; ++i) {
        if (scalp.is_subset && !input.face_mask[i])
            continue;
        ScalpBuildFace face{};
        face.binding.original_triangle = FaceId(i);
        for (int k = 0; k < 3; ++k) {
            const auto original_vertex = input.triangle_indices[3 * i + k];
            auto &vertex = vertex_map[original_vertex];
            if (vertex == invalid_id) {
                vertex = VertexId(world.size());
                const auto xyz = input.world_positions_xyz.subspan(3 * std::size_t(original_vertex), 3);
                const Vec3f p{xyz[0], xyz[1], xyz[2]};
                const auto canonical = s.frame.canonical_position(p);
                if (!std::isfinite(canonical.x) || !std::isfinite(canonical.y) || !std::isfinite(canonical.z))
                    throw SolveError(MTG_INVALID_ARGUMENT, "Explicit scalp exceeds the source canonical coordinate range");
                raw.vertices.push_back(canonical);
                world.push_back(p);
            }
            face.vertices[k] = vertex;
            const auto uv = input.triangle_uv.subspan(6 * i + 2 * k, 2);
            if (!std::isfinite(uv[0]) || !std::isfinite(uv[1]))
                throw SolveError(MTG_INVALID_ARGUMENT, "Explicit scalp has non-finite face-corner UVs on a selected triangle");
            face.uv[k] = {uv[0], uv[1]};
        }
        const auto uv0 = face.uv[0], uv1 = face.uv[1], uv2 = face.uv[2];
        const auto uv_area = (double(uv1.x) - uv0.x) * (double(uv2.y) - uv0.y) -
                             (double(uv1.y) - uv0.y) * (double(uv2.x) - uv0.x);
        if (uv_area == 0.)
            throw SolveError(MTG_INVALID_ARGUMENT, "Explicit scalp has zero-area face-corner UVs on a selected triangle");
        const auto t = face.vertices;
        const auto a = raw.vertices[t[0]], b = raw.vertices[t[1]], c = raw.vertices[t[2]];
        const auto edge_scale2 = std::max({dot(b - a, b - a), dot(c - a, c - a), dot(c - b, c - b)});
        face.area_normal = cross(b - a, c - a);
        const auto area = length(face.area_normal);
        // The float32 BVH uses squared edges and float barycentrics. Reject
        // triangles which have collapsed or are too ill-conditioned for it.
        if (!std::isfinite(area) || !std::isfinite(edge_scale2) ||
            area <= std::max(1e-16f, 4.f * std::numeric_limits<float>::epsilon() * edge_scale2))
            throw SolveError(MTG_INVALID_ARGUMENT, "Explicit scalp has a degenerate selected triangle in source canonical space");
        faces.push_back(face);
    }

    struct Edge { VertexId low, high; HalfEdgeId id; };
    std::vector<Edge> edges;
    edges.reserve(3 * faces.size());
    const auto edge_corner = [](HalfEdgeId id, bool opposite_endpoint = false) {
        return (id % 3 + (opposite_endpoint ? 2 : 1)) % 3;
    };
    const auto edge_forward = [&](HalfEdgeId id) {
        const auto t = faces[id / 3].vertices;
        return t[edge_corner(id)] < t[edge_corner(id, true)];
    };
    for (std::size_t f = 0; f < faces.size(); ++f) {
        const auto &t = faces[f].vertices;
        for (int k = 0; k < 3; ++k) {
            const auto a = t[(k + 1) % 3], b = t[(k + 2) % 3];
            edges.push_back({std::min(a, b), std::max(a, b), HalfEdgeId(3 * f + k)});
        }
    }
    sort_runs(edges, [](const Edge &a, const Edge &b) {
        return std::tie(a.low, a.high, a.id) < std::tie(b.low, b.high, b.id);
    }, threads);
    std::vector<bool> rim_vertex(raw.vertices.size());
    std::vector<HalfEdgeId> fans(3 * faces.size());
    std::iota(fans.begin(), fans.end(), 0);
    const auto fan_root = [&](HalfEdgeId id) {
        while (fans[id] != id) {
            fans[id] = fans[fans[id]];
            id = fans[id];
        }
        return id;
    };
    for (std::size_t i = 0; i < edges.size();) {
        const auto first = edges[i++];
        const auto same_edge = [&](const Edge &e) { return e.low == first.low && e.high == first.high; };
        if (i == edges.size() || !same_edge(edges[i])) {
            faces[first.id / 3].binding.boundary_edges |= std::uint8_t(1u << (first.id % 3));
            rim_vertex[first.low] = rim_vertex[first.high] = true;
            continue;
        }
        const auto second = edges[i++];
        if (i < edges.size() && same_edge(edges[i]))
            throw SolveError(MTG_INVALID_ARGUMENT, "Explicit scalp has a non-manifold edge (more than two selected faces)");
        const auto a = first.id, b = second.id;
        if (faces[a / 3].vertices[a % 3] == faces[b / 3].vertices[b % 3])
            throw SolveError(MTG_INVALID_ARGUMENT, "Explicit scalp has duplicate selected triangles");
        faces[a / 3].twins[a % 3] = b;
        faces[b / 3].twins[b % 3] = a;
        const auto same_direction = edge_forward(a) == edge_forward(b);
        for (bool second_endpoint : {false, true}) {
            const auto x = fan_root(a - a % 3 + edge_corner(a, second_endpoint));
            const auto y = fan_root(b - b % 3 + edge_corner(b, same_direction ? second_endpoint : !second_endpoint));
            if (x != y)
                fans[std::max(x, y)] = std::min(x, y);
        }
    }
    std::vector<HalfEdgeId> vertex_fan(raw.vertices.size(), invalid_id);
    for (std::size_t i = 0; i < fans.size(); ++i) {
        auto &fan = vertex_fan[faces[i / 3].vertices[i % 3]];
        const auto root = fan_root(HalfEdgeId(i));
        if (fan != invalid_id && fan != root)
            throw SolveError(MTG_INVALID_ARGUMENT, "Explicit scalp has disconnected face fans at a selected vertex");
        fan = root;
    }
    std::vector<FaceId> island;
    for (std::size_t seed = 0; seed < faces.size(); ++seed) {
        if (faces[seed].orientation)
            continue;
        const auto island_id = ComponentId(scalp.island_count++);
        faces[seed].orientation = 1;
        island.clear();
        island.push_back(FaceId(seed));
        for (std::size_t i = 0; i < island.size(); ++i) {
            const auto id = island[i];
            auto &face = faces[id];
            face.binding.island = island_id;
            for (int k = 0; k < 3; ++k) {
                const auto twin = face.twins[k];
                if (twin < 0)
                    continue;
                auto &neighbor = faces[twin / 3];
                const auto direction = edge_forward(3 * id + k) == edge_forward(twin) ? -1 : 1;
                const auto expected = face.orientation * direction;
                if (!neighbor.orientation) {
                    neighbor.orientation = expected;
                    island.push_back(twin / 3);
                } else if (neighbor.orientation != expected) {
                    throw SolveError(MTG_INVALID_ARGUMENT, "Explicit scalp has a non-orientable selected island");
                }
            }
        }
        orient_scalp_island(s, raw, faces, island, input.flip_normals);
    }

    // Accumulate geometric normals before splitting chart vertices at UV seams.
    std::vector<Vec3d> normal_sum(raw.vertices.size());
    for (const auto &f : faces) {
        const auto n = widen(f.area_normal * float(f.orientation));
        for (auto v : f.vertices) {
            auto &sum = normal_sum[v];
            sum = {sum.x + n.x, sum.y + n.y, sum.z + n.z};
        }
    }
    std::vector<Vec3f> normals(raw.vertices.size());
    for (std::size_t i = 0; i < normals.size(); ++i) {
        const auto n = normal_sum[i];
        const auto magnitude = std::sqrt(dot3(n, n));
        if (!(magnitude > 0.))
            throw SolveError(MTG_INVALID_ARGUMENT, "Explicit scalp has a selected vertex with cancelling normals");
        const auto v = scaled(n, 1. / magnitude);
        normals[i] = {float(v.x), float(v.y), float(v.z)};
    }
    struct ChartCorner { VertexId vertex; Vec2f uv; HalfEdgeId corner; };
    std::vector<ChartCorner> chart;
    chart.reserve(3 * faces.size());
    scalp.mesh.triangles.resize(faces.size());
    scalp.face_binding.reserve(faces.size());
    for (std::size_t f = 0; f < faces.size(); ++f) {
        const auto &face = faces[f];
        auto binding = face.binding;
        if (face.orientation < 0) {
            std::swap(binding.original_corners[1], binding.original_corners[2]);
            ++scalp.flipped_faces;
        }
        binding.boundary_edges = 0;
        for (int k = 0; k < 3; ++k) {
            const auto corner = binding.original_corners[k];
            const auto v = face.vertices[corner];
            chart.push_back({v, face.uv[corner], HalfEdgeId(3 * f + k)});
            if (face.binding.boundary_edges & (1u << corner))
                binding.boundary_edges |= std::uint8_t(1u << k);
            if (rim_vertex[v])
                binding.boundary_vertices |= std::uint8_t(1u << k);
        }
        scalp.face_binding.push_back(binding);
    }
    sort_runs(chart, [](const ChartCorner &a, const ChartCorner &b) {
        return std::tie(a.vertex, a.uv.x, a.uv.y, a.corner) < std::tie(b.vertex, b.uv.x, b.uv.y, b.corner);
    }, threads);
    VertexId output_vertex = invalid_id;
    ChartCorner previous{invalid_id, {}, invalid_id};
    for (const auto &corner : chart) {
        if (corner.vertex != previous.vertex || corner.uv.x != previous.uv.x || corner.uv.y != previous.uv.y) {
            output_vertex = VertexId(scalp.mesh.vertices.size());
            scalp.mesh.vertices.push_back(raw.vertices[corner.vertex]);
            scalp.world_vertices.push_back(world[corner.vertex]);
            scalp.vertex_uv.push_back(corner.uv);
            scalp.vertex_normals.push_back(normals[corner.vertex]);
            previous = corner;
        }
        scalp.mesh.triangles[corner.corner / 3][corner.corner % 3] = output_vertex;
    }
    std::vector<FaceId> ids(faces.size());
    std::iota(ids.begin(), ids.end(), 0);
    scalp.bvh = make_bvh(scalp.mesh, ids, threads);
    return scalp;
}

ScalpSurface fit_scalp(const SourceAnalysis &s, const SolveOptions &o, const CranialRoof &envelope, bool tied = false) {
    constexpr int rings = 24, segments = 96;
    ScalpSurface scalp;
    auto &m = scalp.mesh;
    const auto r = s.cranial.head_radii;
    const float inset = o.scalp_inset_ratio;
    const bool closed_head = s.explicit_head && s.explicit_head->closed_oriented;
    auto dir = [closed_head, tied](int i, int j) {
        float a = 2 * pi * static_cast<float>(j) / segments, c = std::cos(a);
        // Where there is a measured head, include the lateral skin down to
        // the hairline. Coverage checks still mask unroofed chart samples.
        const float sides = closed_head ? .31f * (1.f - c * c) : 0.f;
        // Inferior gather seeds need real follicles, not a descending run
        // from the crown followed by a U-turn. Extend the inferred chart
        // over the occiput, leaving the anterior aperture unchanged.
        const float posterior = tied ? .66f * saturate((.38f - c) / .65f) : 0.f;
        float theta = static_cast<float>(i) / rings *
            (1.46f - .515f * std::pow(std::max(0.f, c), 4.f) + .36f * std::min(0.f, c) * std::min(0.f, c) + sides + posterior);
        return Vec3f{std::sin(theta) * c, std::sin(theta) * std::sin(a), std::cos(theta)};
    };
    std::vector<float> radii((rings + 1) * segments);
    std::vector<float> ceiling(radii.size(), INFINITY);
    for (int i = 0; i <= rings; ++i)
        for (int j = 0; j < segments; ++j) {
            auto d = dir(i, j);
            auto hit =
                ray_cast(s.mesh, s.exterior_bvh, s.cranial.head_center, d, 1.7f * s.cranial.skull_radius);
            const float base = 1 / length({d.x / r.x, d.y / r.y, d.z / r.z});
            float local = hit ? hit->distance : base;
            // Keep the fitted cap below the exterior independently of optical fiber width.
            if (hit)
                ceiling[i * segments + j] = hit->distance - s.frame.canonical_mm(.76f);
            radii[i * segments + j] =
                std::max(.4f * base, std::clamp(local, .85f * base, 1.14f * base) - inset);
            // A pulled occipital sheet is a measured roof, not a free
            // curtain. Seat its inferior follicles below that roof instead
            // of leaving a deep radial void behind the parting.
            if (tied && hit && d.x < 0.f && local < 1.48f * s.cranial.skull_radius) {
                const float weight = saturate((.55f - std::abs(d.y)) / .28f) * saturate((.68f - d.z) / .21f);
                auto &value = radii[i * segments + j];
                value = std::lerp(value, local - .08f * s.cranial.skull_radius, weight);
            }
        }
    for (int pass = 0; pass < 4; ++pass) {
        auto tmp = radii;
        for (int i = 0; i <= rings; ++i)
            for (int j = 0; j < segments; ++j)
                radii[i * segments + j] =
                    .5f * tmp[i * segments + j] +
                    .125f * (tmp[i * segments + (j + segments - 1) % segments] +
                             tmp[i * segments + (j + 1) % segments] + tmp[std::max(0, i - 1) * segments + j] +
                             tmp[std::min(rings, i + 1) * segments + j]);
    }
    for (std::size_t i = 0; i < radii.size(); ++i)
        radii[i] = std::min(radii[i], ceiling[i]);
    // Keep the existing lower chart and its face aperture. Move only its
    // upper vertices in Z, using the outer roof as a clearance constraint.
    const float skull = s.cranial.skull_radius;
    const float depth = s.frame.scene_mm(7.8f);
    auto smooth = [](float t) { t = saturate(t); return t * t * (3.f - 2.f * t); };
    auto seat = [&](Vec3f p) {
        const auto q = p - s.cranial.head_center;
        const float fore = q.x > 0.f ? .91f : 1.06f;
        const float station = length({q.x / fore, q.y / .97f, 0.f}) / skull;
        const float blend = (1.f - smooth((station - .68f) / .31f)) * smooth((q.z / skull - .34f) / .28f);
        if (blend <= 0.f || aperture_zone(s, p))
            return p;
        float roof = envelope.height(p.x, p.y);
        if (!std::isfinite(roof))
            return p;
        if (s.parting.split()) {
            const auto seam = s.parting.at(p.x);
            const float transverse = p.y - seam.y;
            const float end = p.x - seam.x;
            const float spread = std::abs(transverse) / (.32f * skull);
            const float recess = s.frame.scene_mm(2.7f) * (1.f - smooth(spread));
            // Recess the continuous bed under the part without levelling the
            // measured lock banks to the height of a single seam sample.
            roof = std::min(roof - recess, seam.z + .075f * skull - .61f * end * end / skull);
        }
        p.z = std::min(std::lerp(p.z, roof - depth, blend), roof - depth);
        return p;
    };
    m.vertices.push_back(seat(s.cranial.head_center + Vec3f{0, 0, radii[0]}));
    scalp.vertex_uv.push_back({.5f, .5f});
    auto id = [](int i, int j) { return i == 0 ? 0 : 1 + (i - 1) * segments + j % segments; };
    for (int i = 1; i <= rings; ++i)
        for (int j = 0; j < segments; ++j) {
            float a = 2 * pi * static_cast<float>(j) / segments, u = .48f * static_cast<float>(i) / rings;
            scalp.vertex_uv.push_back({.5f + u * std::cos(a), .5f + u * std::sin(a)});
            m.vertices.push_back(seat(s.cranial.head_center + dir(i, j) * radii[i * segments + j]));
            m.triangles.push_back({id(i - 1, j), id(i, j), id(i, j + 1)});
            if (i > 1)
                m.triangles.push_back({id(i - 1, j), id(i, j + 1), id(i - 1, j + 1)});
        }
    if (s.parting.split()) {
        // A scalp chart follows the low-frequency crown, including the part.
        // Recess convex bumps from the source lock lips so they cannot clip a
        // rising shaft. A one-sided filter retains the fitted roof clearance.
        const float skull = s.cranial.skull_radius;
        const auto &part = s.parting;
        const auto fitted = m.vertices;
        std::vector<float> weight(m.vertices.size());
        std::vector<float> roof(m.vertices.size());
        for (std::size_t i = 0; i < fitted.size(); ++i) {
            const auto p = fitted[i];
            const float end = std::min(p.x - part.knots.front().x, part.knots.back().x - p.x);
            weight[i] = smooth((end / skull + .18f) / .36f) *
                smooth((.54f - std::abs(part.distance(p)) / skull) / .43f) *
                smooth(((p.z - s.cranial.head_center.z) / skull - .48f) / .22f);
            roof[i] = p.z - .019f * skull * weight[i];
        }
        std::vector<float> height = roof;
        std::vector<float> sum(m.vertices.size()), weights(m.vertices.size());
        for (unsigned pass = 0; pass < 7; ++pass) {
            std::fill(sum.begin(), sum.end(), 0.f);
            std::fill(weights.begin(), weights.end(), 0.f);
            for (const auto &face : m.triangles)
                for (int k = 0; k < 3; ++k) {
                    const auto i = face[k], j = face[(k + 1) % 3];
                    const auto d = fitted[j] - fitted[i];
                    const float w = 1.f / std::max(.024f * skull, std::hypot(d.x, d.y));
                    sum[i] += height[j] * w;
                    sum[j] += height[i] * w;
                    weights[i] += w;
                    weights[j] += w;
                }
            for (std::size_t i = 0; i < height.size(); ++i)
                if (weight[i] > 0.f && weights[i] > 0.f)
                    height[i] = std::min(height[i], std::max(roof[i] - .047f * skull * weight[i],
                        std::lerp(height[i], sum[i] / weights[i], .65f * weight[i])));
        }
        for (std::size_t i = 0; i < height.size(); ++i)
            m.vertices[i].z = height[i];
    }
    // Keep the measured source roof wherever it clears the real head.
    if (closed_head)
        seat_scalp_on_head(s, o, m);
    std::vector<FaceId> ids(m.triangles.size());
    std::iota(ids.begin(), ids.end(), 0);
    scalp.vertex_normals.resize(m.vertices.size());
    for (const auto t : m.triangles) {
        const auto normal = cross(m.vertices[t[1]] - m.vertices[t[0]], m.vertices[t[2]] - m.vertices[t[0]]);
        for (const auto i : t)
            scalp.vertex_normals[i] = scalp.vertex_normals[i] + normal;
    }
    for (auto &normal : scalp.vertex_normals)
        normal = unit(normal);
    scalp.bvh = make_bvh(m, ids, 1);
    return scalp;
}
SurfaceCloud sample_shell(const SourceAnalysis &s, unsigned threads) {
    // Stratify on the spatial BVH's leaf order, with one reserved representative
    // per connected piece and extrema of each stratum to protect protrusions.
    const auto &seq = s.exterior_bvh.primitives;
    constexpr std::size_t budget = 360000;
    std::vector<FaceId> preferred;
    std::vector<bool> seen;
    for (auto f : seq) {
        auto c = static_cast<std::size_t>(s.faces[f].component);
        if (seen.size() <= c)
            seen.resize(c + 1);
        if (!seen[c]) {
            seen[c] = true;
            preferred.push_back(f);
        }
    }
    const auto reserved = std::min(preferred.size(), budget / 3);
    std::vector<SurfaceSample> samples;
    samples.reserve(std::min(seq.size() + reserved, budget));
    auto add = [&](FaceId f) { samples.push_back({position(s.mesh, f), s.faces[f].normal, {f, mid_bary}}); };
    if (seq.size() <= budget)
        for (auto f : seq)
            add(f);
    else {
        for (std::size_t i = 0; i < reserved; ++i)
            add(preferred[i * preferred.size() / reserved]);
        const auto bins = (budget - reserved) / 2;
        for (std::size_t i = 0; i < bins; ++i) {
            auto a = i * seq.size() / bins, b = (i + 1) * seq.size() / bins;
            auto base = seq[(a + b) / 2], other = base;
            auto p = position(s.mesh, base);
            float best = -1;
            for (auto j = a; j < b; ++j) {
                auto f = seq[j];
                auto v = position(s.mesh, f) - p;
                float score = dot(v, v) * (1.3f - .3f * dot(s.faces[f].normal, s.faces[base].normal));
                if (score > best) {
                    best = score;
                    other = f;
                }
            }
            add(base);
            if (other != base)
                add(other);
        }
    }
    return make_cloud(std::move(samples), threads);
}

// Work on welded positions before cutting the exterior graph. A lined cap
// can have both skins inside the head, even among faces classified exterior.
bool clear_penetrating_shell(SourceAnalysis &s, const TriangleBvh &raw, const SolveOptions &o) {
    const auto &head = *s.explicit_head;
    const auto &weld = s.topology.welded_vertex;
    auto &vertices = s.mesh.vertices;
    const auto &triangles = s.mesh.triangles;
    // Link all incident corners, including UV splits and non-manifold fans.
    std::vector<HalfEdgeId> first(vertices.size(), invalid_id), next(s.topology.twin.size());
    for (HalfEdgeId h = 0; h < HalfEdgeId(next.size()); ++h) {
        const auto v = weld[triangles[h / 3][h % 3]];
        next[h] = first[v];
        first[v] = h;
    }
    std::vector<Vec3f> offset(vertices.size());
    const float margin = s.frame.canonical_mm(o.head_clearance_mm + o.root_radius_mm);
    const float eps = s.frame.canonical_mm(.001f);
    parallel(vertices.size(), o.thread_count, [&](std::size_t i) {
        const auto p = vertices[i];
        if (first[i] < 0 || !reliable_head_inside(head, p).value_or(false))
            return;
        Vec3f normal{};
        for (auto h = first[i]; h >= 0; h = next[h]) {
            const auto &face = s.faces[h / 3];
            if (face.classification != FaceClass::exterior)
                return;
            normal = normal + face.normal * face.twice_area;
        }
        const auto hit = nearest(head.mesh, head.bvh, p, inf, [](FaceId) { return true; });
        if (!hit || dot(hit->position - p, hit->normal) <= eps || dot(normal, hit->normal) <= 0.f)
            return;
        // Don't pull a buried wall through the outer skin. Both BVHs still
        // describe the original geometry throughout this parallel query.
        if (ray_cast(s.mesh, raw, p + hit->normal * eps, hit->normal, inf))
            return;
        // Remove the full depth but fade the extra clearance to zero at
        // contact, without nudging a single outside neighbour.
        const float t = saturate(hit->distance / std::max(margin, eps));
        offset[i] = hit->position - p + hit->normal * (margin * t * t * (3.f - 2.f * t));
    });

    // Steep folds can project onto the same head facet. Pin unsafe moves
    // and recheck their incident faces. Each weld can be withdrawn only once.
    const auto moved = [&](VertexId v) { return dot(offset[v], offset[v]) > 0.f; };
    const auto target = [&](VertexId v) { return vertices[v] + offset[weld[v]]; };
    std::vector<VertexId> pending;
    for (VertexId v = 0; v < VertexId(vertices.size()); ++v)
        if (moved(v))
            pending.push_back(v);
    if (pending.empty())
        return false;
    while (!pending.empty()) {
        const auto v = pending.back();
        pending.pop_back();
        for (auto h = first[v]; h >= 0; h = next[h]) {
            const auto f = h / 3;
            const auto [a, b, c] = triangles[f];
            const auto area = cross(target(b) - target(a), target(c) - target(a));
            if (dot(area, s.faces[f].normal) > 1e-16f)
                continue;
            for (auto corner : triangles[f]) {
                const auto id = weld[corner];
                if (moved(id)) {
                    offset[id] = {};
                    pending.push_back(id);
                }
            }
        }
    }
    bool changed = false;
    for (VertexId v = 0; v < VertexId(vertices.size()); ++v) {
        if (moved(weld[v])) {
            vertices[v] = target(v);
            changed = true;
        }
    }
    return changed;
}
} // namespace

void fit_tail_scalp(SourceAnalysis &s, const SolveOptions &o) {
    if (!s.scalp.is_explicit && !s.explicit_head)
        s.scalp = fit_scalp(s, o, CranialRoof(s), true);
}

SourceAnalysis analyze_source(const MeshView &source, const MeshView *head, const SolveOptions &o,
                              MtgSolveStats &stats, const ExplicitScalpInput *scalp) {
    head_timings = {};
    SourceAnalysis s;
    s.frame = rough_frame(source, o);
    s.mesh = canonical_mesh(source, s.frame, o.thread_count);
    auto ids = measure_faces(s.mesh, s.faces, o.thread_count);
    if (ids.empty())
        throw SolveError(MTG_NO_GROOM, "No nondegenerate source triangles");
    auto raw = make_bvh(s.mesh, ids, o.thread_count);
    s.topology = topology(s.mesh, s.faces, o.thread_count);
    if (o.allow_strips)
        s.strips = find_hair_strips(source, s);
    if (o.front_axis == MTG_FRONT_AUTO) {
        resolve_front(s, raw, ids, o.thread_count);
        for (auto &strip : s.strips)
            for (auto &end : strip.ends)
                end = s.frame.canonical_direction(end);
    }
    const auto classify_shell = [&] {
        fit_head(s, raw);
        auto &frame = s.frame;
        frame.groom_meters_per_canonical_unit = frame.meters_per_world_unit * frame.world_units_per_canonical_unit;
        if (o.meters_per_world_unit == 1.0 && s.cranial.skull_radius * frame.groom_meters_per_canonical_unit > .110)
            frame.groom_meters_per_canonical_unit = .095 / s.cranial.skull_radius;
        auto groups = components(s);
        if (s.strips.empty()) {
            classify(source, s, o, raw, groups);
            classify_aperture(source, s, raw, o);
        }
    };
    classify_shell();
    if (head) {
        auto stage = HeadClock::now();
        MeshBarrier h;
        h.mesh = canonical_mesh(*head, s.frame, o.thread_count);
        std::vector<FaceInfo> info;
        auto usable = measure_faces(h.mesh, info, o.thread_count);
        head_timings.ingest = head_elapsed(stage);
        if (!usable.empty()) {
            stage = HeadClock::now();
            auto twins = topology(h.mesh, info, o.thread_count);
            h.closed_oriented = true;
            double volume = 0;
            for (auto f : usable) {
                const auto t = h.mesh.triangles[f];
                volume += dot(h.mesh.vertices[t[0]], cross(h.mesh.vertices[t[1]], h.mesh.vertices[t[2]]));
                for (int k = 0; k < 3; ++k)
                    if (twins.twin[3 * f + k] < 0)
                        h.closed_oriented = false;
            }
            if (h.closed_oriented && volume < 0)
                for (auto &t : h.mesh.triangles)
                    std::swap(t[1], t[2]);
            if (!h.closed_oriented && !scalp) {
                h.crown_rim_edges.resize(info.size());
                for (auto f : usable) {
                    if (info[f].normal.z <= min_crown_up)
                        continue;
                    for (int k = 0; k < 3; ++k) {
                        const auto twin = twins.twin[3 * f + k];
                        if (twin < 0 || info[twin / 3].normal.z <= min_crown_up)
                            h.crown_rim_edges[f] |= std::uint8_t(1u << k);
                    }
                }
            }
            head_timings.topology = head_elapsed(stage);
            stage = HeadClock::now();
            h.bvh = make_bvh(h.mesh, usable, o.thread_count);
            head_timings.bvh = head_elapsed(stage);
            s.explicit_head = std::move(h);
        } else if (scalp) {
            throw SolveError(MTG_INVALID_ARGUMENT, "Explicit head has no usable collision triangles");
        }
    }
    if (s.explicit_head && s.explicit_head->closed_oriented && s.strips.empty() &&
        clear_penetrating_shell(s, raw, o)) {
        // Face ids, welds and twins are unchanged. Refresh geometric data
        // before classification can remove any exterior graph edges.
        raw = {};
        ids = measure_faces(s.mesh, s.faces, o.thread_count);
        raw = make_bvh(s.mesh, ids, o.thread_count);
        s.cavity = {};
        classify_shell();
    }
    std::array<unsigned, 6> counts{};
    for (const auto &f : s.faces)
        ++counts[static_cast<unsigned>(f.classification)];
    if (!counts[0])
        throw SolveError(MTG_NO_GROOM, "The source has no exterior hair triangles");
    for (std::size_t i = 0; i < s.topology.twin.size(); ++i) {
        auto twin = s.topology.twin[i];
        if (twin >= 0 && (s.faces[i / 3].classification != FaceClass::exterior ||
                          s.faces[twin / 3].classification != FaceClass::exterior))
            s.topology.twin[i] = -1;
    }
    if (counts[0] == ids.size())
        s.exterior_bvh = std::move(raw);
    else {
        components(s);
        s.exterior_bvh = filtered_tree(
            raw, s.mesh, [&](FaceId f) { return s.faces[f].classification == FaceClass::exterior; });
        s.cavity_barrier_bvh = filtered_tree(raw, s.mesh, [&](FaceId f) {
            auto c = s.faces[f].classification;
            return c == FaceClass::cavity || c == FaceClass::neck_plug || c == FaceClass::mannequin;
        });
        raw = {};
    }
    if (!s.strips.empty()) {
        // A card already has a measured emitting surface and longitudinal
        // chart. Do not infer a volume lining, part or recessed skull cap.
        return s;
    }
    measure_profiles(s, o);
    const CranialRoof roof(s);
    measure_parting(s, o, roof);
    const auto scalp_start = HeadClock::now();
    s.scalp = scalp ? build_explicit_scalp(s, *scalp, o.thread_count) : fit_scalp(s, o, roof);
    if (s.scalp.is_explicit) {
        const auto crown = s.cranial.crown_center;
        s.source_crown_roof_z = roof.height(crown.x, crown.y);
        if (!std::isfinite(s.source_crown_roof_z))
            s.source_crown_roof_z = crown.z;
    }
    head_timings.scalp = head_elapsed(scalp_start);
    s.exterior_cloud = sample_shell(s, o.thread_count);
    stats.input_vertex_count = static_cast<unsigned>(s.mesh.vertices.size());
    stats.input_triangle_count = static_cast<unsigned>(s.faces.size());
    stats.active_triangle_count = counts[0];
    stats.degenerate_triangle_count = counts[1];
    stats.cavity_triangle_count = counts[2];
    stats.mannequin_triangle_count = counts[3];
    stats.neck_plug_triangle_count = counts[4];
    stats.accessory_triangle_count = counts[5];
    return s;
}
} // namespace mtg
