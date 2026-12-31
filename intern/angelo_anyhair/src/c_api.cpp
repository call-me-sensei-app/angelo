#include <cmath> // INFINITY in groom_internal.hpp

#include "groom_internal.hpp"

#include "precision_internal.hpp"
#include "tail_gather.hpp"
#include "facial_hair.hpp"

#if defined(MTG_BUILD_CARDS_V2)
#include "card_v2_internal.hpp"
#include "card_wlr.hpp"
// The standalone build.py driver has a fixed translation-unit list.
#ifndef MTG_WLR_SEPARATE_TU
#include "card_wlr_field.cpp"
#include "card_wlr_fit.cpp"
#include "card_wlr_bed.cpp"
#endif
#endif

#include <algorithm>
#include <atomic>
#include <chrono>
#include <condition_variable>
#include <cstdio>
#include <cstdlib>
#include <exception>
#include <functional>
#include <limits>
#include <locale>
#include <memory>
#include <mutex>
#include <sstream>
#include <string_view>
#include <system_error>
#include <thread>

#ifdef __EMSCRIPTEN__
#include <emscripten/emscripten.h>
#define MTG_FACIAL_WASM_EXPORT EMSCRIPTEN_KEEPALIVE
#else
#define MTG_FACIAL_WASM_EXPORT
#endif

#if defined(_WIN32) && !defined(__EMSCRIPTEN__)
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#endif

namespace mtg {

namespace {
#if !defined(__EMSCRIPTEN__) || defined(__EMSCRIPTEN_PTHREADS__)
using RangeWork = std::function<void(std::size_t, std::size_t)>;
thread_local bool in_range_work = false;
std::mutex range_gate;

struct RangeWorkGuard {
    RangeWorkGuard() { in_range_work = true; }
    ~RangeWorkGuard() { in_range_work = false; }
};

struct RangeJob {
    const RangeWork &work;
    const std::size_t count, grain, chunks;
    std::atomic_size_t cursor{};
    std::atomic_bool cancelled{};
    std::mutex error_mutex;
    std::exception_ptr error;

    void run() noexcept {
        RangeWorkGuard guard;
        try {
            while (!cancelled.load(std::memory_order_relaxed)) {
                const auto chunk = cursor.fetch_add(1, std::memory_order_relaxed);
                if (chunk >= chunks)
                    break;
                const auto begin = chunk * grain;
                work(begin, begin + std::min(grain, count - begin));
            }
        } catch (...) {
            std::lock_guard lock(error_mutex);
            if (!error)
                error = std::current_exception();
            cancelled.store(true, std::memory_order_relaxed);
        }
    }
};

#if defined(_WIN32) && !defined(__EMSCRIPTEN__)
void CALLBACK run_range_work(PTP_CALLBACK_INSTANCE, void *context, PTP_WORK) {
    static_cast<RangeJob *>(context)->run();
}

void run_range_team(RangeJob &job, std::size_t workers) {
    // Windows owns and reuses the threads. Drain every DLL callback while the
    // caller is still inside the DLL, so unload needs no joins under loader lock.
    const auto item = CreateThreadpoolWork(run_range_work, &job, nullptr);
    if (!item)
        throw std::system_error(static_cast<int>(GetLastError()), std::system_category(), "CreateThreadpoolWork");
    for (std::size_t i = 0; i < workers; ++i)
        SubmitThreadpoolWork(item);
    job.run();
    WaitForThreadpoolWorkCallbacks(item, TRUE);
    CloseThreadpoolWork(item);
}
#else
class RangePool {
    std::mutex mutex_;
    std::condition_variable ready_, done_;
    RangeJob *job_{};
    std::size_t generation_{}, active_{}, remaining_{};
    bool stopping_{};
    // Modified by Hyperbond Studio Pte. Ltd. (2026, Apache-2.0): portable RAII thread join.
    std::vector<std::thread> workers_;

    void worker(std::size_t id) {
        std::size_t seen = 0;
        std::unique_lock lock(mutex_);
        for (;;) {
            ready_.wait(lock, [&] { return stopping_ || (id < active_ && seen != generation_); });
            if (stopping_)
                return;
            seen = generation_;
            auto *job = job_;
            lock.unlock();
            job->run();
            lock.lock();
            if (--remaining_ == 0)
                done_.notify_one();
        }
    }

public:
    ~RangePool() {
        {
            std::lock_guard lock(mutex_);
            stopping_ = true;
        }
        ready_.notify_all();
        for (auto &w : workers_) {
            if (w.joinable())
                w.join();
        }
    }

    void run(RangeJob &job, std::size_t workers) {
        // Grow before publishing the job, so partial thread creation failure
        // leaves an idle pool and no worker referencing the caller's stack.
        workers_.reserve(workers);
        while (workers_.size() < workers) {
            const auto id = workers_.size();
#if defined(__EMSCRIPTEN_PTHREADS__)
            try {
                workers_.emplace_back([this, id] { worker(id); });
            } catch (const std::system_error &e) {
                // The browser cannot synchronously start an extra Worker after
                // pool exhaustion. Use the team that is already available.
                if (e.code() != std::errc::resource_unavailable_try_again &&
                    e.code() != std::errc::not_enough_memory)
                    throw;
                workers = workers_.size();
                break;
            }
#else
            workers_.emplace_back([this, id] { worker(id); });
#endif
        }
        {
            std::lock_guard lock(mutex_);
            job_ = &job;
            active_ = remaining_ = workers;
            ++generation_;
        }
        ready_.notify_all();
        job.run();
        std::unique_lock lock(mutex_);
        done_.wait(lock, [&] { return remaining_ == 0; });
        active_ = 0;
        job_ = nullptr;
    }
};

#ifdef __EMSCRIPTEN__
thread_local RangePool *solve_range_pool{};

class SolveRangePool {
    std::unique_lock<std::mutex> gate_{range_gate, std::defer_lock};
    RangePool pool_;

public:
    SolveRangePool() {
        if (!in_range_work && !solve_range_pool) {
            gate_.lock();
            solve_range_pool = &pool_;
        }
    }
    ~SolveRangePool() {
        if (gate_.owns_lock())
            solve_range_pool = nullptr;
    }
};
#endif
#endif
#endif
} // namespace

void parallel_ranges(std::size_t count, std::uint32_t requested, std::size_t grain,
                     const std::function<void(std::size_t, std::size_t)> &work) {
    if (!count)
        return;
#if defined(__EMSCRIPTEN__) && !defined(__EMSCRIPTEN_PTHREADS__)
    (void)requested;
    (void)grain;
    work(0, count);
#else
    if (in_range_work) {
        work(0, count);
        return;
    }
    static const auto cpus = std::max(1u, std::thread::hardware_concurrency());
#ifdef __EMSCRIPTEN__
    // build_wasm.py prestarts at most 32 pthreads in addition to the caller.
    const auto budget = std::min(cpus, 33u);
#else
    const auto budget = cpus;
#endif
    grain = std::max(std::size_t{1}, grain);
    const auto chunks = 1 + (count - 1) / grain;
    auto threads = std::min<std::size_t>({requested ? requested : budget, budget, chunks});
    std::unique_lock lock(range_gate, std::defer_lock);
#ifdef __EMSCRIPTEN__
    if (!solve_range_pool) {
        // Outside the solve, leave the browser's pthreads available.
        lock.lock();
        threads = 1;
    }
#else
    lock.lock();
#endif
    if (threads <= 1) {
        RangeWorkGuard guard;
        work(0, count);
        return;
    }
    RangeJob job{work, count, grain, chunks};
#if defined(_WIN32) && !defined(__EMSCRIPTEN__)
    run_range_team(job, threads - 1);
#elif defined(__EMSCRIPTEN__)
    solve_range_pool->run(job, threads - 1);
#else
    static RangePool pool;
    pool.run(job, threads - 1);
#endif
    if (job.error)
        std::rethrow_exception(job.error);
#endif
}

namespace {
Vec3f operator+(Vec3f a, Vec3f b) {
    return {a.x + b.x, a.y + b.y, a.z + b.z};
}
Vec3f operator-(Vec3f a, Vec3f b) {
    return {a.x - b.x, a.y - b.y, a.z - b.z};
}
Vec3f operator*(Vec3f a, float t) {
    return {a.x * t, a.y * t, a.z * t};
}
float dot(Vec3f a, Vec3f b) {
    return a.x * b.x + a.y * b.y + a.z * b.z;
}
float length(Vec3f x) {
    return std::sqrt(dot(x, x));
}
Vec3f unit(Vec3f v) {
    return v * (1.f / std::max(length(v), 1e-20f));
}
Vec3f cross(Vec3f a, Vec3f b) {
    return {a.y * b.z - a.z * b.y, a.z * b.x - a.x * b.z, a.x * b.y - a.y * b.x};
}
float ramp(float x) {
    x = std::clamp(x, 0.f, 1.f);
    return x * x * (3 - 2 * x);
}
void put(std::vector<float> &v, std::size_t i, Vec3f p) {
    v[3 * i] = p.x;
    v[3 * i + 1] = p.y;
    v[3 * i + 2] = p.z;
}
Vec3f get(const std::vector<float> &v, std::size_t i) {
    return {v[3 * i], v[3 * i + 1], v[3 * i + 2]};
}
void invalid(const char *message) {
    throw SolveError(MTG_INVALID_ARGUMENT, message);
}
void limit(const char *message) {
    throw SolveError(MTG_LIMIT_EXCEEDED, message);
}

template <class T> bool aligned(const T *p) {
    return reinterpret_cast<std::uintptr_t>(p) % alignof(T) == 0;
}
template <class T> void header(const T *p) {
    if (!p || !aligned(p))
        invalid("Missing or misaligned ABI descriptor");
    if (p->struct_size != sizeof(T) || p->abi_version != MTG_ABI_VERSION)
        throw SolveError(MTG_ABI_MISMATCH, "Native descriptor size or ABI version mismatch");
}
template <class T> std::span<const T> buffer(const T *p, std::size_t n, bool optional = false) {
    if (!p) {
        if (n && !optional)
            invalid("Required input buffer is null");
        return {};
    }
    const auto base = reinterpret_cast<std::uintptr_t>(p);
    if (!aligned(p))
        invalid("Misaligned input buffer");
    if (n > std::size_t(PTRDIFF_MAX) / sizeof(T) || n > (UINTPTR_MAX - base) / sizeof(T))
        limit("Input buffer address overflow");
    return {p, n};
}
void finite_buffer(std::span<const float> values) {
    if (std::any_of(values.begin(), values.end(), [](float x) { return !std::isfinite(x); }))
        invalid("Non-finite mesh or material data");
}
void validate_texture(const MtgTextureView *v, bool normal) {
    if (!v)
        return;
    if (!aligned(v))
        invalid("Misaligned texture descriptor");
    if (v->struct_size != sizeof(*v))
        throw SolveError(MTG_ABI_MISMATCH, "Texture descriptor size mismatch");
    if (v->reserved || !v->width || !v->height || v->row_order > MTG_ROW_V1_FIRST ||
        v->wrap_u > MTG_WRAP_CLIP || v->wrap_v > MTG_WRAP_CLIP ||
        (normal ? v->encoding != MTG_RGB_NORMAL_GL : v->encoding > MTG_RGB_SRGB))
        invalid("Invalid texture dimensions, sampling or encoding");
    std::uint64_t row = std::uint64_t(v->width) * 4 * sizeof(float);
    auto stride = v->row_stride_bytes ? v->row_stride_bytes : row;
    if (stride < row || stride % alignof(float) || row > v->byte_count ||
        (v->height > 1 && stride > (v->byte_count - row) / (v->height - 1)))
        invalid("Texture stride or byte count is too small");
    auto span = buffer(v->pixels_rgba, ((v->height - 1) * stride + row) / sizeof(float));
    for (std::uint32_t y = 0; y < v->height; ++y) {
        auto pixels = span.subspan(std::uint64_t(y) * (stride / sizeof(float)), row / sizeof(float));
        finite_buffer(pixels);
        if (normal)
            for (std::size_t i = 0; i < pixels.size(); i += 4)
                for (int k = 0; k < 3; ++k)
                    if (pixels[i + k] < 0 || pixels[i + k] > 1)
                        invalid("NormalGL channels must lie in [0,1]");
    }
}
MeshView validate_mesh(const MtgInputMesh *m) {
    header(m);
    const auto v = std::size_t(m->vertex_count), f = std::size_t(m->triangle_count);
    if (v < 3 || !f)
        invalid("Mesh needs vertices and triangles");
    if (v > INT32_MAX || f > INT32_MAX / 3 || m->material_count > INT32_MAX)
        limit("Mesh exceeds signed index domain");
    if (m->color_domain > MTG_COLOR_CORNER ||
        ((m->color_domain == MTG_COLOR_NONE) != (m->colors_rgba == nullptr)))
        invalid("Mesh color domain/pointer mismatch");
    if (!m->material_count && (m->materials || m->triangle_material_slot))
        invalid("Empty material table must use null pointers");
    MeshView view{buffer(m->positions_xyz, 3 * v),
                  buffer(m->triangle_indices, 3 * f),
                  buffer(m->triangle_uv, 6 * f, true),
                  buffer(m->normal_triangle_uv, 6 * f, true),
                  buffer(m->colors_rgba, m->color_domain == MTG_COLOR_NONE
                                             ? 0
                                             : 4 * (m->color_domain == MTG_COLOR_VERTEX ? v : 3 * f)),
                  buffer(m->materials, m->material_count),
                  buffer(m->triangle_material_slot, f, m->material_count <= 1),
                  m->color_domain};
    finite_buffer(view.world_positions_xyz);
    finite_buffer(view.triangle_uv);
    finite_buffer(view.normal_triangle_uv);
    finite_buffer(view.colors_rgba);
    for (auto i : view.triangle_indices)
        if (i < 0 || std::size_t(i) >= v)
            invalid("Triangle vertex index out of range");
    for (auto i : view.triangle_material_slot)
        if (i < -1 || i >= std::int32_t(m->material_count))
            invalid("Triangle material slot out of range");
    for (auto &mat : view.materials) {
        if (mat.reserved)
            invalid("Material reserved field must be zero");
        finite_buffer(mat.base_color_linear_rgb);
        validate_texture(mat.base_color, false);
        validate_texture(mat.normal_gl, true);
    }
    return view;
}
std::optional<MtgNeuralFlowPriorV1> validate_flow_prior(const MtgNeuralFlowPriorV1 *prior, std::size_t faces) {
    if (!prior)
        return {};
    if (!aligned(prior))
        invalid("Misaligned neural flow prior descriptor");
    if (prior->struct_size != sizeof(*prior))
        throw SolveError(MTG_ABI_MISMATCH, "Neural flow prior descriptor size mismatch");
    if (prior->flags || prior->face_count != faces)
        invalid("Neural flow prior requires zero flags and one row per source face");
    const auto parameter = [](float x, float fallback) {
        if (!std::isfinite(x) || x > 1.f)
            invalid("Neural flow prior parameters must be finite and at most one");
        return x > 0.f ? x : fallback;
    };
    auto validated = *prior;
    validated.flow_min_confidence = parameter(prior->flow_min_confidence, .35f);
    validated.cut_threshold = parameter(prior->cut_threshold, .50f);
    validated.flow_blend_weight = parameter(prior->flow_blend_weight, .85f);
    const auto dirs = buffer(prior->face_dir_canonical_xyz, 3 * faces);
    const auto confidence = buffer(prior->face_confidence, faces);
    const auto cuts = buffer(prior->halfedge_cut_prob, 3 * faces);
    if (std::any_of(dirs.begin(), dirs.end(), [](float x) { return !std::isfinite(x); }))
        invalid("Neural face directions must be finite");
    if (std::any_of(confidence.begin(), confidence.end(), [](float x) { return !(x >= 0.f && x <= 1.f); }))
        invalid("Neural face confidence must lie in [0,1]");
    if (std::any_of(cuts.begin(), cuts.end(), [](float x) { return std::isfinite(x) && x > 1.f; }))
        invalid("Neural cut probabilities cannot exceed one");
    return validated;
}
std::optional<ExplicitScalpInput> validate_scalp_input(const MtgScalpInputV1 *scalp, bool require_uv = true) {
    if (!scalp)
        return {};
    if (!aligned(scalp))
        invalid("Misaligned explicit scalp descriptor");
    if (scalp->struct_size != sizeof(*scalp) || scalp->version != MTG_SCALP_INPUT_V1_VERSION)
        throw SolveError(MTG_ABI_MISMATCH, "Explicit scalp descriptor size or version mismatch");
    if (scalp->flags & ~MTG_SCALP_FLAG_FLIP_NORMALS)
        invalid("Unknown explicit scalp flag");
    if (!scalp->mesh) {
        if (scalp->face_mask || scalp->face_mask_count || scalp->flags)
            invalid("Explicit scalp mask or flags require a mesh");
        return {};
    }
    const auto *mesh = scalp->mesh;
    header(mesh);
    const auto vertices = std::size_t(mesh->vertex_count), faces = std::size_t(mesh->triangle_count);
    if (vertices < 3 || !faces)
        invalid("Explicit scalp needs vertices and triangles");
    if (vertices > INT32_MAX || faces > INT32_MAX / 3)
        limit("Explicit scalp exceeds signed index domain");
    if (!require_uv && (vertices > 5000000 || faces > 10000000))
        limit("Facial skin exceeds the mesh budget");
    if ((scalp->face_mask || scalp->face_mask_count) &&
        (!scalp->face_mask || scalp->face_mask_count != faces))
        invalid("Explicit scalp mask must contain one byte per input triangle");
    if (require_uv && !mesh->triangle_uv)
        invalid("Explicit scalp requires face-corner triangle UVs");
    ExplicitScalpInput view{buffer(mesh->positions_xyz, 3 * vertices), buffer(mesh->triangle_indices, 3 * faces),
        buffer(mesh->triangle_uv, mesh->triangle_uv ? 6 * faces : 0), buffer(scalp->face_mask, scalp->face_mask_count),
        (scalp->flags & MTG_SCALP_FLAG_FLIP_NORMALS) != 0};
    finite_buffer(view.world_positions_xyz);
    for (auto index : view.triangle_indices)
        if (index < 0 || std::size_t(index) >= vertices)
            invalid("Explicit scalp triangle vertex index out of range");
    if (!view.face_mask.empty()) {
        bool selected = false;
        for (auto value : view.face_mask) {
            if (value > 1)
                invalid("Explicit scalp mask values must be 0 or 1");
            selected |= value == 1;
        }
        if (!selected)
            invalid("Explicit scalp mask selects no triangles");
    }
    return view;
}
SolveOptions validate_options(const MtgSolveConfig *c, bool groom_sampling = true) {
    SolveOptions o;
    if (!c)
        return o;
    header(c);
    if (c->reserved || c->front_axis > MTG_FRONT_NEG_Y || c->parting_mode > MTG_PART_WHORL ||
        c->flow_precision > MTG_FLOW_FINE)
        invalid("Unknown solve option");
    if (groom_sampling) {
        if (c->points_per_curve && c->points_per_curve < 3)
            invalid("points_per_curve must be zero or at least three");
        if (c->max_macro_locks > MTG_MAX_MACRO_LOCKS)
            limit("Macro lock count exceeds ABI limit");
    }
    if (!std::isfinite(c->meters_per_world_unit) || c->meters_per_world_unit <= 0 ||
        !std::isfinite(c->root_radius_mm) || c->root_radius_mm <= 0 ||
        !(c->tip_radius_mm > 0 && c->tip_radius_mm <= c->root_radius_mm) ||
        !(c->volume_loft >= .3f && c->volume_loft <= 2) ||
        !(c->scalp_inset_ratio >= 0 && c->scalp_inset_ratio < 1) || !std::isfinite(c->head_clearance_mm) ||
        c->head_clearance_mm < 0 || !(c->depth_step_mm > 0) || !std::isfinite(c->depth_step_mm))
        invalid("Invalid physical solve parameters");
    for (auto x : c->fallback_color_linear_rgb)
        if (!(x >= 0 && x <= 1))
            invalid("Invalid linear fallback color");
    o.front_axis = c->front_axis;
    o.parting_mode = c->parting_mode;
    o.flow_precision = c->flow_precision;
    o.seed = c->seed;
    o.thread_count = c->thread_count;
    if (groom_sampling) {
        o.strand_count = c->strand_count;
        if (c->points_per_curve)
            o.points_per_curve = c->points_per_curve;
        if (c->max_macro_locks)
            o.max_macro_locks = c->max_macro_locks;
        if ((std::uint64_t(std::max(c->strand_count, 1u)) + 1) * o.points_per_curve > INT32_MAX)
            limit("Curve budget exceeds signed point domain");
    }
    o.meters_per_world_unit = c->meters_per_world_unit;
    o.root_radius_mm = c->root_radius_mm;
    o.tip_radius_mm = c->tip_radius_mm;
    o.volume_loft = c->volume_loft;
    o.scalp_inset_ratio = c->scalp_inset_ratio;
    o.head_clearance_mm = c->head_clearance_mm;
    o.depth_step_mm = c->depth_step_mm;
    std::copy_n(c->fallback_color_linear_rgb, 3, o.fallback_color.begin());
    return o;
}

void allocate(GroomStorage &g, std::size_t n, std::size_t p) {
    auto &c = g.curves;
    c.offsets.resize(n + 1);
    c.root_uv.resize(2 * n);
    c.root_triangle.resize(n);
    c.root_barycentric.resize(3 * n);
    c.groom_guide.resize(n);
    c.lock_id.resize(n);
    c.parent_lock_id.resize(n);
    c.parent_u.resize(n);
    c.guide_curve_index.resize(n);
    c.volume_layer.resize(n);
    c.volume_depth.resize(n);
    c.feather_tip.resize(n);
    c.density_key.resize(n);
    c.flyaway_key.resize(n);
    c.source_component.resize(n);
    c.attachment_component.resize(n);
    c.foreground_tier.resize(n);
    c.updo_region.resize(n);
    c.braid_bundle.resize(n);
    c.scalp_gather_end.resize(n);
    auto &q = g.points;
    q.positions_xyz.resize(3 * p);
    q.radius.resize(p);
    q.source_color_rgba.resize(4 * p);
    q.clump_offset_xyz.resize(3 * p);
    q.finish_allowance.resize(p);
    q.ombre_factor.resize(p);
    q.ribbon_spread_xyz.resize(3 * p);
    q.ribbon_finish.resize(p);
    q.ribbon_normal_xyz.resize(3 * p);
    q.outward_allowance.resize(p);
    q.flyaway_gain.resize(p);
    q.volume_depth.resize(p);
    q.inner_ao.resize(p);
    q.surf_normal_xyz.resize(3 * p);
    q.cav_eligible.resize(p);
    q.cav_3q.resize(p);
    q.parent_point_u.resize(p);
    q.xpbd_bind_u.resize(p);
}
// Match synthesize_clumps' maximum unbound draw. A structural guide is
// not thinned even when its sampled layer happens to be Halo.
float shaft_ceiling(const SourceAnalysis &a, const SolveOptions &o, const DraftCurve &curve) {
    constexpr float max_draw = .84f + .31f;
    const float halo_factor = curve.kind != CurveKind::macro_guide && curve.layer == MTG_LAYER_HALO ? .86f : 1.f;
    return a.frame.canonical_mm(o.root_radius_mm) * (max_draw * halo_factor);
}

std::pair<float, float> cavity_masks(const SourceAnalysis &a, Vec3f p, Vec3f normal, bool undercoat) {
    const auto &c = a.cavity;
    const auto h = a.cranial.head_center;
    const float r = a.cranial.skull_radius;
    const float x = (p.x - h.x) / r, y = (p.y - h.y) / r;
    // The visible footprint widens on the rear wall. Feather the lower and
    // lateral edges into exterior fibers while keeping the foreground bright.
    const float spread = 1.03f + .75f * ramp((-x + .10f) / .86f);
    const float contour = .18f * r * ramp((std::abs(y) - .64f) / .94f);
    const float top = c.z_max + .14f * r - contour;
    const float bottom = c.z_min - .24f * r + contour;
    if (std::abs(y) > spread + .26f || p.z < bottom || p.z > top)
        return {};
    const float cavity_height = ramp((top - p.z) / (.34f * r)) * ramp((p.z - bottom) / (.51f * r));
    const float transverse = ramp((spread + .26f - std::abs(y)) / .61f);
    const float recessed = ramp((c.aperture_x - p.x - .090f * r) / (.33f * r));
    const float radial = (x * normal.x + y * normal.y) / std::max(.05f, std::hypot(x, y));
    const float inside = ramp((-.08f - radial) / .32f);
    const float rear = ramp((-.14f - x) / .41f);
    const float width = transverse * std::max(rear, inside);
    const float body = cavity_height * std::max(width * recessed, undercoat ? transverse : 0.f);
    const float lateral_normal = normal.y * std::copysign(1.f, y);
    const float side = ramp((std::abs(y) - .30f) / .25f) * ramp((.14f - lateral_normal) / .36f);
    return {body, cavity_height * transverse * recessed * inside * side};
}
std::optional<SurfaceHit> refresh(const SourceAnalysis &a, const FlowAndFeatures &f, const DraftCurve &c,
                                  const PathSample &p) {
    auto id = p.support.face;
    if (!a.strips.empty() && id >= 0) {
        // Retain UV provenance after skin projection, including on overlapping cards.
        const auto t = a.mesh.triangles[id];
        const auto w = p.support.barycentric;
        const auto q = a.mesh.vertices[t[0]] * w.x + a.mesh.vertices[t[1]] * w.y + a.mesh.vertices[t[2]] * w.z;
        return SurfaceHit{p.support, q, a.faces[id].normal, length(q - p.position)};
    }
    SurfaceFilter filter{p.outward, .40f, id >= 0 ? a.faces[id].component : c.source_component,
                         id >= 0 ? f.feature_by_face[id] : c.feature, f.feature_by_face};
    float reach = std::max(a.frame.canonical_mm(10), .12f * a.cranial.skull_radius);
    if (id >= 0) {
        const auto &t = a.mesh.triangles[id];
        auto v0 = a.mesh.vertices[t[0]], e = a.mesh.vertices[t[1]] - v0, b = a.mesh.vertices[t[2]] - v0;
        auto n = a.faces[id].normal, delta = p.position - v0;
        float height = dot(n, delta), area = a.faces[id].twice_area;
        if (area > 0 && dot(n, p.outward) >= .4f) {
            float y = dot(cross(delta, b), n) / area, z = dot(cross(e, delta), n) / area, x = 1 - y - z;
            if (x >= 0 && y >= 0 && z >= 0 && std::abs(height) < reach)
                return SurfaceHit{{id, {x, y, z}}, p.position - n * height, n, std::abs(height)};
        }
    }
    auto hit = nearest_exterior_seeded(a, p.position, reach, filter, id);
    if (!hit && id >= 0) {
        // Root launches and recessed undercoat may be far from the scan. Use
        // the known source triangle for albedo without labeling it as a close hit.
        const auto &t = a.mesh.triangles[id];
        auto w = p.support.barycentric;
        auto q = a.mesh.vertices[t[0]] * w.x + a.mesh.vertices[t[1]] * w.y + a.mesh.vertices[t[2]] * w.z;
        hit = SurfaceHit{p.support, q, a.faces[id].normal, length(q - p.position)};
    }
    return hit;
}
// Only a near, outward-facing, unoccluded outer skin can release wisps.
// A refresh fallback may be a distant color witness, not surface evidence.
float canopy_exposure(const SourceAnalysis &a, const DraftCurve &curve, const DraftPoint &p,
                      Vec3f outward, const std::optional<SurfaceHit> &hit, bool plume, float mm) {
    const auto x = p.sample.position, radial = x - a.cranial.head_center;
    const float r = a.cranial.skull_radius;
    if (p.sample.support.face < 0 || p.volume_depth < .60f ||
        (radial.z < .38f * r && std::abs(radial.y) < .64f * r) || radial.z < -1.35f * r ||
        dot(outward, unit(radial)) < .12f)
        return 0.f;
    // The medial rail's support can be on the opposite face of a plume.
    const auto wall = plume ? nearest_exterior(a, x, 2.4f * mm, {outward, .45f, curve.source_component}) : hit;
    if (!wall || wall->distance > 2.4f * mm || dot(wall->normal, outward) < .45f ||
        dot(x - wall->position, wall->normal) < -1.5f * mm ||
        a.faces[wall->ref.face].classification != FaceClass::exterior)
        return 0.f;
    const auto origin = wall->position + outward * (.08f * mm);
    if (ray_cast(a.mesh, a.exterior_bvh, origin, outward, 6.f * mm, wall->ref.face) ||
        crosses_cavity(a, x, origin + outward * (6.f * mm)))
        return 0.f;
    return ramp((p.volume_depth - .60f) / .20f) * ramp((2.4f * mm - wall->distance) / (1.5f * mm));
}

// A peeled cavity is not a solid. Use its BVH leaf boxes as a conservative
// lower bound for a whole displacement ball, not just a ray along the normal.
float peeled_room(const TriangleBvh &tree, std::uint32_t node, Vec3f x, float limit) {
    const auto &b = tree.nodes[node];
    const Vec3f closest{std::clamp(x.x, b.bounds.min.x, b.bounds.max.x),
                        std::clamp(x.y, b.bounds.min.y, b.bounds.max.y),
                        std::clamp(x.z, b.bounds.min.z, b.bounds.max.z)};
    const auto delta = x - closest;
    if (dot(delta, delta) >= limit * limit)
        return limit;
    if (b.count)
        return length(delta);
    limit = peeled_room(tree, b.first, x, limit);
    return limit > 0.f ? peeled_room(tree, b.first + 1, x, limit) : 0.f;
}

// Finish adds loft *after* limiting the blurred child spread. Both together
// must fit every affected endpoint-clamped, order-four NURBS span. Its two
// inner Bezier controls divide the central edge in thirds (halves beside a
// clamped end); a shared endpoint bisects the neighboring inner controls.
void constrain_finish_spans(const SourceAnalysis &a, std::span<const DraftPoint> path, float padding,
                            std::span<float> spread, std::span<float> relief) {
    const auto at = [&](std::size_t j) { return path[j].sample.position; };
    const auto inner = [&](std::size_t i, bool second) {
        const float t = float((i > 0) + int(second)) / float(1 + (i > 0) + (i + 4 < path.size()));
        return at(i + 1) + (at(i + 2) - at(i + 1)) * t;
    };
    for (std::size_t i = 0; i + 3 < path.size(); ++i) {
        float requested = 0.f, radius = 0.f;
        for (auto k = i; k < i + 4; ++k) {
            requested = std::max(requested, spread[k] + relief[k]);
            radius = std::max(radius, path[k].radius);
        }
        if (!(requested > 0.f))
            continue;
        const auto b = inner(i, false), c = inner(i, true);
        const auto start = i ? (inner(i - 1, true) + b) * .5f : at(0);
        const auto end = i + 4 < path.size() ? (c + inner(i + 1, false)) * .5f : at(i + 3);
        const auto center = (start + end) * .5f;
        const float extent = std::max({length(start - center), length(b - center),
                                       length(c - center), length(end - center)});
        // GN Radius Scale <= 4, variation <= 1.06; density and taper only shrink.
        const float reserve = extent + padding + (4.f * 1.06f) * radius;
        float room = available_solid_room(a, center, reserve, requested);
        if (room > 0.f && !a.cavity_barrier_bvh.nodes.empty())
            room = std::min(room, std::max(0.f, peeled_room(a.cavity_barrier_bvh, 0, center, reserve + room) - reserve));
        if (room > 0.f && a.scalp.is_explicit && near_scalp(a.scalp, center, reserve + room))
            room = 0.f;
        if (room < requested) {
            for (auto k = i; k < i + 4; ++k) {
                spread[k] = std::min(spread[k], room);
                relief[k] = std::min(relief[k], room - spread[k]);
            }
        }
    }
}

// Check ranges before any parallel subspan or donor lookup. The pack loop
// checks the actual float32 positions, radii and stations as it writes them.
void validate_head_layout(const SourceAnalysis &a, const GroomDraft &d) {
    const auto guides = d.guide_curve_count;
    if (!guides || guides >= d.curves.size())
        throw SolveError(MTG_INTERNAL_ERROR, "Head groom requires guide and render populations");
    if (d.points.size() > INT32_MAX)
        limit("Head groom exceeds signed point domain");
    std::size_t offset = 0;
    for (std::size_t i = 0; i < d.curves.size(); ++i) {
        const auto &c = d.curves[i];
        if (c.points.first != offset || c.points.count < 2 || c.points.count > d.points.size() - offset)
            throw SolveError(MTG_INTERNAL_ERROR, "Head groom has invalid curve offsets");
        offset += c.points.count;
        if (c.scalp_gather_end >= c.points.count || c.authored_shell_entry >= c.points.count ||
            unsigned(c.pin.triangle) >= a.scalp.mesh.triangles.size())
            throw SolveError(MTG_INTERNAL_ERROR, "Head groom has an invalid root or departure");
        if ((c.kind == CurveKind::macro_guide) != (i < guides) ||
            (i < guides ? c.guide_curve_index != int(i) : unsigned(c.guide_curve_index) >= guides))
            throw SolveError(MTG_INTERNAL_ERROR, "Head groom has an invalid guide reference");
    }
    if (offset != d.points.size())
        throw SolveError(MTG_INTERNAL_ERROR, "Head groom offsets do not cover the point buffer");
}

GroomStorage pack_groom(const MeshView &mesh, const SourceAnalysis &a, const FlowAndFeatures &f,
                        const SolveOptions &o, const GroomDraft &d, MtgSolveStats &stats,
                        std::span<const motion_detail::DriverMatch> drivers) {
    GroomStorage g;
    auto &sc = g.scalp;
    const auto &scalp = a.scalp.mesh;
    sc.positions_xyz.resize(scalp.vertices.size() * 3);
    sc.vertex_uv.resize(scalp.vertices.size() * 2);
    sc.triangle_indices.reserve(scalp.triangles.size() * 3);
    for (std::size_t i = 0; i < scalp.vertices.size(); ++i) {
        put(sc.positions_xyz, i, a.scalp.is_explicit ? a.scalp.world_vertices[i]
                                                    : a.frame.world_position(scalp.vertices[i]));
        sc.vertex_uv[2 * i] = a.scalp.vertex_uv[i].x;
        sc.vertex_uv[2 * i + 1] = a.scalp.vertex_uv[i].y;
    }
    for (auto &tri : scalp.triangles)
        sc.triangle_indices.insert(sc.triangle_indices.end(), tri.begin(), tri.end());
    auto n = d.curves.size(), np = d.points.size();
    allocate(g, n, np);
    auto &cv = g.curves;
    auto &pt = g.points;
    cv.offsets.back() = std::int32_t(np);
    const float mm = a.frame.canonical_mm(1), scale = a.frame.world_length(1);
    std::vector<float> support_mm(np, -1.f);
    const float plume_reach = 4.5f * mm;
    const float finish_padding = (o.head_clearance_mm + .055f) * mm;
    parallel_ranges(n, o.thread_count, 32, [&](std::size_t first, std::size_t last) {
        std::vector<std::optional<SurfaceHit>> hits;
        std::vector<Vec3f> normals, ribbon_axes;
        std::vector<float> spread, relief, stations, plume_room;
        for (auto i = first; i < last; ++i) {
            auto &c = d.curves[i];
            auto path = std::span(d.points).subspan(c.points.first, c.points.count);
            const float ceiling = shaft_ceiling(a, o, c);
            cv.offsets[i] = int(c.points.first);
            cv.groom_guide[i] = int(c.kind == CurveKind::macro_guide);
            cv.lock_id[i] = c.lock_id;
            cv.parent_lock_id[i] = invalid_id;
            cv.parent_u[i] = no_parent_u;
            cv.guide_curve_index[i] = c.guide_curve_index;
            cv.volume_layer[i] = c.layer;
            cv.feather_tip[i] = c.feather_tip;
            cv.density_key[i] = c.density_key;
            cv.flyaway_key[i] = c.flyaway_key;
            cv.source_component[i] = c.source_component;
            cv.attachment_component[i] = c.attachment_component;
            cv.foreground_tier[i] = c.foreground_tier;
            cv.updo_region[i] = c.updo_region;
            cv.braid_bundle[i] = c.braid_bundle;
            cv.scalp_gather_end[i] = std::int32_t(c.scalp_gather_end);
            cv.root_triangle[i] = c.pin.triangle;
            put(cv.root_barycentric, i, c.pin.barycentric);
            const auto uv = a.scalp.is_explicit && c.pin.triangle >= 0
                ? scalp_pin_uv(a.scalp, c.pin.triangle, c.pin.barycentric) : c.pin.uv;
            cv.root_uv[2 * i] = uv.x;
            cv.root_uv[2 * i + 1] = uv.y;
            const auto witness =
                std::find_if(path.begin(), path.end(), [](auto &p) { return p.sample.support.face >= 0; });
            const auto launch_color = witness == path.end()
                                          ? o.fallback_color
                                          : sample_base_color(mesh, witness->sample.support, o.fallback_color);
            const auto tangent_at = [&](std::size_t j) {
                return unit(path[std::min(j + 1, path.size() - 1)].sample.position -
                            path[j ? j - 1 : j].sample.position);
            };
            const bool cutout = !a.strips.empty() && a.strips[c.feature].mask;
            const bool plume = length(c.plume_width_axis) > .5f;
            const auto end = path.back().sample.position - a.cranial.head_center;
            const bool undercoat = c.kind == CurveKind::conformal_undercoat;
            const bool structured = c.braid_bundle >= 0 || c.updo_region == MTG_UPDO_COIL;
            const bool loose = !structured && c.updo_region < 0 &&
                (c.kind == CurveKind::fiber || c.kind == CurveKind::lateral_fill);
            const bool canopy = loose && c.layer >= MTG_LAYER_CANOPY;
            // Decorrelate selection from both the Density cutoff and the GN
            // child azimuth, keeping the decision constant along each fiber.
            const float wisp_key = std::fmod(c.density_key + c.flyaway_key, 1.f);
            const bool wisp = canopy && wisp_key < (c.layer == MTG_LAYER_HALO ? .34f : .12f);
            std::span<const DraftPoint> guide;
            if (loose && c.guide_curve_index >= 0 && std::size_t(c.guide_curve_index) < d.guide_curve_count) {
                const auto &master = d.curves[c.guide_curve_index];
                // Strips and legacy pack callers have no head-domain chart.
                const auto match = drivers.empty() ? motion_detail::driver_match(c, master, true) : drivers[i];
                if (match == motion_detail::DriverMatch::exact)
                    guide = std::span(d.points).subspan(master.points.first, master.points.count);
            }
            const bool free_curl = !undercoat && !plume && !c.stem_routed && c.braid_bundle < 0 && c.updo_region < 0 &&
                (c.feature < 0 || f.features[c.feature].kind != FeatureKind::ahoge) && end.z < -2.05f * a.cranial.skull_radius &&
                std::abs(end.y) > .48f * a.cranial.skull_radius;
            ribbon_axes.clear();
            plume_room.clear();
            if (plume) {
                ribbon_axes.resize(path.size());
                const auto join = c.scalp_gather_end;
                const auto tangent = tangent_at(join);
                ribbon_axes[join] = unit(c.plume_width_axis - tangent * dot(c.plume_width_axis, tangent));
                const auto carry = [&](std::size_t from, std::size_t to) {
                    const auto axis = transport_section(ribbon_axes[from], tangent_at(from), tangent_at(to));
                    ribbon_axes[to] = dot(axis, ribbon_axes[from]) < 0.f ? axis * -1.f : axis;
                };
                for (std::size_t j = join; j > 0; --j)
                    carry(j, j - 1);
                for (std::size_t j = join + 1; j < path.size(); ++j)
                    carry(j - 1, j);
                if (canopy) {
                    // The section axis is an unoriented line. GN uses T x N
                    // as its width axis, hence N = width x T. Pick one sign
                    // for the whole carried frame, never flip at a local cut.
                    float alignment = 0.f;
                    for (std::size_t j = join + 1; j < path.size(); ++j)
                        alignment += dot(cross(ribbon_axes[j], tangent_at(j)),
                                         unit(path[j].sample.position - a.cranial.head_center));
                    if (alignment < 0.f)
                        for (auto &axis : ribbon_axes)
                            axis = axis * -1.f;
                }
                if (c.kind != CurveKind::macro_guide) {
                    const SurfaceFilter filter{{}, -1.f, c.source_component};
                    plume_room.assign(path.size(), plume_reach);
                    for (std::size_t j = join + 1; j < path.size(); ++j) {
                        const auto from = path[j - 1].sample.position;
                        const auto to = path[j].sample.position;
                        float room = plume_reach;
                        for (float u : {.25f, .5f, .75f, 1.f}) {
                            const auto wall = nearest_exterior(a, from + (to - from) * u, plume_reach, filter);
                            room = std::min(room, wall ? std::max(0.f, plume_reach - wall->distance) : 0.f);
                            if (room == 0.f)
                                break;
                        }
                        plume_room[j - 1] = std::min(plume_room[j - 1], room);
                        plume_room[j] = room;
                    }
                }
            }
            hits.resize(path.size());
            normals.resize(path.size());
            spread.resize(path.size());
            relief.resize(path.size());
            stations.resize(path.size());
            for (std::size_t j = 0; j < path.size(); ++j) {
                const auto &p = path[j].sample;
                hits[j] = refresh(a, f, c, p);
                const auto tangent = tangent_at(j);
                const auto raw = hits[j] && dot(hits[j]->normal, p.outward) > .50f ?
                    unit(hits[j]->normal * .57f + p.outward * .43f) : p.outward;
                const auto prior = j ? transport_section(normals[j - 1], tangent_at(j - 1), tangent) : p.outward;
                auto normal = unit(raw - tangent * dot(raw, tangent));
                if (length(normal) < .5f)
                    normal = unit(prior - tangent * dot(prior, tangent));
                if (j && dot(prior, normal) < 0.f)
                    normal = normal * -1.f;
                const auto step = j ? length(p.position - path[j - 1].sample.position) : 0.f;
                stations[j] = j ? stations[j - 1] + step : 0.f;
                const float follow = j ? step / (step + 6.f * mm) : 1.f;
                normals[j] = unit(prior * (1.f - follow) + normal * follow);
            }
            if (!plume) {
                for (std::size_t j = path.size() - 1; j-- > 0;) {
                    const auto prior = transport_section(normals[j + 1], tangent_at(j + 1), tangent_at(j));
                    const float blend = 3.f * mm / (stations[j + 1] - stations[j] + 6.f * mm);
                    if (dot(prior, normals[j]) >= 0.f)
                        normals[j] = unit(normals[j] * (1.f - blend) + prior * blend);
                }
            }
            const float distance = stations.back();
            const auto departure = std::max(c.scalp_gather_end, c.authored_shell_entry);
            const float gather_distance = departure < stations.size() ? stations[departure] : distance;
            float depth_sum = 0;
            for (std::size_t j = 0; j < path.size(); ++j) {
                auto &p = path[j];
                auto k = c.points.first + j;
                auto x = p.sample.position;
                const float cumulative = stations[j];
                float u = cumulative / std::max(distance, 1e-20f);
                const auto tangent = tangent_at(j);
                const auto &hit = hits[j];
                auto normal = hit ? hit->normal : p.sample.outward;
                auto rgb = hit ? sample_base_color(mesh, hit->ref, launch_color) : launch_color;
                if (j && p.sample.support.face >= 0 && hit && !cv.groom_guide[i])
                    support_mm[k] = float(a.frame.millimeters(hit->distance));
                auto world = a.frame.world_position(x);
                if (!j && c.pin.triangle >= 0) {
                    if (a.scalp.is_explicit) {
                        world = explicit_scalp_world_pin_position(a.scalp, c.pin);
                    } else {
                        auto t = scalp.triangles[c.pin.triangle];
                        auto w = c.pin.barycentric;
                        world = get(sc.positions_xyz, t[0]) * w.x + get(sc.positions_xyz, t[1]) * w.y +
                                get(sc.positions_xyz, t[2]) * w.z;
                    }
                }
                put(pt.positions_xyz, k, world);
                pt.radius[k] = std::min(p.radius, ceiling) * scale;
                if (!std::isfinite(world.x) || !std::isfinite(world.y) || !std::isfinite(world.z) ||
                    !(pt.radius[k] > 0.f) || !std::isfinite(pt.radius[k]))
                    invalid("Output lengths exceed float32 world representation");
                if (j) {
                    auto previous = get(pt.positions_xyz, k - 1);
                    if (world.x == previous.x && world.y == previous.y && world.z == previous.z)
                        invalid("World offset collapses adjacent controls in float32");
                }
                for (int ch = 0; ch < 3; ++ch)
                    pt.source_color_rgba[4 * k + ch] = std::max(0.f, rgb[ch]);
                pt.source_color_rgba[4 * k + 3] = 1;
                pt.ombre_factor[k] = std::clamp(u, 0.f, 1.f);
                pt.parent_point_u[k] = no_parent_u;
                pt.xpbd_bind_u[k] = p.stream_u;
                if (!drivers.empty() && (!std::isfinite(p.stream_u) ||
                    (j ? p.stream_u <= pt.xpbd_bind_u[k - 1] : p.stream_u != 0.f) ||
                    (j + 1 == path.size() && p.stream_u != 1.f)))
                    throw SolveError(MTG_INTERNAL_ERROR, "Head groom has invalid motion stations");
                pt.volume_depth[k] = p.volume_depth;
                depth_sum += p.volume_depth;
                // Finish reconstructs its lateral axis from this normal and
                // the curve tangent. Raw nearest-face normals alternate sides
                // on ribbons and would twist children across their parents.
                const auto finish_normal = plume ? unit(cross(ribbon_axes[j], tangent)) : normals[j];
                put(pt.surf_normal_xyz, k, a.frame.world_direction(finish_normal));
                auto [rear, oblique] = cavity_masks(a, x, normal, c.kind == CurveKind::posterior_undercoat);
                pt.cav_eligible[k] = rear;
                pt.cav_3q[k] = oblique;
                pt.inner_ao[k] = std::clamp(.70f + .30f * p.volume_depth - .14f * rear, 0.f, 1.f);
                const bool aperture = aperture_zone(a, x);
                const float margin = undercoat ? .18f : (structured || c.kind == CurveKind::crown_bridge ? .50f : 1.f);
                const float exit = ramp((cumulative - gather_distance) / (8.f * mm));
                const float scalp_fan = .52f * ramp(cumulative / (8.f * mm)) *
                    ramp((x.z - a.cranial.head_center.z) / (.60f * a.cranial.skull_radius));
                const float launch = std::lerp(structured ? 0.f : scalp_fan, 1.f, exit);
                const float tip_fade = ramp((1.f - u) / .085f);
                const float exposure = canopy && exit > 0.f && !aperture && rear < .05f && oblique < .05f ?
                    canopy_exposure(a, c, p, finish_normal, hit, plume, mm) : 0.f;
                const float tip_floor = free_curl ? std::lerp(.32f, .53f, c.flyaway_key) :
                    exposure * (wisp ? .48f : .22f);
                const float tip_room = std::lerp(tip_floor, 1.f, tip_fade);
                const float release = a.scalp.is_explicit || c.authored_shell_entry ? exit :
                    plume ? ramp(cumulative / (6.f * mm)) : launch;
                const float fade = release * tip_room * margin;
                float spread_finish = 0.f, normal_finish = 0.f;
                // A lateral finish offset has no opacity witness beyond the painted lane.
                if (!cutout && j && fade > 0.f && c.kind != CurveKind::macro_guide) {
                    const float width = plume ? std::lerp(.28f, 1.08f, exposure) :
                        c.kind == CurveKind::lateral_fill ? 1.55f : std::lerp(1.28f, 1.58f, exposure);
                    const float scatter = width * mm * (aperture ? .35f : 1.f) * fade;
                    const float lift = wisp ? (2.4f + 1.2f * c.flyaway_key) * mm * exposure * exit * fade : 0.f;
                    const float limit = plume ? std::min(scatter + lift, plume_room[j]) : scatter + lift;
                    const float room = available_solid_room(a, x, finish_padding + p.radius, limit);
                    spread_finish = std::min(scatter, room);
                    normal_finish = std::min(lift, room - spread_finish);
                }
                // Test world-space offset reach only at a genuinely open rim.
                // Small triangles and internal flow cuts do not bound a fiber.
                if (!plume && spread_finish > 0.f && hit && p.sample.support.face >= 0) {
                    const auto face = hit->ref.face;
                    bool open = false;
                    for (int edge = 0; edge < 3; ++edge)
                        open |= a.topology.twin[3 * std::size_t(face) + edge] < 0;
                    if (open || aperture) {
                        const auto side = unit(cross(finish_normal, tangent));
                        const SurfaceFilter filter{hit->normal, .28f, a.faces[face].component};
                        const float reach = std::max(1.45f * mm, hit->distance + .65f * mm);
                        for (float sign : {-1.f, 1.f}) {
                            const auto offset = x + side * (sign * spread_finish);
                            if (crosses_cavity(a, x, offset) ||
                                (hit->distance < 3.f * mm && !has_exterior_within(a, offset, reach, filter)))
                                spread_finish *= .45f;
                        }
                    }
                }
                if (on_part(a, x)) {
                    // Finish can move in any direction in the transported
                    // frame. Bound its whole disc by the parting, including
                    // the subsequent flyaway lift, before filtering reach.
                    const float transverse = std::abs(a.parting.distance(x));
                    const float bank_room = .64f * transverse;
                    spread_finish = std::min(spread_finish, bank_room);
                    normal_finish = std::min(normal_finish, bank_room - spread_finish);
                }
                spread[j] = spread_finish;
                relief[j] = normal_finish;
                pt.ribbon_finish[k] = fade;
                pt.flyaway_gain[k] =
                    (undercoat || c.kind == CurveKind::posterior_undercoat) ? 0.f : (.04f + .10f * p.volume_depth) * fade;
            }
            if (c.kind != CurveKind::macro_guide)
                constrain_finish_spans(a, path, finish_padding, spread, relief);
            // A one-sided envelope filters local reach while staying below
            // every certified clearance. It is independent of tessellation.
            for (std::size_t j = 1; j < path.size(); ++j) {
                const float change = .16f * (stations[j] - stations[j - 1]);
                spread[j] = std::min(spread[j], spread[j - 1] + change);
                relief[j] = std::min(relief[j], relief[j - 1] + change);
            }
            for (std::size_t j = path.size() - 1; j-- > 0;) {
                const float change = .16f * (stations[j + 1] - stations[j]);
                spread[j] = std::min(spread[j], spread[j + 1] + change);
                relief[j] = std::min(relief[j], relief[j + 1] + change);
            }
            for (std::size_t j = 0; j < path.size(); ++j) {
                const auto k = c.points.first + j;
                const auto side = plume ? ribbon_axes[j] : unit(cross(normals[j], tangent_at(j)));
                const auto world_side = a.frame.world_direction(side) * (spread[j] * scale);
                const float release = ramp((stations[j] - gather_distance) / (8.f * mm));
                Vec3f clump{};
                if (!guide.empty() && release > 0.f && spread[j] > 0.f) {
                    // Match the binding station, not the control index or lock
                    // ID. GN adds this displacement; positive Clump attracts.
                    const auto x = path[j].sample.position;
                    const auto target = precision_detail::at_stream(guide, path[j].stream_u).sample.position;
                    const auto delta = target - x;
                    const auto tangent = tangent_at(j);
                    const auto normal = plume ? unit(cross(side, tangent)) : normals[j];
                    const auto across = delta - tangent * dot(delta, tangent);
                    const auto pull = across - normal * (.65f * dot(across, normal));
                    const float cap = (wisp ? .23f : .46f) * spread[j] * release;
                    if (!crosses_part(a, x, target) && !crosses_cavity(a, x, target))
                        clump = pull * std::min(.32f, cap / std::max(length(pull), 1e-20f));
                }
                put(pt.clump_offset_xyz, k, a.frame.world_direction(clump) * scale);
                put(pt.ribbon_spread_xyz, k, world_side);
                // Keep the legacy signed ribbon vector independent of the
                // sparse positive-only allowance consumed by current Finish.
                const float legacy_loft = !undercoat && !plume && hits[j] && !aperture_zone(a, path[j].sample.position)
                    ? std::min(spread[j], .80f * mm * release * pt.ribbon_finish[k]) : 0.f;
                put(pt.ribbon_normal_xyz, k, a.frame.world_direction(normals[j]) * (-.55f * legacy_loft * scale));
                pt.finish_allowance[k] = spread[j] * scale;
                pt.outward_allowance[k] = relief[j] * scale;
            }
            cv.volume_depth[i] = depth_sum / float(path.size());
        }
    });
    support_mm.erase(std::remove(support_mm.begin(), support_mm.end(), -1.f), support_mm.end());
    stats.surface_support_p50_mm = stats.surface_support_p90_mm = -1.;
    if (!support_mm.empty()) {
        const double last = double(support_mm.size() - 1);
        const auto p50 = support_mm.begin() + std::size_t(.5 * last);
        const auto p90 = support_mm.begin() + std::size_t(.9 * last);
        std::nth_element(support_mm.begin(), p50, support_mm.end());
        if (p90 != p50)
            std::nth_element(p50 + 1, p90, support_mm.end());
        stats.surface_support_p50_mm = *p50;
        stats.surface_support_p90_mm = *p90;
    }
    stats.macro_lock_count = 1 + *std::max_element(cv.lock_id.begin(), cv.lock_id.end());
    stats.guide_curve_count = d.guide_curve_count;
    stats.render_curve_count = std::uint32_t(n) - d.guide_curve_count;
    stats.attached_curve_count = stats.posterior_undercoat_curve_count = stats.crown_bridge_curve_count = 0;
    for (const auto &c : d.curves) {
        stats.posterior_undercoat_curve_count += c.kind == CurveKind::posterior_undercoat;
        stats.crown_bridge_curve_count += c.kind == CurveKind::crown_bridge;
    }
    return g;
}
} // namespace

GroomStorage bake_and_pack(const MeshView &mesh, const SourceAnalysis &a, const FlowAndFeatures &f,
                           const SolveOptions &o, const GroomDraft &d, MtgSolveStats &stats) {
    return pack_groom(mesh, a, f, o, d, stats, {});
}

namespace {
using Clock = std::chrono::steady_clock;
double elapsed(Clock::time_point start) {
    return std::chrono::duration<double, std::milli>(Clock::now() - start).count();
}

MtgOutputGroom views(GroomStorage &owner, const CanonicalFrame &frame, const MtgSolveStats &stats) {
    auto &c = owner.curves;
    auto &p = owner.points;
    auto &s = owner.scalp;
    MtgOutputGroom result{};
    result.struct_size = sizeof(result);
    result.abi_version = MTG_ABI_VERSION;
    result.owner = &owner;
    result.curve_count = std::uint32_t(c.lock_id.size());
    result.point_count = std::uint32_t(p.radius.size());
    result.curves = {c.offsets.data(),           c.root_uv.data(),
                     c.root_triangle.data(),     c.root_barycentric.data(),
                     c.groom_guide.data(),       c.lock_id.data(),
                     c.parent_lock_id.data(),    c.parent_u.data(),
                     c.guide_curve_index.data(), c.volume_layer.data(),
                     c.volume_depth.data(),      c.feather_tip.data(),
                     c.density_key.data(),       c.flyaway_key.data(),
                     c.source_component.data(),  c.attachment_component.data(),
                     c.foreground_tier.data(),   c.updo_region.data(),
                     c.braid_bundle.data(),      c.scalp_gather_end.data()};
    result.points = {p.positions_xyz.data(),     p.radius.data(),
                     p.source_color_rgba.data(), p.clump_offset_xyz.data(),
                     p.finish_allowance.data(),  p.ombre_factor.data(),
                     p.ribbon_spread_xyz.data(), p.ribbon_finish.data(),
                     p.ribbon_normal_xyz.data(), p.outward_allowance.data(),
                     p.flyaway_gain.data(),      p.volume_depth.data(),
                     p.inner_ao.data(),          p.surf_normal_xyz.data(),
                     p.cav_eligible.data(),      p.cav_3q.data(),
                     p.parent_point_u.data(),   p.xpbd_bind_u.data()};
    result.scalp = {std::uint32_t(s.vertex_uv.size() / 2), std::uint32_t(s.triangle_indices.size() / 3),
                    s.positions_xyz.data(), s.triangle_indices.data(), s.vertex_uv.data()};
    result.frame = {{frame.origin_world.x, frame.origin_world.y, frame.origin_world.z},
                    frame.world_units_per_canonical_unit,
                    frame.front_axis,
                    frame.front_confidence};
    result.stats = stats;
    result.stats_json = owner.stats_json.c_str();
    result.stats_json_byte_count = std::uint32_t(owner.stats_json.size());
    return result;
}
struct FeatureCounts {
    std::size_t wisp_regions{}, emitted_wisp_regions{};
};

} // namespace

void append_head_stats(std::ostream &, const SourceAnalysis &);
void append_root_stats(std::ostream &, const SourceAnalysis &);
void append_refinement_stats(std::ostream &, const SourceAnalysis &);

namespace {
std::string make_stats_json(const MtgSolveStats &s, const GroomDraft &draft, const FeatureCounts &features,
                            const FlowAndFeatures &flow, double dijkstra_ms,
                            double tracing_ms, double crown_flow_ms, const SourceAnalysis &a, std::size_t paths,
                            std::uint32_t refill, bool neural_active, const motion_detail::MacroReduction &reduction,
                            std::span<const motion_detail::DriverMatch> drivers) {
    std::ostringstream json;
    json.imbue(std::locale::classic());
    json.precision(14);
    json << "{\"abi_version\":" << MTG_ABI_VERSION;
#define MTG_STAT(field) json << ",\"" #field "\":" << s.field
    MTG_STAT(input_vertex_count);
    MTG_STAT(input_triangle_count);
    MTG_STAT(active_triangle_count);
    MTG_STAT(degenerate_triangle_count);
    MTG_STAT(cavity_triangle_count);
    MTG_STAT(mannequin_triangle_count);
    MTG_STAT(neck_plug_triangle_count);
    MTG_STAT(accessory_triangle_count);
    MTG_STAT(feature_count);
    MTG_STAT(macro_lock_count);
    MTG_STAT(guide_curve_count);
    MTG_STAT(render_curve_count);
    MTG_STAT(attached_curve_count);
    MTG_STAT(posterior_undercoat_curve_count);
    MTG_STAT(opened_ahoge_count);
    MTG_STAT(crown_bridge_curve_count);
    MTG_STAT(elapsed_ms);
    MTG_STAT(analysis_ms);
    MTG_STAT(flow_ms);
    MTG_STAT(trace_emit_ms);
    MTG_STAT(postpass_ms);
    MTG_STAT(bake_pack_ms);
    MTG_STAT(surface_support_p50_mm);
    MTG_STAT(surface_support_p90_mm);
#undef MTG_STAT
    json << ",\"dijkstra_ms\":" << dijkstra_ms << ",\"tracing_ms\":" << tracing_ms
         << ",\"crown_flow_ms\":" << crown_flow_ms
         << ",\"ahoge_ms\":" << draft.postpass.ahoge_ms
         << ",\"bang_rim_ms\":" << draft.postpass.bang_rim_ms
         << ",\"crown_bridge_ms\":" << draft.postpass.crown_bridge_ms
         << ",\"root_groom_ms\":" << draft.postpass.root_groom_ms
         << ",\"rooted_refinement_ms\":" << draft.postpass.rooted_refinement_ms
         << ",\"postpass_cleanup_ms\":" << draft.postpass.cleanup_ms
         << ",\"candidates_synthesized\":" << draft.postpass.candidates_synthesized
         << ",\"candidates_surviving_rooting\":" << draft.postpass.candidates_surviving_rooting
         << ",\"classified_wisp_regions\":" << features.wisp_regions
         << ",\"emitted_wisp_regions\":" << features.emitted_wisp_regions
         << ",\"surface_trace_count\":" << paths << ",\"coverage_refill_count\":" << refill
         << ",\"skull_radius_world\":" << a.frame.world_length(a.cranial.skull_radius)
         << ",\"groom_mm_world\":" << a.frame.world_length(a.frame.canonical_mm(1))
         << ",\"rejected_candidate_curves\":" << draft.rejected_candidate_curves
         << ",\"footprint_rejected_candidates\":" << draft.footprint_rejections
         << ",\"footprint_rejections\":" << draft.footprint_rejections
         << ",\"conformal_undercoat_curves\":" << draft.undercoat_curves
         << ",\"thin_shell_undercoat_curves\":" << draft.thin_shell_curves
         << ",\"unresolved_sampling_curves\":" << draft.unresolved_sampling_curves
         << ",\"cranial_center_world\":[" << a.frame.world_position(a.cranial.head_center).x
         << ',' << a.frame.world_position(a.cranial.head_center).y
         << ',' << a.frame.world_position(a.cranial.head_center).z << ']'
         << ",\"fringe_depth_world\":" << a.frame.world_length(a.cavity.aperture_x);
    if (a.strips.empty()) {
        json << ",\"head_invariants_valid\":true"
             << ",\"macro_reduction\":{\"status\":\"" << reduction.status << "\",\"reason\":\"" << reduction.reason
             << "\",\"guides_before\":" << reduction.before << ",\"guides_after\":" << reduction.after << '}'
             << ",\"motion_only_component_fallbacks\":"
             << std::ranges::count(drivers, motion_detail::DriverMatch::component_fallback)
             << ",\"inherited_domain_mismatches\":" << std::ranges::count(drivers, motion_detail::DriverMatch::incompatible)
             << ",\"macro_guides_ms\":" << draft.postpass.macro_guides_ms
             << ",\"macro_throats\":" << draft.postpass.macro_throats
             << ",\"forward_gathers\":" << draft.postpass.forward_gathers
             << ",\"tail_ties\":" << flow.tail_ties.size();
    }
    if (!flow.tail_ties.empty()) {
        json << ",\"tail_collars_world\":[";
        bool first = true;
        for (const auto &tie : flow.tail_ties) {
            const auto c = a.frame.world_position(a.cranial.head_center + tie.center);
            const auto v = a.frame.world_direction(tie.axis);
            json << (first ? "[" : ",[") << c.x << ',' << c.y << ',' << c.z << ','
                 << v.x << ',' << v.y << ',' << v.z << ',' << a.frame.world_length(tie.radius) << ']';
            first = false;
        }
        json << ']';
    }
    append_head_stats(json, a);
    json << ",\"head_barrier_mode\":\"" << (!a.explicit_head ? "none" :
        (a.explicit_head->closed_oriented ? "closed" : "open_surface")) << '"';
    const auto &scalp = a.scalp;
    json << ",\"scalp_mode\":\"" << (!scalp.is_explicit ? "auto" :
        (scalp.is_subset ? "explicit_subset" : "explicit_object")) << '"'
        << ",\"explicit_scalp_triangles\":" << scalp.face_binding.size()
        << ",\"explicit_scalp_islands\":" << scalp.island_count
        << ",\"explicit_scalp_flipped\":" << (scalp.flipped_faces ? "true" : "false")
        << ",\"explicit_scalp_flipped_faces\":" << scalp.flipped_faces
        << ",\"explicit_scalp_flip_requested\":" << (scalp.flip_requested ? "true" : "false");
    if (scalp.is_explicit) {
        json << ",\"explicit_scalp_face_map\":[";
        bool comma = false;
        for (const auto &face : scalp.face_binding) {
            if (comma)
                json << ',';
            comma = true;
            const auto c = face.original_corners;
            json << '[' << face.original_triangle << ',' << unsigned(c[0]) << ',' << unsigned(c[1]) << ',' << unsigned(c[2]) << ']';
        }
        json << ']';
    }
    append_root_stats(json, a);
    append_refinement_stats(json, a);
    if (a.parting.split()) {
        json << ",\"crown_parting_world\":[";
        bool comma = false;
        for (const auto &knot : a.parting.knots) {
            const auto p = a.frame.world_position({knot.x, knot.y, knot.z});
            json << (comma ? ",[" : "[") << p.x << ',' << p.y << ',' << p.z << ']';
            comma = true;
        }
        json << ']';
    }
    if (flow.has_updo_bun) {
        const auto mount = a.frame.world_position(flow.updo_gather);
        json << ",\"updo_mount_world\":[" << mount.x << ',' << mount.y << ',' << mount.z << ']';
    }
    // Leave the legacy JSON schema untouched on null-prior calls.
    if (neural_active)
        json << ",\"neural_flow_active\":true"
             << ",\"neural_flow_faces_used\":" << flow.neural_usage.faces_used
             << ",\"neural_cut_edges_overridden\":" << flow.neural_usage.cut_edges_overridden;
    json << '}';
    return json.str();
}
struct StructuralSolve {
    StructuralAnalysis analysis;
    StructuralLockSet locks;
    MtgSolveStats stats{};
    double dijkstra_ms{}, tracing_ms{};
};

StructuralSolve analyze_structure(const MtgInputMesh &source, const MeshView &mesh,
                                  const MtgSolveConfig *config, const SolveOptions &o,
                                  const ExplicitScalpInput *scalp) {
    std::optional<MeshView> head;
    if (config && config->head_mesh)
        head = validate_mesh(config->head_mesh);
    StructuralSolve result;
    auto &stats = result.stats;
    auto &a = result.analysis.source;
    const auto stage = Clock::now();
    a = analyze_source(mesh, head ? &*head : nullptr, o, stats, scalp);
    if (!(a.frame.canonical_mm(1) > 0) || !std::isfinite(a.frame.canonical_mm(1000)) ||
        !(a.frame.world_length(1) > 0) || !std::isfinite(a.frame.world_length(1)) ||
        !(a.frame.canonical_mm(o.tip_radius_mm) > 0) || !std::isfinite(a.frame.canonical_mm(o.root_radius_mm)))
        invalid("Scene scale or radius exceeds representable solve units");
    // Derive exclusive counts from the final face classifications on the raw input.
    auto &s = stats;
    std::array<std::uint32_t, 6> classes{};
    for (auto &info : a.faces)
        ++classes.at(std::size_t(info.classification));
    s.input_triangle_count = source.triangle_count;
    s.input_vertex_count = source.vertex_count;
    s.active_triangle_count = classes[0];
    s.degenerate_triangle_count = classes[1];
    s.cavity_triangle_count = classes[2];
    s.mannequin_triangle_count = classes[3];
    s.neck_plug_triangle_count = classes[4];
    s.accessory_triangle_count = classes[5];
    if (!s.active_triangle_count)
        throw SolveError(MTG_NO_GROOM, "No exterior source triangles");
    stats.analysis_ms = elapsed(stage);
    return result;
}

Clock::time_point prepare_structure_field(StructuralSolve &result, const MeshView &mesh, const SolveOptions &o,
                                          bool retain_braid_graph, const MtgNeuralFlowPriorV1 *prior) {
    auto &stats = result.stats;
    auto &[a, f, field, traces] = result.analysis;
    auto stage = Clock::now();
    f = build_flow_and_features(mesh, a, o, stats, retain_braid_graph, prior);
    stats.feature_count = std::uint32_t(f.features.size());
    stats.flow_ms = elapsed(stage);
    stage = Clock::now();
    field = solve_geodesic(a, f, o);
    result.dijkstra_ms = elapsed(stage);
    rectify_directed_flow(a, f, field, o, prior);
    return stage;
}

void prepare_groom(StructuralSolve &result, const MeshView &mesh, const SolveOptions &o,
                   bool retain_braid_graph, const MtgNeuralFlowPriorV1 *prior = nullptr, bool head_hair = false) {
    const auto stage = prepare_structure_field(result, mesh, o, retain_braid_graph, prior);
    auto &[a, f, field, traces] = result.analysis;
    if (head_hair && !f.tail_ties.empty())
        fit_tail_scalp(a, o);
    const auto trace_start = Clock::now();
    traces = trace_geodesic_paths(a, f, field, o, o.render_budget());
    result.tracing_ms = elapsed(trace_start);
    // Motion proxies are budgeted after rooting. A small proxy budget must
    // not discard structural lanes needed to cover the source.
    const auto structural_limit = head_hair ? MTG_MAX_MACRO_LOCKS : o.max_macro_locks;
    result.locks = build_structural_locks(result.analysis, o, std::min(o.render_budget(), structural_limit), false);
    result.stats.trace_emit_ms = elapsed(stage);
}

// Cards v1 also requests measured sections. Recording them must not change
// the rooted population that determines ABI 101 guide IDs.
GroomDraft refine_draft(StructuralSolve &structure, const SolveOptions &o, CardWitnesses *witnesses,
                        double &crown_flow_ms, bool keep_field = false, bool head_groom = false) {
    auto &[a, f, field, traces] = structure.analysis;
    traces = {};
    auto &stats = structure.stats;
    auto stage = Clock::now();
    auto draft = synthesize_clumps(structure.analysis, o, structure.locks, stats, witnesses);
    structure.locks = {};
    stats.trace_emit_ms += elapsed(stage);
    auto &profile = draft.postpass;
    const auto postpass_start = Clock::now();
    stage = postpass_start;
    const auto lap = [&] {
        const auto previous = stage;
        stage = Clock::now();
        return std::chrono::duration<double, std::milli>(stage - previous).count();
    };
    open_ahoge_tips(a, f, o, draft, stats);
    profile.ahoge_ms = lap();
    snap_bang_rim(a, f, o, draft);
    profile.bang_rim_ms = lap();
    bridge_crown_gaps(a, f, o, draft, stats);
    profile.crown_bridge_ms = lap();
    root_groom(a, f, field, o, draft);
    // Bound every rooted fallback before refinement and its spline tube
    // certification, not just the final world-space display buffers.
    for (const auto &curve : draft.curves) {
        const float ceiling = shaft_ceiling(a, o, curve);
        for (auto &point : std::span(draft.points).subspan(curve.points.first, curve.points.count))
            point.radius = std::min(point.radius, ceiling);
    }
    profile.root_groom_ms = lap();
    crown_flow_ms = refine_rooted_curves(a, f, field, o, draft, head_groom);
    profile.rooted_refinement_ms = lap();
    if (!keep_field)
        field = {};
    profile.cleanup_ms = lap();
    stats.postpass_ms = std::chrono::duration<double, std::milli>(stage - postpass_start).count();
    return draft;
}

struct HeadBinding {
    motion_detail::MacroReduction reduction{};
    std::vector<motion_detail::DriverMatch> drivers;
};

// Cards v1 stores indices into the public ABI 101 guide prefix. Bind after
// rooting, with the same basin labels, reduction and fallback as the groom.
HeadBinding bind_head_guides(const SourceAnalysis &a, const FlowAndFeatures &f, const SolveOptions &o,
                             GroomDraft &draft, MtgSolveStats &stats) {
    HeadBinding binding;
    if (a.strips.empty()) {
        const auto macro_start = Clock::now();
        validate_head_layout(a, draft);
        // Solve-local labels follow the guide compaction. They never enter the ABI.
        std::vector<int> basins(draft.curves.size(), -1);
        if (!f.tail_ties.empty())
            tail_detail::trace_tail_basins(a, f, o, draft, basins);
        binding.reduction = motion_detail::reduce_macro_guides(a, f, o, draft, &basins);
        validate_head_layout(a, draft);
        binding.drivers = motion_detail::classify_drivers(a, draft, basins);
        for (std::size_t i = 0; i < draft.curves.size(); ++i) {
            const auto &c = draft.curves[i];
            if (unsigned(c.lock_id) >= o.max_macro_locks || c.lock_id != draft.curves[c.guide_curve_index].lock_id)
                throw SolveError(MTG_INTERNAL_ERROR, "Head groom has an invalid motion lock");
            if (binding.reduction.after < binding.reduction.before &&
                binding.drivers[i] == motion_detail::DriverMatch::incompatible)
                throw SolveError(MTG_INTERNAL_ERROR, "Macro binding crossed a driver domain");
        }
        draft.postpass.macro_guides_ms = elapsed(macro_start);
        stats.postpass_ms += draft.postpass.macro_guides_ms;
    }
    return binding;
}

template <bool Cards, class Finish>
void solve_draft(const MtgInputMesh *source, const MtgSolveConfig *config, Finish finish,
                  const ExplicitScalpInput *scalp = nullptr, const MtgNeuralFlowPriorV1 *prior = nullptr) {
    auto o = validate_options(config);
    o.allow_strips = !scalp && !prior;
    const auto mesh = validate_mesh(source);
    const auto validated_prior = validate_flow_prior(prior, source->triangle_count);
    const std::uint64_t renders = o.render_budget();
    if ((renders + 1) * o.points_per_curve > INT32_MAX)
        limit("Effective render budget exceeds signed point domain");
#if defined(__EMSCRIPTEN__) && defined(__EMSCRIPTEN_PTHREADS__)
    // Lazily start the range team after spatial/flow analysis has used its
    // own pthreads. Return them to the browser pool before the next solve.
    SolveRangePool range_pool;
#endif
    auto structure = analyze_structure(*source, mesh, config, o, scalp);
    if (!structure.analysis.source.strips.empty()) {
        auto &[a, f, field, traces] = structure.analysis;
        const auto start = Clock::now();
        auto draft = root_hair_strips(mesh, a, f, o);
        structure.stats.feature_count = std::uint32_t(f.features.size());
        const auto clearance = Clock::now();
        const auto comb_ms = refine_rooted_curves(a, f, field, o, draft);
        draft.postpass.rooted_refinement_ms = elapsed(clearance);
        structure.stats.postpass_ms = elapsed(start);
        finish(mesh, a, f, o, draft, CardWitnesses{}, HeadBinding{}, structure.stats, 0., 0., comb_ms, a.strips.size(), 0);
        return;
    }
    prepare_groom(structure, mesh, o, false, validated_prior ? &*validated_prior : nullptr, true);
    const auto &traces = structure.analysis.traces;
    const auto path_count = traces.paths.size();
    const auto refill_count = traces.refill_paths;
    double crown_flow_ms{};
    CardWitnesses card_witnesses;
    auto draft = refine_draft(structure, o, Cards ? &card_witnesses : nullptr, crown_flow_ms, false, true);
    const auto binding = bind_head_guides(structure.analysis.source, structure.analysis.flow, o, draft, structure.stats);
    finish(mesh, structure.analysis.source, structure.analysis.flow, o, draft, card_witnesses, binding,
           structure.stats, structure.dijkstra_ms, structure.tracing_ms, crown_flow_ms, path_count, refill_count);
}

MtgFacialGroomConfig facial_options(const MtgFacialGroomConfig *config) {
    MtgFacialGroomConfig result{};
    if (!config) {
        result.struct_size = sizeof(result);
        result.version = MTG_FACIAL_GROOM_V1_VERSION;
        result.auto_scale_normalize = 1;
        result.clump_strength = .52f;
        result.frizz_strength = .28f;
        result.curl_strength = .32f;
        result.edge_feather = .8f;
        return result;
    }
    if (!aligned(config))
        invalid("Misaligned facial groom config");
    if (config->struct_size != sizeof(*config) || config->version != MTG_FACIAL_GROOM_V1_VERSION)
        throw SolveError(MTG_ABI_MISMATCH, "Facial groom config size or version mismatch");
    result = *config;
    constexpr auto topology_flags = MTG_FACIAL_FLAG_FORCE_OPEN_SHELL | MTG_FACIAL_FLAG_FORCE_CLOSED_VOLUME;
    if ((result.flags & ~(topology_flags | MTG_FACIAL_FLAG_REQUIRE_EXPLICIT_FRONT)) ||
        (result.flags & topology_flags) == topology_flags || result.reserved[0] || result.reserved[1] ||
        result.preset > MTG_FACIAL_PRESET_LONG_BEARD || result.auto_scale_normalize > 1 ||
        result.forward_axis > MTG_FACIAL_AXIS_NEG_Z || result.up_axis > MTG_FACIAL_AXIS_NEG_Z ||
        (!result.forward_axis && (result.flags & MTG_FACIAL_FLAG_REQUIRE_EXPLICIT_FRONT)))
        invalid("Invalid facial preset, axes, scale toggle, flags or reserved fields");
    if (result.points_per_curve && (result.points_per_curve < 4 || result.points_per_curve > 64))
        invalid("Facial points_per_curve must be zero or in [4, 64]");
    if (result.guide_count > MTG_MAX_MACRO_LOCKS || result.render_count > 500000 || result.thread_count > 256)
        limit("Facial curve or thread budget exceeds solver limits");
    const auto within = [](float value, float maximum) { return value >= 0.f && value <= maximum; };
    if (!within(result.length_scale, 16.f) || !within(result.density_scale, 16.f) ||
        !within(result.width_scale, 16.f) || !within(result.launch_angle_deg, 85.f) ||
        !within(result.clump_strength, 1.f) || !within(result.frizz_strength, 1.f) ||
        !within(result.curl_strength, 1.f) || !within(result.edge_feather, 1.f) ||
        !within(result.mouth_setback, 25.f) || !within(result.manual_scale_mult, 1000.f))
        invalid("Facial scalar is nonfinite or out of range");
    return result;
}

void solve_facial(const MtgInputMesh *source, const MtgFacialGroomConfig *config, MtgOutputGroom *out) {
    header(out);
    const auto payload = std::as_bytes(std::span(out, 1)).subspan(offsetof(MtgOutputGroom, curve_count));
    if (std::any_of(payload.begin(), payload.end(), [](std::byte x) { return x != std::byte{}; }))
        invalid("Destination must be an empty native result");
    const auto options = facial_options(config);
    const auto check_facial_mesh = [](const MtgInputMesh* input) {
        header(input);
        if (input->vertex_count > 5000000 || input->triangle_count > 10000000)
            limit("Facial source or collider exceeds the mesh budget");
    };
    check_facial_mesh(source);
    if (options.collider_mesh) check_facial_mesh(options.collider_mesh);
    const auto mesh = validate_mesh(source);
    const auto base = validate_scalp_input(options.base_mesh, false);
    const auto collider = options.collider_mesh ? std::optional{validate_mesh(options.collider_mesh)} : std::nullopt;
    CanonicalFrame frame;
    MtgSolveStats stats{};
#if defined(__EMSCRIPTEN__) && defined(__EMSCRIPTEN_PTHREADS__)
    SolveRangePool range_pool;
#endif
    auto storage = std::make_unique<GroomStorage>(solve_facial_hair(mesh, options,
        base ? &*base : nullptr, collider ? &*collider : nullptr, frame, stats));
    if (storage->stats_json.size() > UINT32_MAX)
        limit("Facial diagnostics exceed ABI byte count");
    *out = views(*storage, frame, stats);
    storage.release();
}

void solve(const MtgInputMesh *source, const MtgSolveConfig *config, const MtgScalpInputV1 *scalp,
           MtgOutputGroom *out, const MtgNeuralFlowPriorV1 *prior = nullptr) {
    const auto start = Clock::now();
    header(out);
    const auto payload = std::as_bytes(std::span(out, 1)).subspan(offsetof(MtgOutputGroom, curve_count));
    if (std::any_of(payload.begin(), payload.end(), [](std::byte x) { return x != std::byte{}; }))
        invalid("Destination must be an empty native result");
    const auto explicit_scalp = validate_scalp_input(scalp);
    solve_draft<false>(source, config, [&](const MeshView &mesh, const SourceAnalysis &a,
        const FlowAndFeatures &f, const SolveOptions &o, const GroomDraft &draft, const CardWitnesses &,
        const HeadBinding &binding, MtgSolveStats &stats, double dijkstra_ms, double tracing_ms, double crown_flow_ms,
        std::size_t path_count, std::uint32_t refill_count) {
        const auto &[reduction, drivers] = binding;
        const auto stage = Clock::now();
        auto storage = std::make_unique<GroomStorage>(pack_groom(mesh, a, f, o, draft, stats, drivers));
        FeatureCounts features;
        std::vector<std::uint8_t> emitted(f.features.size());
        for (const auto &curve : draft.curves)
            if (curve.kind != CurveKind::macro_guide)
                emitted[curve.feature] = 1;
        for (std::size_t i = 0; i < f.features.size(); ++i)
            if (f.features[i].kind == FeatureKind::thin_wisp) {
                ++features.wisp_regions;
                features.emitted_wisp_regions += emitted[i];
            }
        stats.bake_pack_ms = elapsed(stage);
        stats.elapsed_ms = elapsed(start);
        storage->stats_json = make_stats_json(stats, draft, features, f, dijkstra_ms, tracing_ms,
                                             crown_flow_ms, a, path_count, refill_count, prior != nullptr, reduction, drivers);
        if (storage->stats_json.size() > UINT32_MAX)
            limit("Groom diagnostics exceed the ABI byte count");
        *out = views(*storage, a.frame, stats);
        storage.release();
    }, explicit_scalp ? &*explicit_scalp : nullptr, prior);
}

#ifndef __EMSCRIPTEN__
constexpr auto card_profiles = AH_CARD_ARCH | AH_CARD_VFOLD | AH_CARD_FLAT;
constexpr auto known_card_flags = card_profiles | AH_CARD_SKIP_BUILTIN_ATLAS | AH_CARD_INCLUDE_UNDERCOAT_CAP;

CardSolveOptions validate_card_options(const AhCardConfigV1 *config) {
    CardSolveOptions result{519201, AH_CARD_DEFAULT_TRIANGLE_BUDGET, AH_CARD_DEFAULT_ATLAS_SIZE,
                            AH_CARD_DEFAULT_ATLAS_SIZE, AH_CARD_ARCH};
    if (!config)
        return result;
    if (!aligned(config))
        invalid("Unaligned cards config");
    if (config->struct_size != sizeof(*config) || config->abi_version != AH_CARDS_ABI_VERSION)
        throw SolveError(MTG_ABI_MISMATCH, "Cards config size/version mismatch");
    if (config->reserved || (config->flags & ~known_card_flags) ||
        std::popcount(config->flags & card_profiles) > 1)
        invalid("Invalid cards flags or reserved field");
    result.seed = config->seed;
    result.flags = config->flags | ((config->flags & card_profiles) ? 0u : std::uint32_t(AH_CARD_ARCH));
    if (config->triangle_budget)
        result.triangle_budget = config->triangle_budget;
    if (result.triangle_budget < 5000 || result.triangle_budget > 35000)
        invalid("Cards triangle budget must be in [5000, 35000]");
    if (config->atlas_width)
        result.atlas_width = config->atlas_width;
    if (config->atlas_height)
        result.atlas_height = config->atlas_height;
    for (auto extent : {result.atlas_width, result.atlas_height})
        if (extent < 256 || extent > 4096 || !std::has_single_bit(extent))
            invalid("Each cards atlas dimension must be a power of two in [256, 4096]");
    return result;
}

void solve_cards(const MtgInputMesh *source, const MtgSolveConfig *config,
                 const AhCardConfigV1 *card_config, AhOutputCardsV1 *out) {
    if (!out || !aligned(out))
        invalid("Missing or unaligned cards output");
    if (out->struct_size != sizeof(*out) || out->abi_version != AH_CARDS_ABI_VERSION)
        throw SolveError(MTG_ABI_MISMATCH, "Cards output size/version mismatch");
    const auto payload = std::as_bytes(std::span(out, 1)).subspan(offsetof(AhOutputCardsV1, vertex_count));
    if (std::any_of(payload.begin(), payload.end(), [](std::byte x) { return x != std::byte{}; }))
        invalid("Destination must be an empty cards result");
    const auto cards = validate_card_options(card_config);
    solve_draft<true>(source, config, [&](const MeshView &mesh, const SourceAnalysis &a,
        const FlowAndFeatures &f, const SolveOptions &o, const GroomDraft &draft, const CardWitnesses &witnesses,
        const HeadBinding &, MtgSolveStats &, double, double, double, std::size_t, std::uint32_t) {
        auto storage = std::make_unique<CardStorage>();
        fit_cards(mesh, a, f, o, draft, witnesses, cards, *storage);
        const auto &frame = a.frame;
        const bool atlas = !(cards.flags & AH_CARD_SKIP_BUILTIN_ATLAS);
        *out = {sizeof(*out), AH_CARDS_ABI_VERSION, std::uint32_t(storage->vertices.size()),
                std::uint32_t(storage->indices.size()), std::uint32_t(storage->cards.size()), atlas ? 3u : 0u,
                AH_CARD_TILE_COUNT_V1, storage->flags, storage.get(), storage->vertices.data(),
                storage->indices.data(), storage->cards.data(), atlas ? storage->atlas_planes.data() : nullptr,
                {{frame.origin_world.x, frame.origin_world.y, frame.origin_world.z},
                 frame.world_units_per_canonical_unit, frame.front_axis, frame.front_confidence},
                frame.meters_per_world_unit, frame.world_length(frame.canonical_mm(1))};
        storage.release();
    });
}
#endif

#if defined(MTG_BUILD_CARDS_V2)
CardV2Options validate_card_v2_options(const AhCardsV2Config *config) {
    if (config) {
        if (!aligned(config))
            invalid("Unaligned Cards v2 config");
        if (config->struct_size != sizeof(*config) || config->abi_version != AH_CARDS_ABI_VERSION_2)
            throw SolveError(MTG_ABI_MISMATCH, "Cards v2 config size/version mismatch");
        if (config->reserved || (config->flags & ~AH_CARD_V2_SKIP_ATLAS) ||
            (config->atlas_plane_mask & ~AH_CARD_V2_BAKE_ALL))
            invalid("Unknown Cards v2 flags, plane mask or nonzero reserved field");
    }
    const auto defaults = AhCardsV2Config{};
    const auto &c = config ? *config : defaults;
    const auto style = c.style_mode ? c.style_mode : std::uint32_t(AH_CARD_STYLE_ANIME_VROID_TUBE);
    if (style != AH_CARD_STYLE_ANIME_VROID_TUBE && style != AH_CARD_STYLE_REALISTIC_MH_STRIP)
        invalid("Unknown Cards v2 style");
    const bool anime = style == AH_CARD_STYLE_ANIME_VROID_TUBE;
    const auto material = c.material_mode ? c.material_mode :
                          std::uint32_t(anime ? AH_CARD_MATERIAL_OPAQUE_GRADIENT : AH_CARD_MATERIAL_ALPHA_ATLAS);
    if (material != AH_CARD_MATERIAL_OPAQUE_GRADIENT && material != AH_CARD_MATERIAL_ALPHA_ATLAS)
        invalid("Unknown Cards v2 material");
    const auto triangles = c.triangle_budget ? c.triangle_budget :
                           anime ? AH_CARDS_V2_ANIME_TRIANGLES : AH_CARDS_V2_REALISTIC_TRIANGLES;
    if (triangles < AH_CARDS_V2_MIN_TRIANGLES || triangles > AH_CARDS_V2_MAX_TRIANGLES)
        invalid("Cards v2 triangle budget must be in [5000, 80000]");
    const auto width = c.atlas_width ? c.atlas_width :
                       (anime && material == AH_CARD_MATERIAL_OPAQUE_GRADIENT ? 512u : 2048u);
    const auto height = c.atlas_height ? c.atlas_height :
                        (anime && material == AH_CARD_MATERIAL_OPAQUE_GRADIENT ? 1024u : 2048u);
    for (auto extent : {width, height})
        if (extent < 256 || extent > 4096 || !std::has_single_bit(extent))
            invalid("Each Cards v2 atlas dimension must be a power of two in [256, 4096]");
    const auto tiles = c.tile_count ? c.tile_count : (anime ? 1u : 16u);
    if (tiles > AH_CARDS_V2_MAX_TILES)
        invalid("Cards v2 supports at most 32 tiles");
    const auto planes = (c.flags & AH_CARD_V2_SKIP_ATLAS) ? 0u :
                        c.atlas_plane_mask ? c.atlas_plane_mask : std::uint32_t(AH_CARD_V2_BAKE_ALL);
    return {style, material, config ? c.seed : 519201u, triangles, width, height, tiles, planes};
}

template<class T> const T *view_data(const std::vector<T> &values) noexcept {
    return values.empty() ? nullptr : values.data();
}

void solve_cards_v2(const MtgInputMesh *source, const MtgSolveConfig *config,
                    const AhCardsV2Config *card_config, AhCardsV2Output *out) {
    if (!out || !aligned(out))
        invalid("Missing or unaligned Cards v2 output");
    if (out->struct_size != sizeof(*out) || out->abi_version != AH_CARDS_ABI_VERSION_2)
        throw SolveError(MTG_ABI_MISMATCH, "Cards v2 output size/version mismatch");
    const auto payload = std::as_bytes(std::span(out, 1)).subspan(offsetof(AhCardsV2Output, vertex_count));
    if (std::ranges::any_of(payload, [](std::byte x) { return x != std::byte{}; }))
        invalid("Destination must be an empty Cards v2 result");
    const auto cards = validate_card_v2_options(card_config);
    const auto stage02_start = Clock::now();
    const auto scalp = validate_scalp_input(card_config ? card_config->scalp : nullptr);
    auto o = validate_options(config, false);
    const auto mesh = validate_mesh(source);
    const bool anime = cards.style == AH_CARD_STYLE_ANIME_VROID_TUBE;
    const bool blades = anime && cards.material == AH_CARD_MATERIAL_OPAQUE_GRADIENT;
    // V2 ignores the caller's strand/CV/lock limits. Keep the full guide
    // cap, all four volume layers and the regular Head Hair precision passes.
    if (!anime)
        o.strand_count = 20000;
#if defined(__EMSCRIPTEN__) && defined(__EMSCRIPTEN_PTHREADS__)
    SolveRangePool range_pool;
#endif
    auto structure = analyze_structure(*source, mesh, config, o, scalp ? &*scalp : nullptr);
    // The layered solver traces cheeks and outgoing plaits from rooted
    // structural lanes. It needs their attachment routes, not render fibers.
    if (!anime || blades)
        prepare_groom(structure, mesh, o, true);
    else
        prepare_structure_field(structure, mesh, o, true, nullptr);
    if (anime)
        extend_card_flow_potential(structure.analysis);
    const auto stage02_ms = elapsed(stage02_start);

    const auto backend_start = Clock::now();
    auto storage = std::make_unique<CardV2Storage>();
    storage->tiles = make_card_v2_tiles(cards);
    const CardV2Context ctx{mesh, structure.analysis, structure.locks, o, cards, storage->tiles};
    auto &geometry = storage->geometry;
    if (blades) {
        // Opaque VRoid layers use closed lofts and share their motion guides.
        build_anime_cards_v2(ctx, geometry);
        validate_card_v2_geometry(ctx, geometry);
    } else if (anime) {
        const auto graph = wlr::build_evidence(ctx.analysis, o);
        auto solution = wlr::fit_ribbons(ctx.analysis, graph);
        // Alpha-atlas locks retain their fitted ribbons and interior curtain.
        wlr::solve_coverage(ctx.analysis, graph, cards.triangle_budget, solution, /*opaque=*/false);
        emit_wlr_cards(ctx, solution, geometry);
        validate_card_v2_geometry(ctx, geometry);
        validate_wlr_geometry(ctx, geometry, solution);
#ifdef ANGELO_ANYHAIR_DEBUG_DUMPS
        try {
            if (const char *path = std::getenv("MTG_DUMP_WLR_SHADOW"); path && *path)
                wlr::dump_shadow(path, ctx.analysis.source, graph);
            if (const char *path = std::getenv("MTG_DUMP_WLR_B2"); path && *path)
                wlr::dump_solution(path, ctx.analysis.source, solution);
        } catch (const std::exception &e) {
            std::fprintf(stderr, "WLR diagnostics: %s\n", e.what());
        }
#endif
    } else {
        double crown_flow_ms{};
        auto draft = refine_draft(structure, o, nullptr, crown_flow_ms, true);
        synthesize_macro_guides(ctx.analysis.source, ctx.analysis.flow, o, draft);
        const auto points = bake_and_pack(mesh, ctx.analysis.source, ctx.analysis.flow, o, draft, structure.stats).points;
        build_realistic_cards_v2(ctx, draft, points, geometry);
        validate_card_v2_geometry(ctx, geometry);
    }
    const auto backend_ms = elapsed(backend_start);
    if ((geometry.indices.size() / 3) * 5 < std::size_t(cards.triangle_budget) * 4)
        geometry.flags |= AH_CARD_V2_OUTPUT_REDUCED_DENSITY;

    double atlas_ms{};
    if (cards.atlas_plane_mask) {
        const auto atlas_start = Clock::now();
        bake_card_v2_atlas(cards, *storage);
        atlas_ms = elapsed(atlas_start);
    }

    const auto &frame = structure.analysis.source.frame;
    AhCardsV2Output result{};
    result.struct_size = sizeof(result);
    result.abi_version = AH_CARDS_ABI_VERSION_2;
    result.vertex_count = std::uint32_t(geometry.vertices.size());
    result.index_count = std::uint32_t(geometry.indices.size());
    result.quad_index_count = std::uint32_t(geometry.quad_indices.size());
    result.card_count = std::uint32_t(geometry.cards.size());
    result.tile_count = std::uint32_t(storage->tiles.size());
    result.atlas_plane_count = std::uint32_t(storage->planes.size());
    result.structural_lock_count = std::uint32_t(geometry.motion_guides.size());
    result.triangle_budget = cards.triangle_budget;
    result.style_mode = cards.style;
    result.material_mode = cards.material;
    result.flags = geometry.flags;
    result.owner = storage.get();
    result.vertices = view_data(geometry.vertices);
    result.indices = view_data(geometry.indices);
    result.quad_indices = view_data(geometry.quad_indices);
    result.index_uv = view_data(geometry.index_uv);
    result.quad_index_uv = view_data(geometry.quad_index_uv);
    result.cards = view_data(geometry.cards);
    result.tiles = view_data(storage->tiles);
    result.atlas_planes = view_data(storage->planes);
    result.frame = {{frame.origin_world.x, frame.origin_world.y, frame.origin_world.z},
                    frame.world_units_per_canonical_unit, frame.front_axis, frame.front_confidence};
    result.meters_per_world_unit = frame.meters_per_world_unit;
    result.groom_mm_world = frame.world_length(frame.canonical_mm(1));
    result.stage02_ms = stage02_ms;
    result.backend_ms = backend_ms;
    result.atlas_ms = atlas_ms;
    *out = result;
    storage.release();
}
#endif

thread_local std::array<char, 512> last_error{};
MtgStatus record_error(std::array<char, 512> &error, MtgStatus status, const char *message) noexcept {
    // Allocation-free even while handling bad_alloc. Keep diagnostics valid UTF-8
    // if a worker's std::exception::what() comes from the local Windows code page.
    std::size_t n = 0;
    for (; message[n] && n + 1 < error.size(); ++n) {
        auto c = static_cast<unsigned char>(message[n]);
        error[n] = c >= 32 && c < 127 ? char(c) : '?';
    }
    error[n] = '\0';
    return status;
}
MtgStatus fail(MtgStatus status, const char *message) noexcept {
    return record_error(last_error, status, message);
}
#if !defined(__EMSCRIPTEN__) || defined(MTG_BUILD_CARDS_V2)
thread_local std::array<char, 512> cards_error{};
#endif
template <class Action> MtgStatus groom_api(Action action) noexcept {
    try {
        action();
        last_error[0] = '\0';
        return MTG_OK;
    } catch (const SolveError &e) {
        return fail(e.status(), e.what());
    } catch (const std::bad_alloc &) {
        return fail(MTG_OUT_OF_MEMORY, "Insufficient memory for solve");
    } catch (const std::length_error &e) {
        return fail(MTG_LIMIT_EXCEEDED, e.what());
    } catch (const std::exception &e) {
        return fail(MTG_INTERNAL_ERROR, e.what());
    } catch (...) {
        return fail(MTG_INTERNAL_ERROR, "Unknown native exception");
    }
}
} // namespace
} // namespace mtg

extern "C" MTG_API MtgStatus MTG_CALL mtg_solve_groom(const MtgInputMesh *mesh, const MtgSolveConfig *config,
                                                      MtgOutputGroom *out) noexcept {
    return mtg_solve_groom_ex(mesh, config, nullptr, out);
}
extern "C" MTG_API MtgStatus MTG_CALL mtg_solve_groom_ex(const MtgInputMesh *mesh, const MtgSolveConfig *config,
                                                         const MtgScalpInputV1 *scalp, MtgOutputGroom *out) noexcept {
    return mtg::groom_api([&] { mtg::solve(mesh, config, scalp, out); });
}
extern "C" MTG_API MTG_FACIAL_WASM_EXPORT MtgStatus MTG_CALL mtg_solve_facial_groom_v1(const MtgInputMesh *mesh,
        const MtgFacialGroomConfig *config, MtgOutputGroom *out) noexcept {
    return mtg::groom_api([&] { mtg::solve_facial(mesh, config, out); });
}
extern "C" MTG_API int32_t MTG_CALL mtg_solve_groom_with_prior(const MtgInputMesh *mesh, const MtgSolveConfig *config,
    const MtgScalpInputV1 *scalp, const MtgNeuralFlowPriorV1 *prior, MtgOutputGroom *out) noexcept {
    if (!prior)
        return mtg_solve_groom_ex(mesh, config, scalp, out);
    return mtg::groom_api([&] { mtg::solve(mesh, config, scalp, out, prior); });
}
extern "C" MTG_API int32_t MTG_CALL mtg_resolve_canonical_frame(const MtgInputMesh *source,
    const MtgSolveConfig *config, MtgCanonicalFrameV1 *out_frame) noexcept {
    return mtg::groom_api([&] {
        if (!out_frame || !mtg::aligned(out_frame))
            mtg::invalid("Missing or misaligned canonical frame output");
        const auto o = mtg::validate_options(config);
        const auto mesh = mtg::validate_mesh(source);
        // Reuse Stage 1 wholesale: AUTO, canonical mesh, and cranial fit must
        // agree with a solve even when source classification affects the fit.
        const auto result = mtg::analyze_structure(*source, mesh, config, o, nullptr);
        const auto &a = result.analysis.source;
        const auto &origin = a.frame.origin_world;
        const auto &head = a.cranial.head_center;
        const auto &crown = a.cranial.crown_center;
        *out_frame = {{origin.x, origin.y, origin.z}, a.frame.world_units_per_canonical_unit,
                      a.frame.front_axis, {head.x, head.y, head.z}, a.cranial.skull_radius,
                      {crown.x, crown.y, crown.z}};
    });
}
extern "C" MTG_API MTG_FACIAL_WASM_EXPORT void MTG_CALL mtg_free_groom(MtgOutputGroom *groom) noexcept {
    if (!groom || !mtg::aligned(groom) || groom->struct_size != sizeof(*groom) ||
        groom->abi_version != MTG_ABI_VERSION)
        return;
    delete static_cast<mtg::GroomStorage *>(groom->owner);
    *groom = {};
    groom->struct_size = sizeof(*groom);
    groom->abi_version = MTG_ABI_VERSION;
}
extern "C" MTG_API std::uint32_t MTG_CALL mtg_abi_version(void) noexcept {
    return MTG_ABI_VERSION;
}
extern "C" MTG_API const char *MTG_CALL mtg_last_error(void) noexcept {
    return mtg::last_error.data();
}

#ifndef __EMSCRIPTEN__
extern "C" MTG_API std::uint32_t MTG_CALL ah_cards_abi_version(void) noexcept {
    return AH_CARDS_ABI_VERSION;
}
#endif
#if !defined(__EMSCRIPTEN__) || defined(MTG_BUILD_CARDS_V2)
extern "C" MTG_API const char *MTG_CALL ah_cards_last_error(void) noexcept {
    return mtg::cards_error.data();
}
#endif
#ifndef __EMSCRIPTEN__
extern "C" MTG_API std::int32_t MTG_CALL ah_solve_cards_v1(const MtgInputMesh *source,
        const MtgSolveConfig *config, const AhCardConfigV1 *cards, AhOutputCardsV1 *out) noexcept {
    auto &error = mtg::cards_error;
    try {
        mtg::solve_cards(source, config, cards, out);
        error[0] = '\0';
        return MTG_OK;
    } catch (const mtg::SolveError &e) {
        return mtg::record_error(error, e.status(), e.what());
    } catch (const std::bad_alloc &) {
        return mtg::record_error(error, MTG_OUT_OF_MEMORY, "Insufficient memory for cards solve");
    } catch (const std::length_error &e) {
        return mtg::record_error(error, MTG_LIMIT_EXCEEDED, e.what());
    } catch (const std::exception &e) {
        return mtg::record_error(error, MTG_INTERNAL_ERROR, e.what());
    } catch (...) {
        return mtg::record_error(error, MTG_INTERNAL_ERROR, "Unknown native cards exception");
    }
}
extern "C" MTG_API void MTG_CALL ah_free_cards_v1(AhOutputCardsV1 *out) noexcept {
    if (!out || !mtg::aligned(out) || out->struct_size != sizeof(*out) || out->abi_version != AH_CARDS_ABI_VERSION)
        return;
    delete static_cast<mtg::CardStorage *>(out->owner);
    *out = {};
    out->struct_size = sizeof(*out);
    out->abi_version = AH_CARDS_ABI_VERSION;
}

#endif // desktop Cards v1

#ifdef MTG_BUILD_CARDS_V2
extern "C" MTG_API std::uint32_t MTG_CALL ah_cards_abi_version_v2() noexcept {
    return AH_CARDS_ABI_VERSION_2;
}
extern "C" MTG_API std::int32_t MTG_CALL ah_solve_cards_v2(const MtgInputMesh *source, const MtgSolveConfig *config,
        const AhCardsV2Config *cards, AhCardsV2Output *out) noexcept {
    auto &error = mtg::cards_error;
    try {
        mtg::solve_cards_v2(source, config, cards, out);
        error[0] = '\0';
        return MTG_OK;
    } catch (const mtg::SolveError &e) {
        return mtg::record_error(error, e.status(), e.what());
    } catch (const std::bad_alloc &) {
        return mtg::record_error(error, MTG_OUT_OF_MEMORY, "Insufficient memory for Cards v2 solve");
    } catch (const std::length_error &e) {
        return mtg::record_error(error, MTG_LIMIT_EXCEEDED, e.what());
    } catch (const std::exception &e) {
        return mtg::record_error(error, MTG_INTERNAL_ERROR, e.what());
    } catch (...) {
        return mtg::record_error(error, MTG_INTERNAL_ERROR, "Unknown native Cards v2 exception");
    }
}
extern "C" MTG_API std::int32_t MTG_CALL ah_cards_motion_rig_v2(
        const AhCardsV2Output *cards, AhCardsMotionRig *rig) noexcept {
    if (!cards || !rig || !mtg::aligned(cards) || !mtg::aligned(rig))
        return MTG_INVALID_ARGUMENT;
    if (cards->struct_size != sizeof(*cards) || cards->abi_version != AH_CARDS_ABI_VERSION_2 ||
        rig->struct_size != sizeof(*rig) || rig->version != AH_CARDS_MOTION_VERSION)
        return MTG_ABI_MISMATCH;
    if (!cards->owner)
        return MTG_INVALID_ARGUMENT;
    const auto &geometry = static_cast<const mtg::CardV2Storage *>(cards->owner)->geometry;
    auto result = geometry.motion;
    result.struct_size = sizeof(result);
    result.version = AH_CARDS_MOTION_VERSION;
    result.guide_count = std::uint32_t(geometry.motion_guides.size());
    result.point_count = std::uint32_t(geometry.motion_points.size());
    result.row_count = std::uint32_t(geometry.motion_rows.size());
    result.guides = mtg::view_data(geometry.motion_guides);
    result.points = mtg::view_data(geometry.motion_points);
    result.rows = mtg::view_data(geometry.motion_rows);
    *rig = result;
    return MTG_OK;
}
extern "C" MTG_API void MTG_CALL ah_free_cards_v2(AhCardsV2Output *out) noexcept {
    if (!out || !mtg::aligned(out) || out->struct_size != sizeof(*out) || out->abi_version != AH_CARDS_ABI_VERSION_2)
        return;
    delete static_cast<mtg::CardV2Storage *>(out->owner);
    *out = {};
    out->struct_size = sizeof(*out);
    out->abi_version = AH_CARDS_ABI_VERSION_2;
}
#endif
