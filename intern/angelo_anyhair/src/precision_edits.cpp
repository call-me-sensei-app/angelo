#include "precision_internal.hpp"

namespace mtg {
using namespace precision_detail;

namespace precision_detail {
// Interpolate the original polyline, including support provenance. Radius and
// layer parameters keep their authored root-to-tip profiles at the new knots.
PathSample at_index(std::span<const DraftPoint> p, float x) {
    x = std::clamp(x, 0.f, float(p.size() - 1));
    auto j = std::min(std::size_t(x), p.size() - 2);
    return interpolate(p[j].sample, p[j + 1].sample, x - float(j));
}
struct RimValue {
    float z, slope, x;
};
struct RimSpline {
    std::span<const RimKnot> knots;
    std::vector<float> slopes;
    explicit RimSpline(std::span<const RimKnot> k) : knots(k), slopes(k.size()) {
        auto n = k.size();
        std::vector<float> h(n - 1), s(n - 1);
        for (std::size_t i = 0; i + 1 < n; ++i) {
            h[i] = k[i + 1].y - k[i].y;
            s[i] = (k[i + 1].z - k[i].z) / h[i];
        }
        if (n == 2) {
            slopes[0] = slopes[1] = s.front();
            return;
        }
        auto end = [](float a, float b, float d, float e) {
            float m = ((2 * a + b) * d - a * e) / (a + b);
            if (m * d <= 0)
                return 0.f;
            if (d * e < 0 && std::abs(m) > 3 * std::abs(d))
                return 3 * d;
            return m;
        };
        slopes.front() = end(h[0], h[1], s[0], s[1]);
        slopes.back() = end(h[n - 2], h[n - 3], s[n - 2], s[n - 3]);
        for (std::size_t i = 1; i + 1 < n; ++i) {
            if (s[i - 1] * s[i] <= 0)
                continue;
            float w1 = 2 * h[i] + h[i - 1], w2 = h[i] + 2 * h[i - 1];
            slopes[i] = (w1 + w2) / (w1 / s[i - 1] + w2 / s[i]);
        }
    }
    std::optional<RimValue> eval(float y) const {
        if (y < knots.front().y || y > knots.back().y)
            return {};
        auto hi = std::lower_bound(knots.begin() + 1, knots.end(), y,
                                   [](const RimKnot &k, float v) { return k.y < v; });
        auto j = std::size_t(hi - knots.begin()) - 1;
        auto a = knots[j], b = knots[j + 1];
        float h = b.y - a.y, t = (y - a.y) / h, t2 = t * t, t3 = t * t2;
        return RimValue{(2 * t3 - 3 * t2 + 1) * a.z + (t3 - 2 * t2 + t) * h * slopes[j] +
                            (-2 * t3 + 3 * t2) * b.z + (t3 - t2) * h * slopes[j + 1],
                        (6 * t2 - 6 * t) * (a.z - b.z) / h + (3 * t2 - 4 * t + 1) * slopes[j] +
                            (3 * t2 - 2 * t) * slopes[j + 1],
                        std::lerp(a.x, b.x, t)};
    }
};

bool support_at(const SourceAnalysis &a, Vec3f p, const SurfaceFilter &filter, float tolerance) {
    auto plane = compatible_plane(a, p, tolerance * 2, filter);
    return plane.confidence > 0 && std::abs(plane.signed_gap) <= tolerance &&
           nearest_exterior(a, p, tolerance, filter).has_value();
}
void fit_tip(const SourceAnalysis &a, const FlowAndFeatures &f, const DraftCurve &c, std::span<DraftPoint> p,
             const std::vector<RimSpline> &splines) {
    const float mm = a.frame.canonical_mm(1);
    const auto n = p.size();
    const auto &tip = p.back().sample;
    auto direction = unit(tip.position - p[n - 3].sample.position);
    if (direction.z >= -.35f || tip.support.face < 0)
        return;
    const RimSpline *rim = nullptr;
    float best_depth = 3 * mm;
    for (const auto &run : splines)
        if (auto r = run.eval(tip.position.y); r && std::abs(r->slope) < 1.35f) {
            float depth = std::abs(tip.position.x - r->x);
            if (depth <= best_depth) {
                best_depth = depth;
                rim = &run;
            }
        }
    if (!rim)
        return;
    auto gap = [&](Vec3f v) {
        auto r = rim->eval(v.y);
        return r ? v.z - r->z + .5f * mm : std::numeric_limits<float>::quiet_NaN();
    };
    float d = gap(tip.position);
    if (std::abs(d) > 4 * mm || std::abs(d) < .35f * mm)
        return;
    std::vector<PathSample> candidate(n);
    float trim = 0;
    const auto filter = filter_for(a, f, c, tip);
    for (std::size_t j = 0; j < n; ++j)
        candidate[j] = p[j].sample;
    if (d < 0) {
        std::size_t j = n - 1;
        while (j > 1 && n - j <= 8 && gap(p[j - 1].sample.position) < 0)
            --j;
        auto a0 = p[j - 1].sample.position, b = p[j].sample.position;
        if (!(gap(a0) >= 0 && gap(b) < 0))
            return;
        float lo = 0, hi = 1;
        for (int k = 0; k < 14; ++k) {
            float t = .5f * (lo + hi);
            float g = gap(mix(a0, b, t));
            if (!std::isfinite(g))
                return;
            if (g >= 0)
                lo = t;
            else
                hi = t;
        }
        trim = float(n - 1) - (float(j - 1) + .5f * (lo + hi));
        if (trim > .45f * float(n - 1) / 1.875f)
            return;
        for (std::size_t k = 1; k < n; ++k)
            candidate[k] = at_index(p, float(k) - trim * ease((float(k) / float(n - 1) - .55f) / .45f));
    } else {
        float lo = 0, hi = 16 * mm;
        if (!(gap(tip.position + direction * hi) <= 0))
            return;
        for (int k = 0; k < 14; ++k) {
            float t = .5f * (lo + hi);
            float g = gap(tip.position + direction * t);
            if (!std::isfinite(g))
                return;
            if (g > 0)
                lo = t;
            else
                hi = t;
        }
        auto delta = direction * (.5f * (hi + lo));
        if (std::abs(delta.y) > 4 * mm)
            return;
        for (int k = 1; k <= 5; ++k)
            if (!support_at(a, tip.position + delta * (float(k) / 5), filter, 2.4f * mm))
                return;
        for (std::size_t k = 1; k < n; ++k)
            candidate[k].position =
                candidate[k].position + delta * ease((float(k) / float(n - 1) - .60f) / .40f);
    }
    for (std::size_t j = 1; j < n; ++j) {
        if (length(candidate[j].position - p[j].sample.position) < 1e-8f)
            continue;
        auto local = filter_for(a, f, c, candidate[j]);
        if (!support_at(a, candidate[j].position, local, 2.4f * mm) ||
            !support_at(a, mix(candidate[j - 1].position, candidate[j].position, .5f), local, 2.8f * mm) ||
            crosses_cavity(a, candidate[j - 1].position, candidate[j].position))
            return;
    }
    for (std::size_t j = 1; j < n; ++j)
        p[j].sample = candidate[j];
}
bool raised_curve(const FlowAndFeatures &f, const DraftCurve &c) {
    return c.stem_routed || (c.feature >= 0 && f.features[c.feature].kind == FeatureKind::ahoge);
}


std::optional<AhogeReturn> ahoge_return_cut(const SourceAnalysis &a, const FlowAndFeatures &f,
                                           const DraftCurve &c, std::span<const DraftPoint> path, unsigned join) {
    const auto last = path.size() - 1;
    const auto pos = [&](std::size_t j) { return path[j].sample.position; };
    if (last <= join + 2 || c.braid_bundle >= 0 || c.updo_region >= 0 || pos(last).z >= pos(last - 1).z)
        return {};
    const auto apex = std::size_t(std::max_element(path.begin(), path.end(), [](const auto &p, const auto &q) {
        return p.sample.position.z < q.sample.position.z;
    }) - path.begin());
    const float r = a.cranial.skull_radius;
    const auto peak = pos(apex), stem = pos(0);
    const float rise = peak.z - stem.z, drop = peak.z - pos(last).z;
    if (apex < 2 || apex <= join || apex + 1 >= last || drop < .065f * r)
        return {};

    const bool typed = raised_curve(f, c);
    if (!typed) {
        const float roof = a.scalp.bvh.nodes.front().bounds.max.z;
        if (peak.z <= roof + .16f * r || stem.z <= roof - .18f * r || rise <= .12f * r ||
            rise >= .35f * r || length(peak - stem) >= .57f * r || drop <= .24f * r)
            return {};
    }

    const float phase = c.kind == CurveKind::macro_guide ? .5f : c.flyaway_key;
    const float stem_clearance = std::lerp(.10f, .14f, phase) * r;
    const float bed_clearance = std::lerp(.036f, .062f, phase) * r;
    const auto clearance = [&](Vec3f p) {
        float gap = INFINITY;
        for (std::size_t j = 1; j < apex; ++j) {
            const auto start = pos(j - 1), segment = pos(j) - start;
            const float squared = dot(segment, segment);
            if (squared > 0.f) {
                const float u = std::clamp(dot(p - start, segment) / squared, 0.f, 1.f);
                gap = std::min(gap, length(p - (start + segment * u)) / stem_clearance);
            }
        }
        // Use the underlying crown sheet as the contact surface for a
        // descending tip on the side away from its stem.
        if (const auto bed = crown_bed_hit(a, p.x, p.y); bed && bed->normal.z > .18f) {
            const auto face = bed->ref.face;
            const auto feature = f.feature_by_face[face];
            if (raised_region(a, f, face) < 0 && feature >= 0 && f.features[feature].kind != FeatureKind::ahoge)
                gap = std::min(gap, (p.z - bed->position.z) * bed->normal.z / bed_clearance);
        }
        return gap;
    };
    if (clearance(pos(last)) >= 1.f)
        return {};
    for (auto j = last; j > apex; --j) {
        if (clearance(pos(j - 1)) < 1.f)
            continue;
        float lo = 0.f, hi = 1.f;
        for (unsigned k = 0; k < 5; ++k) {
            const float mid = .5f * (lo + hi);
            if (clearance(mix(pos(j - 1), pos(j), mid)) >= 1.f)
                lo = mid;
            else
                hi = mid;
        }
        const float station = float(j - 1) + lo;
        if (station > float(apex))
            return AhogeReturn{apex, station};
        break;
    }
    return {};
}
} // namespace precision_detail

void open_ahoge_tips(const SourceAnalysis &a, const FlowAndFeatures &f, const SolveOptions &, GroomDraft &d,
                     MtgSolveStats &stats) {
    for (const auto &c : d.curves) {
        auto path = std::span(d.points).subspan(c.points.first, c.points.count);
        const auto last = path.size() - 1;
        const auto cut = ahoge_return_cut(a, f, c, path, 0);
        if (!cut)
            continue;
        const auto apex = cut->apex;
        // Keep the stem and crest controls, and resample only the descending
        // tail. Traverse backwards to keep the source controls available.
        for (auto j = last; j > apex; --j) {
            const float u = float(j - apex) / float(last - apex);
            path[j].sample = at_index(path, std::lerp(float(apex), cut->station, u));
        }
        ++stats.opened_ahoge_count;
    }
}

void snap_bang_rim(const SourceAnalysis &a, const FlowAndFeatures &f, const SolveOptions &o, GroomDraft &d) {
    std::vector<RimSpline> splines;
    for (auto run : a.bang_rim.runs) {
        if (run.count < 2)
            continue;
        auto k = std::span(a.bang_rim.knots).subspan(run.first, run.count);
        if (std::adjacent_find(k.begin(), k.end(), [](auto p, auto q) { return !(p.y < q.y); }) == k.end())
            splines.emplace_back(k);
    }
    if (splines.empty())
        return;
    parallel_ranges(d.curves.size(), o.thread_count, 32, [&](auto first, auto last) {
        for (auto i = first; i < last; ++i) {
            auto &c = d.curves[i];
            if (c.kind != CurveKind::macro_guide && !c.stem_routed &&
                c.feature >= 0 && f.features[c.feature].kind == FeatureKind::bang && c.points.count >= 3)
                fit_tip(a, f, c, std::span(d.points).subspan(c.points.first, c.points.count), splines);
        }
    });
}

namespace precision_detail {
bool crown_sheet_zone(const SourceAnalysis &a, Vec3f p) {
    const auto q = p - a.cranial.head_center;
    const float r = a.cranial.skull_radius;
    return q.z > .40f * r && std::hypot(q.x, q.y) < 1.45f * r;
}

bool distal_lock_zone(const SourceAnalysis &a, Vec3f p) {
    const auto q = p - a.cranial.head_center;
    const float r = a.cranial.skull_radius;
    return q.z < -2.05f * r && std::abs(q.y) > .48f * r;
}

// A nearest triangle can be the edge of an overlapping shingle. Resolve
// its signed gap on the outer radial channel before moving an entire lock.
float crown_excess(const SourceAnalysis &a, Vec3f p, float local_gap, float mm) {
    if (local_gap <= .85f * mm)
        return 0.f;
    const auto radial = unit(p - a.cranial.head_center);
    const float start = .86f * a.cranial.skull_radius;
    const auto roof = ray_cast(a.mesh, a.exterior_bvh, p + radial * start, radial * -1.f,
                               start + .53f * a.cranial.skull_radius);
    return roof ? std::max(0.f, roof->distance - start) : local_gap;
}

// Check the closest wall without a bank-facing filter: a filter can discard
// the inner wall of a curl and incorrectly license a chord in the open air.
bool exterior_point_supported(const SourceAnalysis &a, Vec3f p, float mm, bool distal,
                              ComponentId component) {
    const float reach = (distal ? 18.f : 29.f) * mm;
    const auto hit = nearest_exterior(a, p, reach, {{}, -1.f, component});
    if (!hit)
        return false;
    const float signed_gap = dot(p - hit->position, hit->normal);
    if (signed_gap > (distal ? .85f : 1.25f) * mm)
        return false;
    return !distal || hit->distance <= 3.3f * mm || distal_tube_contains(a, p, *hit, reach);
}

bool exterior_edit_supported(const SourceAnalysis &a, Vec3f from, Vec3f to, float mm, bool check_distal) {
    const auto probe = [&](Vec3f p) {
        if (check_distal && distal_lock_zone(a, p))
            return exterior_point_supported(a, p, mm, true);
        return !crown_sheet_zone(a, p) || exterior_point_supported(a, p, mm, false);
    };
    if (!probe(to) || !probe(mix(from, to, .5f)))
        return false;
    if (length(to - from) <= 9.f * mm)
        return true;
    return probe(mix(from, to, .25f)) && probe(mix(from, to, .75f));
}

std::span<const DraftPoint> CrownContinuations::path_of(unsigned i) const {
    const auto &range = d.curves[i].points;
    return std::span<const DraftPoint>(d.points).subspan(range.first, range.count);
}

DraftPoint CrownContinuations::entry_at(const Downstream &link) const {
    const auto path = path_of(link.guide);
    auto entry = path[link.station];
    if (link.fraction > 0.f) {
        const auto &next = path[link.station + 1];
        entry.sample = interpolate(entry.sample, next.sample, link.fraction);
        entry.radius = std::lerp(entry.radius, next.radius, link.fraction);
    }
    return entry;
}

CrownContinuations::CrownContinuations(const SourceAnalysis &a, const FlowAndFeatures &f, const GroomDraft &d, bool rooted)
    : a(a), d(d), mm(a.frame.canonical_mm(1)), radius(a.cranial.skull_radius), graft_pitch(18.f * mm),
      center(a.cranial.head_center) {
    for (unsigned i = 0; i < d.guide_curve_count; ++i) {
        const auto path = path_of(i);
        const auto &c = d.curves[i];
        if (raised_curve(f, c) || c.braid_bundle >= 0 || path.size() < 4)
            continue;
        const auto tip = path.back().sample.position;
        if (tip.z > center.z + .33f * radius)
            continue;
        float remaining = 0.f;
        for (std::size_t j = path.size() - 1; j-- > (rooted ? c.scalp_gather_end : 0u);) {
            const auto p = path[j].sample.position, q = path[j + 1].sample.position;
            remaining += length(q - p);
            if (remaining < 52.f * mm || p.z < center.z - .34f * radius || length(p - center) > 1.80f * radius)
                continue;
            const auto direction = unit(q - p);
            if (length(direction) < .8f)
                continue;
            const unsigned slots = rooted ? std::max(1u, unsigned(std::ceil(length(q - p) / (8.f * mm)))) : 1u;
            for (unsigned slot = 0; slot < slots; ++slot) {
                const float t = float(slot) / slots;
                const auto point = mix(p, q, t);
                downstream.emplace(cell_at(point, graft_pitch, a.parting.distance(point) >= 0.f),
                                   Downstream{i, unsigned(j), t, direction});
            }
        }
    }
}

bool CrownContinuations::graft(std::vector<DraftPoint> &points, const DraftPoint &seat, Vec3f forward, bool bank,
           float depth, float root_radius, bool rooted, bool resume_bank) const {
    if (downstream.empty())
        return false;
    const auto p = seat.sample.position;
    const auto key = cell_at(p, graft_pitch, bank);
    const auto face = seat.sample.support.face;
    const auto component = face >= 0 ? a.faces[face].component : invalid_id;
    struct Choice { const Downstream *link{}; float cost = INFINITY; };
    std::array<Choice, 8> choices{};
    for (int dx = -1; dx <= 1; ++dx)
        for (int dy = -1; dy <= 1; ++dy)
            for (int dz = -1; dz <= 1; ++dz) {
                const auto [start, end] = downstream.equal_range({key.x + dx, key.y + dy, key.z + dz, key.bank});
                for (auto it = start; it != end; ++it) {
                    const auto &link = it->second;
                    const auto sample = entry_at(link).sample;
                    const auto offset = sample.position - p;
                    const float gap = length(offset);
                    const auto donor_face = sample.support.face;
                    if (gap > (rooted ? 18.f : 21.f) * mm || gap < 1.5f * mm || dot(offset, forward) < -.10f * gap ||
                        dot(offset, link.direction) < -.20f * gap || dot(forward, link.direction) < .32f ||
                        dot(seat.sample.outward, sample.outward) < .28f ||
                        (component >= 0 && donor_face >= 0 && a.faces[donor_face].component != component &&
                         (!rooted || gap > 9.f * mm || dot(seat.sample.outward, sample.outward) < .63f)))
                        continue;
                    if (resume_bank && on_part(a, sample.position) &&
                        std::abs(a.parting.distance(sample.position)) <
                            std::max(5.f * mm, std::abs(a.parting.distance(p)) - 1.f * mm))
                        continue;
                    const float score = gap + (1.f - dot(forward, link.direction)) * (12.f * mm) +
                        (1.f - dot(unit(offset), forward)) * (9.f * mm) +
                        (1.f - dot(unit(offset), link.direction)) * (6.f * mm);
                    if (score < choices.back().cost) {
                        auto where = choices.end() - 1;
                        while (where != choices.begin() && score < (where - 1)->cost) {
                            *where = *(where - 1);
                            --where;
                        }
                        *where = {&link, score};
                    }
                }
            }
    for (const auto &choice : choices) {
        if (!choice.link)
            break;
        const auto &link = *choice.link;
        const auto entry_point = entry_at(link);
        const auto &entry = entry_point.sample;
        const auto tail = path_of(link.guide).subspan(link.station + 1);
        const float gap = length(entry.position - p);
        auto last = p;
        bool clear = true;
        const auto donor_component = entry.support.face >= 0 ? a.faces[entry.support.face].component : component;
        const auto sheet = rooted && donor_component != component ? invalid_id : component;
        const auto in_sheet = [&](Vec3f from, Vec3f to) {
            if (crosses_part(a, from, to) || crosses_cavity(a, from, to))
                return false;
            for (float t : {.25f, .5f, .75f, 1.f})
                if (!exterior_point_supported(a, mix(from, to, t), mm, false, sheet))
                    return false;
            return true;
        };
        std::array<DraftPoint, 3> handoff;
        for (unsigned j = 0; j < handoff.size(); ++j) {
            const float u = float(j + 1) / float(handoff.size() + 1), v = 1.f - u;
            auto q = interpolate(seat.sample, entry, ease(u));
            q.position = mix(p, entry.position, u * u * (3.f - 2.f * u)) +
                (forward * v - link.direction * u) * (gap * u * v * .85f);
            if (!in_sheet(last, q.position)) {
                clear = false;
                break;
            }
            handoff[j] = {q, root_radius, depth};
            last = q.position;
        }
        if (!clear || !in_sheet(last, entry.position))
            continue;
        const auto start = points.size();
        if (points.empty())
            points.push_back(seat);
        points.insert(points.end(), handoff.begin(), handoff.end());
        points.push_back(entry_point);
        points.back().volume_depth = depth;
        for (auto k : tail) {
            k.volume_depth = depth;
            points.push_back(k);
        }
        return points.size() > start + 3;
    }
    return false;
}

} // namespace precision_detail

void bridge_crown_gaps(const SourceAnalysis &a, const FlowAndFeatures &f, const SolveOptions &o, GroomDraft &d,
                       MtgSolveStats &stats) {
    const auto budget = o.render_budget();
    const auto count = std::min(budget / 5u, budget - d.guide_curve_count);
    if (!count)
        return;
    const float mm = a.frame.canonical_mm(1), radius = a.cranial.skull_radius;
    const auto center = a.cranial.head_center;
    const auto &cap = a.scalp.mesh;
    auto part = [&](Vec3f p) { return a.parting.distance(p); };
    auto within_part = [&](Vec3f p) { return on_part(a, p); };
    auto scalp_at = [&](Vec3f dir) {
        return ray_cast(cap, a.scalp.bvh, center, dir, 2.f * radius);
    };
    auto shell_at = [&](Vec3f dir, float skin) -> std::optional<SurfaceHit> {
        const auto valid = [&](const SurfaceHit &hit) {
            const auto q = hit.position - center;
            return dot(a.faces[hit.ref.face].normal, dir) > .18f &&
                (!aperture_zone(a, hit.position) || q.z > .48f * radius || std::abs(q.y) > .61f * radius);
        };
        // The cap can lie well below a stylized shell. Search the full
        // measured radial channel, including scans whose first sheet faces in.
        const float lo = skin - .032f * radius, hi = skin + .82f * radius;
        float begin = lo;
        for (int pass = 0; pass < 5 && begin < hi; ++pass) {
            auto hit = ray_cast(a.mesh, a.exterior_bvh, center + dir * begin, dir, hi - begin);
            if (!hit)
                break;
            if (valid(*hit)) {
                hit->distance = begin + hit->distance - skin;
                return hit;
            }
            begin += hit->distance + .008f * radius;
        }
        // A thick, swept lock can sit well beyond the cavity liner. Probe
        // from outside as well so the first interior fold cannot hide it.
        const float outer = skin + 1.40f * radius;
        if (auto hit = ray_cast(a.mesh, a.exterior_bvh, center + dir * outer, dir * -1.f, outer - lo);
            hit && valid(*hit)) {
            hit->distance = outer - hit->distance - skin;
            return hit;
        }
        // A narrow ray can miss between overlapping locks. Require nearby
        // outward hair to license an undercoat across such a discontinuity.
        const auto seed = center + dir * (skin + .17f * radius);
        if (auto hit = nearest_exterior(a, seed, .21f * radius, {dir, .38f}); hit && valid(*hit)) {
            hit->distance = dot(hit->position - center, dir) - skin;
            return hit;
        }
        return {};
    };

    const CrownContinuations downstream(a, f, d, false);
    const auto path_of = [&](unsigned i) {
        const auto &range = d.curves[i].points;
        return std::span<const DraftPoint>(d.points).subspan(range.first, range.count);
    };
    struct Patch {
        ScalpFaceId face;
        double end;
    };
    std::vector<unsigned> occupancy(cap.triangles.size());
    // Count visible rail stations on the cap. A patch without stations has
    // priority even if its closest stream belongs to a different source lock.
    for (std::size_t row = 0; row < d.guide_curve_count; ++row) {
        const auto &c = d.curves[row];
        auto path = std::span(d.points).subspan(c.points.first, c.points.count);
        for (const auto &p : path) {
            const auto v = p.sample.position - center;
            if (v.z < -.35f * radius || length(v) > 1.55f * radius)
                continue;
            if (const auto q = scalp_at(unit(v)); q && length(p.sample.position - q->position) < .23f * radius)
                ++occupancy[q->ref.face];
        }
    }
    // The triangular cap is a UV chart, not an equal-area parameterization.
    // Stratify by surface area and the nearby coverage deficit.
    struct Support {
        SurfaceHit shell;
        Vec3f radial;
        float area{};
        bool covered{};
    };
    std::vector<Support> support(cap.triangles.size());
    auto hairline = [&](Vec3f p) {
        const auto q = p - center;
        return !aperture_zone(a, p) || q.z > .43f * radius || std::abs(q.y) > .60f * radius;
    };
    parallel_ranges(support.size(), o.thread_count, 64, [&](auto first, auto last) {
        for (auto i = first; i < last; ++i) {
            const auto t = cap.triangles[i];
            const auto p = cap.vertices[t[0]], q = cap.vertices[t[1]], s = cap.vertices[t[2]];
            const auto x = (p + q + s) * (1.f / 3.f);
            const auto v = x - center;
            auto &out = support[i];
            out.radial = unit(v);
            if (out.radial.z < -.49f || !hairline(x))
                continue;
            const auto u = q - p, w = s - p;
            out.area = std::sqrt(std::max(0.f, dot(u, u) * dot(w, w) - dot(u, w) * dot(u, w)));
            if (const auto shell = shell_at(out.radial, length(v))) {
                out.shell = *shell;
                out.covered = true;
            }
        }
    });
    // Small gaps between measured sheets inherit nearby flow and pigment.
    // A sector must see support on its own side of the part.
    auto adjacent = support;
    parallel_ranges(support.size(), o.thread_count, 64, [&](auto first, auto last) {
        for (auto i = first; i < last; ++i) {
            auto &out = adjacent[i];
            if (out.covered || out.area <= 0.f)
                continue;
            const auto dir = out.radial;
            const auto local = scalp_at(dir);
            if (!local)
                continue;
            const auto x = local->position;
            const auto side = unit(Vec3f{-dir.y, dir.x, 0.f});
            const auto down = unit(Vec3f{0, 0, -1.f} + dir * dir.z);
            unsigned neighbors = 0;
            float best = INFINITY;
            for (const auto tilt : {side, side * -1.f, down, down * -1.f}) {
                if (const auto foot = scalp_at(unit(dir + tilt * .16f))) {
                    const auto &q = support[foot->ref.face];
                    if (!q.covered || (within_part(x) && part(x) * part(foot->position) < 0.f))
                        continue;
                    ++neighbors;
                    const float distance = length(q.shell.position - x);
                    if (distance < best) {
                        best = distance;
                        out.shell = q.shell;
                    }
                }
            }
            out.covered = neighbors >= 1 && (neighbors >= 2 || occupancy[i] > 0);
        }
    });
    support.swap(adjacent);
    auto bank_weight = [&](Vec3f p) {
        if (!a.parting.split())
            return 0.f;
        const auto &knots = a.parting.knots;
        const auto end = std::min(p.x - knots.front().x, knots.back().x - p.x);
        return ease((end + 12.f * mm) / (28.f * mm)) * ease(1.f - std::abs(part(p)) / (.40f * radius));
    };
    std::vector<Patch> patches;
    double total = 0;
    for (std::size_t i = 0; i < support.size(); ++i) {
        if (support[i].covered) {
            const auto t = cap.triangles[i];
            const auto centroid = (cap.vertices[t[0]] + cap.vertices[t[1]] + cap.vertices[t[2]]) * (1.f / 3.f);
            const float rim_weight = 1.f + 1.15f * ease((.54f - support[i].radial.z) / .78f);
            // The UV-area allocation alone under-samples the narrow bank
            // where there are few traced exterior rails to carry density.
            const float bank = bank_weight(centroid);
            total += support[i].area * ((.45 + 1.30 / std::sqrt(1. + occupancy[i])) * rim_weight + 12.f * bank);
            patches.push_back({ScalpFaceId(i), total});
        }
    }
    if (patches.empty())
        return;
    auto random = [&](std::uint32_t x) {
        x ^= o.seed;
        x ^= x >> 16; x *= 0x7feb352du; x ^= x >> 15; x *= 0x846ca68bu; x ^= x >> 16;
        return float(x >> 8) * (1.f / 16777216.f);
    };
    struct Bank {
        DraftCurve curve;
        std::vector<DraftPoint> points;
    };
    // Oversample the area distribution before committing the budget. A
    // blocked route at the hairline should not leave its share of the groom
    // empty, or give all that share to the first scalp sector.

    // Reconnect measured cap fragments too. Otherwise the regular emitter
    // can leave broken trace ends over the junction even after crown refill.
    const auto initial_curves = d.curves.size();
    const float roof_floor = center.z + .43f * radius;
    std::vector<Bank> repaired(initial_curves);
    parallel_ranges(initial_curves, o.thread_count, 64, [&](auto first, auto last) {
        for (auto i = first; i < last; ++i) {
            const auto &c = d.curves[i];
            const auto path = path_of(unsigned(i));
            if (c.stem_routed || c.braid_bundle >= 0 || c.updo_region == MTG_UPDO_CAP || path.size() < 4 ||
                path.back().sample.position.z < roof_floor || path.front().sample.position.z < roof_floor)
                continue;
            float extent = 0.f;
            bool raised = false;
            for (std::size_t j = 1; j < path.size(); ++j) {
                extent += length(path[j].sample.position - path[j-1].sample.position);
                raised |= path[j].sample.position.z > center.z + 1.16f * radius;
            }
            if (raised || extent >= 1.26f * radius)
                continue;
            auto &out = repaired[i].points;
            out.assign(path.begin(), path.end());
            bool connected = false;
            for (unsigned attempt = 0; attempt < 5 && out.size() > 3; ++attempt) {
                const auto seat = out.back();
                const auto p = seat.sample.position;
                const auto dir = unit(p - out[out.size() - 3].sample.position);
                if (downstream.graft(out, seat, dir, part(p) >= 0.f, seat.volume_depth, out.front().radius)) {
                    connected = true;
                    break;
                }
                out.pop_back();
            }
            if (!connected)
                out.clear();
        }
    });
    const auto candidates = count + count / 3u;
    std::vector<Bank> fibers(candidates + candidates / 4u);
    const auto &parting = a.parting;
    const auto &cap_bounds = a.scalp.bvh.nodes.front().bounds;
    const auto valley_samples = parting.split() && !f.has_updo_bun ? fibers.size() / 5u : 0u;
    parallel_ranges(fibers.size(), o.thread_count, 64, [&](auto first, auto last) {
        for (auto i = first; i < last; ++i) {
            auto &out = fibers[i];
            const auto key = std::uint32_t(i) * 17u;
            const auto k = std::lower_bound(patches.begin(), patches.end(),
                (double(i) + random(key + 1)) * total / double(fibers.size()),
                [](const Patch &p, double x) { return p.end < x; });
            auto face = std::min(k, patches.end() - 1)->face;
            auto t = cap.triangles[face];
            const float u = std::sqrt(random(key + 2)), v = random(key + 3);
            Vec3f bary{1.f - u, u * (1.f - v), u * v};
            auto pin = cap.vertices[t[0]] * bary.x + cap.vertices[t[1]] * bary.y + cap.vertices[t[2]] * bary.z;
            bool valley_seed = false;
            if (i < valley_samples) {
                // Give both banks follicles along the entire measured groove.
                // Area stratification alone leaves gaps between cap patches.
                const auto &knots = parting.knots;
                const float station = (float(i / 2) + random(key + 8)) / float((valley_samples + 1) / 2);
                const float x = std::lerp(knots.front().x, knots.back().x, station);
                const auto knot = parting.at(x);
                const float half_width = std::lerp(.35f, 3.8f, random(key + 9)) * mm;
                const float y = knot.y + (i % 2 ? 1.f : -1.f) * half_width;
                const auto hit = ray_cast(cap, a.scalp.bvh, {x, y, cap_bounds.max.z + mm}, {0.f, 0.f, -1.f},
                                          cap_bounds.max.z - cap_bounds.min.z + 2.f * mm);
                if (hit && support[hit->ref.face].covered && hairline(hit->position) &&
                    hit->position.z > knot.z - .25f * radius) {
                    face = hit->ref.face;
                    t = cap.triangles[face];
                    bary = hit->ref.barycentric;
                    pin = hit->position;
                    valley_seed = true;
                }
            }
            std::optional<ScalpPin> explicit_pin;
            if (a.scalp.is_explicit) {
                const auto normal = unit(cross(cap.vertices[t[1]] - cap.vertices[t[0]], cap.vertices[t[2]] - cap.vertices[t[0]]));
                const auto hit = project_explicit_scalp(a.scalp, pin, .12f * mm,
                    {a.scalp.face_binding[face].island, normal, .65f, .05f * mm});
                if (!hit)
                    continue;
                explicit_pin = hit->pin;
                face = hit->pin.triangle;
                pin = hit->position;
            }
            auto dir = unit(pin - center);
            const float side = std::copysign(1.f, part(pin));
            // A refill on a gathered cap terminates at the tie, not at a
            // dangling lock on the far side of the crown.
            auto shell = support[face].shell;
            if (shell.ref.face < 0)
                continue;
            const bool pulled = f.has_updo_bun && allows_ascending_tip(a, f, f.feature_by_face[shell.ref.face], pin);
            const bool part_bank = !pulled && bank_weight(pin) > .015f;
            const float phase = random(key + 4);
            const float depth = std::lerp(.20f, .65f, random(key + 5));
            const float root_radius = std::min(o.root_radius_mm, .40f) * mm * std::lerp(.82f, 1.12f, phase);
            const float tip_radius = std::min(root_radius, o.tip_radius_mm * mm);
            const float extension = .86f + .36f * random(key + 6);
            if (valley_seed) {
                // Start the transition at the measured shoulder and connect
                // it to a downstream lock while heading out of the part.
                for (float lane : {11.f, 16.f, 21.f}) {
                    const auto seam = parting.at(pin.x);
                    const auto from = Vec3f{pin.x, seam.y + side * lane * mm, seam.z + .24f * radius};
                    const auto lip = ray_cast(a.mesh, a.exterior_bvh, from, {0.f, 0.f, -1.f}, .49f * radius);
                    if (!lip || lip->normal.z < .33f || lip->position.z < pin.z - 5.f * mm)
                        continue;
                    const auto flow = f.flow[lip->ref.face].tangent_axis;
                    const auto lateral = Vec3f{0.f, side, 0.f};
                    const auto away = unit(lateral - lip->normal * dot(lateral, lip->normal));
                    const auto advance = unit(mix(away, flow, dot(away, flow) > .2f ? .48f : .0f));
                    const auto seat = DraftPoint{{lip->position + lip->normal * (.28f * mm), lip->normal, lip->ref},
                                                  root_radius, depth};
                    if (crosses_cavity(a, pin, seat.sample.position) ||
                        !downstream.graft(out.points, seat, advance, side > 0.f, depth, root_radius, false, true))
                        continue;
                    out.curve.feature = f.feature_by_face[lip->ref.face];
                    out.curve.source_component = a.faces[lip->ref.face].component;
                    break;
                }
            }
            const bool joined_lock = !out.points.empty();
            int unsupported_stations = 0;
            float previous_height = 0.f;
            Vec3f forward{};
            constexpr float step = .055f;
            for (int j = 1; !joined_lock && j <= int(extension / step); ++j) {
                const auto p = center + dir * radius;
                const auto &witness = f.flow[shell.ref.face];
                auto field = unit(witness.tangent_axis - dir * dot(witness.tangent_axis, dir));
                const auto down = Vec3f{0.f, 0.f, -1.f} + dir * dir.z;
                const auto part_weight = bank_weight(center + dir * length(pin - center));
                const auto slope = (a.parting.at(p.x + 4.f * mm).y - a.parting.at(p.x - 4.f * mm).y) / (8.f * mm);
                const Vec3f rail{-.16f - side * slope, side, 0.f};
                const auto away = unit(rail - dir * dot(rail, dir));
                const auto radial = unit(p - a.cranial.crown_center);
                const auto fan = unit(down * .7f + radial - dir * dot(radial, dir));
                if (length(field) < .5f)
                    field = fan;
                if (pulled) {
                    const auto delta = f.updo_gather - p;
                    const auto pull = delta - dir * dot(delta, dir);
                    if (length(pull) < .16f * radius)
                        break;
                    if (dot(field, pull) < 0.f)
                        field = field * -1.f;
                    field = unit(mix(field, unit(pull), .68f));
                } else {
                    const float bank = part_weight * (1.f - ease((float(j) - 2.f) / 9.f));
                    field = unit(mix(field, away, bank * .84f));
                }
                if (dot(field, forward) < -.14f)
                    field = unit(mix(forward, field, .30f));
                forward = unit(field * .44f + (forward - dir * dot(forward, dir)) * .56f);
                if (length(forward) < .5f)
                    break;
                dir = unit(dir + forward * step);
                const auto foot = scalp_at(dir);
                if (foot && within_part(foot->position) && part(foot->position) * side < 0.f)
                    break;  // Graft along the last supported bank station below.
                if (!foot) {
                    if (pulled)
                        break;
                    // Leave the cap at a measured temple or nape and let
                    // the undercoat drape into the lower lock. Near-edge
                    // follicles can use this same route from their own pin.
                    const bool launched = !out.points.empty();
                    const auto last = launched ? out.points.back().sample.position : pin;
                    const auto radial = unit(last - center);
                    const auto along = out.points.size() > 1 ?
                        unit(last - out.points[out.points.size() - 2].sample.position) : forward;
                    const auto fall = unit(mix(along, {0.f, 0.f, -1.f}, .34f));
                    auto p = last;
                    if (!launched) {
                        out.curve.feature = f.feature_by_face[shell.ref.face];
                        out.curve.source_component = a.faces[shell.ref.face].component;
                    }
                    const int steps = launched ? 5 : 7;
                    for (int k = 0; k < steps; ++k) {
                        const auto outward = radial * (!launched && k < 3 ? (.020f - .0045f * k) * radius : 0.f);
                        const auto q = p + fall * (.044f * radius) + outward;
                        if (!hairline(q) || crosses_cavity(a, p, q))
                            break;
                        const auto hit = nearest_exterior(a, q, .28f * radius, {radial, .20f});
                        if (hit && dot(q - hit->position, hit->normal) > 1.9f * mm)
                            break;
                        if (!hit && (k >= 5 || dot(shell.position - q, radial) < 0.f))
                            break;
                        if (!source_span_supported(a, p, q, 3.6f * mm))
                            break;
                        out.points.push_back({{q, radial, hit ? hit->ref : shell.ref}, root_radius, depth});
                        p = q;
                    }
                    break;
                }
                const auto &witness_at_foot = support[foot->ref.face];
                if (witness_at_foot.covered) {
                    shell = witness_at_foot.shell;
                    unsupported_stations = 0;
                } else if (!hairline(foot->position) || ++unsupported_stations > 5) {
                    break;
                }
                if (j < 3)
                    continue;
                // Cap both the part launch and its shoulder on the ray of
                // this station. A neighboring chart triangle can face a
                // higher tier and is unsuitable as a local ceiling.
                const auto local_wall = shell_at(dir, length(foot->position - center));
                if (!local_wall || local_wall->distance < .25f * mm)
                    break;
                shell = *local_wall;
                const float gap = local_wall->distance;
                const float arch = std::lerp(.042f, .097f, depth) * radius;
                float height = std::clamp(gap * .86f + .010f * radius, .013f * radius, 1.42f * arch);
                if (part_bank) {
                    const auto scene_mm = a.frame.scene_mm(1.f);
                    const float relief = std::cos(6.2831853f * (pin.x / (26.f * scene_mm) +
                                                               side * .13f + (phase - .5f) * .15f));
                    const float wavelength = std::lerp(42.f, 62.f, phase) * scene_mm;
                    const float u = std::clamp(float(j) * step * radius / wavelength, 0.f, 1.f);
                    const float shoulder = 4.f * u * (1.f - u);
                    // The broad crest has zero slope and curvature at the
                    // ends. Vary the shoulder with the sculpted tuft and layer.
                    const float arch_height = (9.7f + 1.45f * relief + 2.2f * (depth - .42f) +
                                               3.2f * shoulder * shoulder * shoulder) * scene_mm;
                    const float measured = std::min(gap + 1.3f * mm, arch_height + .12f * radius);
                    const float exposed = ease(float(j - 2) / 5.f) * bank_weight(pin);
                    float shoulder_height = measured;
                    const auto &parting = a.parting;
                    const auto crease = parting.at(foot->position.x);
                    const float cross_bank = parting.distance(foot->position);
                    if (dir.z > .48f && std::abs(cross_bank) < .45f * radius) {
                        // The first radial hit can be the inside wall of a
                        // swept bang. Survey the visible crown shoulder from
                        // above so its loft follows the measured roof.
                        auto from = foot->position;
                        from.z = std::max(from.z, crease.z) + .28f * radius;
                        const auto roof = ray_cast(a.mesh, a.exterior_bvh, from, {0.f, 0.f, -1.f}, .47f * radius);
                        if (roof && roof->normal.z > .30f && roof->position.z > foot->position.z &&
                            roof->position.z < crease.z + .16f * radius) {
                            const float target = (roof->position.z - foot->position.z) / dir.z + .38f * mm;
                            shoulder_height = std::max(shoulder_height, std::min(target, arch_height + .14f * radius));
                        }
                    }
                    height = std::lerp(arch_height, std::max(arch_height, shoulder_height), .92f * exposed);
                    height = std::lerp(height, std::max(height, gap * .91f),
                                       .67f * ease((float(j) - 5.f) / 9.f));
                }
                if (previous_height > 0.f)
                    height = std::lerp(previous_height, height, part_bank ? .56f : .26f);
                if (const auto lining = ray_cast(a.mesh, a.cavity_barrier_bvh, foot->position, dir, height))
                    height = std::max(.55f * lining->distance, lining->distance - .006f * radius);
                height = std::min(height, gap - .20f * mm);
                const auto x = foot->position + dir * height;
                if (!hairline(x) || !exterior_point_supported(a, x, mm, false) || (!out.points.empty() &&
                    (!scalp_approach_supported(a, out.points.back().sample.position, x) ||
                     !exterior_edit_supported(a, out.points.back().sample.position, x, mm, false))))
                    break;
                if (out.points.empty()) {
                    out.curve.feature = f.feature_by_face[shell.ref.face];
                    out.curve.source_component = a.faces[shell.ref.face].component;
                }
                out.points.push_back({{x, dir, shell.ref}, root_radius, depth});
                previous_height = height;
            }
            // Every refill follows a measured downstream guide when a
            // supported handoff exists. Search back through the last few cap
            // stations if the trim boundary arrived before the uncut lock.
            bool grafted = false;
            for (unsigned retry = 0; !pulled && out.points.size() >= 3 && retry < 4; ++retry) {
                const auto seat = out.points.back();
                const auto heading = unit(seat.sample.position - out.points[out.points.size() - 2].sample.position);
                if (downstream.graft(out.points, seat, heading, side > 0.f, depth, root_radius)) {
                    grafted = true;
                    break;
                }
                if ((seat.sample.position - center).z < .33f * radius)
                    break;
                out.points.pop_back();
            }
            if (!pulled && !grafted && !out.points.empty() &&
                out.points.back().sample.position.z > center.z + .35f * radius) {
                out.points.clear();
                continue;
            }
            if (out.points.size() < 4 || out.curve.feature < 0) {
                out.points.clear();
                continue;
            }
            for (int pass = 0; pass < 1; ++pass) {
                for (std::size_t j = 1; j + 1 < out.points.size(); ++j) {
                    const auto prev = out.points[j - 1].sample.position;
                    const auto next = out.points[j + 1].sample.position;
                    auto &p = out.points[j].sample.position;
                    const auto q = mix(p, mix(prev, next, .5f), .40f);
                    if (scalp_approach_supported(a, prev, q) && scalp_approach_supported(a, q, next) &&
                        exterior_edit_supported(a, prev, q, mm, false) && exterior_edit_supported(a, q, next, mm, false))
                        p = q;
                }
            }
            for (std::size_t j = 0; j < out.points.size(); ++j) {
                const float t = float(j) / float(out.points.size() - 1);
                out.points[j].radius = std::lerp(root_radius, tip_radius, ease((t - .38f) / .62f));
            }
            const auto &uv = a.scalp.vertex_uv;
            auto &c = out.curve;
            c.pin = explicit_pin ? *explicit_pin : ScalpPin{face, bary,
                {uv[t[0]].x * bary.x + uv[t[1]].x * bary.y + uv[t[2]].x * bary.z,
                 uv[t[0]].y * bary.x + uv[t[1]].y * bary.y + uv[t[2]].y * bary.z}};
            c.kind = CurveKind::crown_bridge;
            c.layer = depth < .36f ? MTG_LAYER_UNDERCOAT : MTG_LAYER_BODY;
            c.foreground_tier = MTG_TIER_BODY;
            if (f.has_updo_bun)
                c.updo_region = MTG_UPDO_CAP;
            c.density_key = phase;
            c.flyaway_key = random(key + 7);
            c.feather_tip = 1;
        }
    });
    for (std::size_t i = 0; i < repaired.size(); ++i) {
        auto &points = repaired[i].points;
        if (points.empty())
            continue;
        if (d.points.size() + points.size() > INT32_MAX)
            throw SolveError(MTG_LIMIT_EXCEEDED, "Crown continuation exceeds Blender's point domain");
        d.curves[i].points = {std::uint32_t(d.points.size()), std::uint32_t(points.size())};
        d.points.insert(d.points.end(), points.begin(), points.end());
    }
    std::vector<CurveId> guide_for_patch(cap.triangles.size(), invalid_id);
    CurveId slots = 0;
    const auto viable = std::count_if(fibers.begin(), fibers.end(), [](const Bank &b) { return !b.points.empty(); });
    std::size_t visited = 0, selected = 0;
    const auto limit = std::min(std::size_t(candidates), std::size_t(viable));
    for (auto &fiber : fibers) {
        if (fiber.points.empty())
            continue;
        if (++visited * limit / std::size_t(viable) == selected)
            continue;
        ++selected;
        auto c = fiber.curve;
        auto &slot = guide_for_patch[c.pin.triangle];
        if (slot < 0) {
            // Use independent masters for differently directed scalp patches.
            // A very small strand budget has fewer slots than scalp faces.
            if (std::uint32_t(slots) >= d.guide_curve_count)
                continue;
            slot = slots++;
        }
        c.guide_curve_index = slot;
        c.points = {std::uint32_t(d.points.size()), std::uint32_t(fiber.points.size())};
        d.points.insert(d.points.end(), fiber.points.begin(), fiber.points.end());
        d.curves.push_back(c);
        ++stats.crown_bridge_curve_count;
    }
}

namespace precision_detail {
bool crown_station(const SourceAnalysis &a, const DraftCurve &curve, Vec3f p) {
    const auto q = p - a.cranial.head_center;
    const auto r = a.cranial.skull_radius;
    return !curve.stem_routed && curve.braid_bundle < 0 && curve.updo_region != MTG_UPDO_COIL &&
        q.z > .39f * r && q.z < 1.40f * r && std::hypot(q.x, q.y) < 1.44f * r;
}

float turning(Vec3f p, Vec3f q) {
    const Vec3f cross{p.y * q.z - p.z * q.y, p.z * q.x - p.x * q.z, p.x * q.y - p.y * q.x};
    return std::atan2(length(cross), dot(p, q));
}

CrownReference measured_flow(const SourceAnalysis &source, const FlowAndFeatures &flow, const CrownFlow &crown,
                             const DraftCurve &curve, const PathSample &p, Vec3f along, Vec3f guide, float mm) {
    if (!crown_station(source, curve, p.position))
        return {};
    const auto face = p.support.face;
    const auto axis = face >= 0 ? flow.flow[face].tangent_axis : Vec3f{};
    const auto bank = source.parting.distance(p.position) >= 0.f;
    const auto key = cell_at(p.position, 5.f * mm, bank);
    const bool has_guide = length(guide) > .5f;
    const auto reference = has_guide ? guide : axis;
    Vec3f sum = reference + axis * (has_guide ? .12f : .38f);
    Vec3f normals = p.outward;
    // Probe the touching cell on each side of the sample in three axes.
    const auto gather = [&](CellKey cell) {
        const auto it = crown.find(cell);
        if (it == crown.end())
            return;
        const auto &w = it->second;
        const float distance = length(w.position - p.position);
        if (distance >= 5.f * mm || dot(w.normal, p.outward) < .61f ||
            dot(w.tangent, length(reference) > .5f ? reference : along) < .60f)
            return;
        const float weight = (1.f - distance / (5.f * mm)) * (w.lock == curve.lock_id ? 2.6f : 1.f);
        sum = sum + w.tangent * weight;
        normals = normals + w.normal * weight;
    };
    gather(key);
    gather({key.x - 1, key.y, key.z, key.bank});
    gather({key.x + 1, key.y, key.z, key.bank});
    gather({key.x, key.y - 1, key.z, key.bank});
    gather({key.x, key.y + 1, key.z, key.bank});
    gather({key.x, key.y, key.z - 1, key.bank});
    gather({key.x, key.y, key.z + 1, key.bank});
    const auto direction = length(sum) > .25f ? unit(sum) : Vec3f{};
    return dot(direction, along) > .30f ? CrownReference{0.f, direction, unit(normals)} : CrownReference{};
}



// Shorten a crown arch to a supported bridge, holding the root and the
// incoming and outgoing tangents at the edges of the repair.
bool reseat_crown_span(const SourceAnalysis &a, std::span<const DraftPoint> path, unsigned join,
                       float mm, std::vector<DraftPoint> &out, unsigned &new_join) {
    const auto position = [&](unsigned j) { return path[j].sample.position; };
    const auto gap = [&](Vec3f p) {
        if (!crown_sheet_zone(a, p))
            return 0.f;
        const auto wall = nearest_exterior(a, p, 31.f * mm);
        return wall ? crown_excess(a, p, dot(p - wall->position, wall->normal), mm) / mm : 0.f;
    };
    const auto unsupported = [&](Vec3f p, Vec3f q) {
        return std::max({gap(mix(p, q, .25f)), gap(mix(p, q, .5f)), gap(mix(p, q, .75f)), gap(q)});
    };
    const unsigned end = unsigned(path.size() - 1);
    unsigned first = end, last = 0;
    float peak = 0.f;
    for (unsigned j = 0; j < end; ++j) {
        const float air = unsupported(position(j), position(j + 1));
        if (air > 1.65f) {
            first = std::min(first, j);
            last = j + 1;
            peak = std::max(peak, air);
        }
    }
    if (peak < 2.2f || last == end)
        return false;
    ArcStations arc;
    arc.set(path);
    const float physical = curve_residual(path, join, mm);
    const auto center = a.cranial.head_center;
    for (unsigned padding : {0u, 1u, 2u, 3u, 5u}) {
        const unsigned left = first > padding ? first - padding : 0u;
        const unsigned right = std::min(end - 1, last + padding);
        const float old_arc = arc.distance[right] - arc.distance[left];
        if (old_arc > 155.f * mm || right <= join)
            continue;
        const auto p = position(left), q = position(right);
        const float reach = length(q - p);
        if (reach < 9.f * mm || reach > 95.f * mm)
            continue;
        const auto outgoing = unit(position(right + 1) - q);
        const auto incoming = left ? unit(p - position(left - 1)) : unit(mix(unit(position(1) - p), unit(q - p), .58f));
        const bool crosses_bank = crosses_part(a, p, q);
        const auto launch_direction = unit(q - p);
        const auto inward = unit(center - mix(p, q, .5f));
        const unsigned pieces = std::max(3u, unsigned(std::ceil(reach / (8.6f * mm))));
        if (left + pieces + path.size() - right > max_curve_controls)
            continue;
        const auto ratio = (arc.distance[join] - arc.distance[left]) / old_arc;
        const unsigned candidate_join = join <= left ? join :
            left + std::clamp(unsigned(std::round(pieces * ratio)), 2u, pieces - 1);
        if (candidate_join > max_gather_controls)
            continue;
        for (float tension : {.29f, .45f, .18f}) {
            const auto enter = left ? incoming : unit(mix(incoming, launch_direction, .35f));
            const auto c0 = p + enter * (reach * tension);
            const auto c1 = q - outgoing * (reach * tension);
            for (float inset : {0.f, 3.f, 6.f, 10.f, 15.f}) {
                out.assign(path.begin(), path.begin() + left + 1);
                auto previous = p;
                auto tangent = incoming;
                for (unsigned j = 1; j <= pieces; ++j) {
                    const float u = float(j) / pieces, v = 1.f - u;
                    auto sample = arc.sample_at(path, std::lerp(arc.distance[left], arc.distance[right], u));
                    const float profile = 4.f * u * v;
                    sample.sample.position = p * (v * v * v) + c0 * (3.f * v * v * u) +
                        c1 * (3.f * v * u * u) + q * (u * u * u) + inward * (inset * mm * profile * profile);
                    const auto x = sample.sample.position;
                    const auto step = x - previous;
                    const float width = length(step) / mm;
                    if (width < (left + j > candidate_join ? 2.01f : .12f) || width > 25.98f ||
                        (left + j > 1 && turning(tangent, step) > .725f) ||
                        unsupported(previous, x) > 1.35f || (!crosses_bank && crosses_part(a, previous, x)) ||
                        crosses_cavity(a, previous, x) || open_head_edit_blocked(a, x))
                        break;
                    out.push_back(sample);
                    previous = x;
                    tangent = step;
                }
                if (out.size() != left + pieces + 1 || turning(tangent, outgoing) > .725f)
                    continue;
                out.insert(out.end(), path.begin() + right + 1, path.end());
                if (curve_residual(out, candidate_join, mm, false) <= 1.f &&
                    curve_residual(out, candidate_join, mm) <= std::max(1.f, physical) + .025f) {
                    new_join = candidate_join;
                    return true;
                }
            }
        }
    }
    return false;
}

// A supported return can keep all of its bend. Use the measured departure
// from the shell as the contact allowance, including authored layer depth.
void return_support_reaches(const SourceAnalysis &a, std::span<const DraftPoint> path, unsigned join,
                            float mm, std::span<float> reaches) {
    std::fill(reaches.begin(), reaches.end(), 0.f);
    const auto pos = [&](unsigned j) { return path[j].sample.position; };
    compact_returns(unsigned(path.size()), join, mm, pos, [&](unsigned left, unsigned right, float, float) {
        for (unsigned j = left; j <= right; ++j) {
            if (reaches[j] != 0.f)
                continue;
            const auto seat = nearest_exterior(a, pos(j), 12.f * mm);
            reaches[j] = seat ? std::max(1.8f * mm, seat->distance + .55f * mm) : INFINITY;
        }
    });
}

struct UnsupportedReturn {
    unsigned first{}, last{};
};

UnsupportedReturn unsupported_return(const SourceAnalysis &a, std::span<const DraftPoint> path,
                                     std::span<const DraftPoint> authored, unsigned join, float mm) {
    UnsupportedReturn result;
    float score = 0.f;
    const auto pos = [&](unsigned j) { return path[j].sample.position; };
    std::array<float, max_curve_controls> gaps{}, losses{};
    gaps.fill(-1.f);
    compact_returns(unsigned(path.size()), join, mm, pos, [&](unsigned left, unsigned right, float sweep, float closure) {
        const float priority = sweep * (1.f - closure);
        if (sweep < 3.20f || priority <= score)
            return;
        unsigned missed = 0, lost = 0;
        bool detached = false;
        for (unsigned j = left + 1; j <= right; ++j) {
            if (gaps[j] < 0.f) {
                const auto midpoint = mix(pos(j - 1), pos(j), .5f);
                const auto u = std::midpoint(path[j - 1].stream_u, path[j].stream_u);
                const auto anchor = at_stream(authored, u).sample;
                const auto component = anchor.support.face >= 0 ? a.faces[anchor.support.face].component : invalid_id;
                const SurfaceFilter filter{{}, -1.f, component};
                const auto seat = nearest_exterior(a, anchor.position, 7.f * mm, filter);
                const auto hit = nearest_exterior(a, midpoint, 7.f * mm, filter);
                gaps[j] = hit ? hit->distance : 7.f * mm;
                losses[j] = seat ? gaps[j] - seat->distance : 0.f;
            }
            missed += gaps[j] > 2.5f * mm;
            detached |= gaps[j] > 4.2f * mm;
            lost += gaps[j] > 1.8f * mm && losses[j] > .65f * mm;
        }
        if (lost >= 2 || (missed >= 2 && (detached || 2 * missed >= right - left))) {
            result = {left, right};
            score = priority;
        }
    });
    return result;
}

// Refit the unsupported detour in place. Keep the measured exit and both
// untouched shoulders, or move the gather onto the new bridge when the
// detour begins at the launch. Every replacement edge must have a witness.
bool reseat_unsupported_return(const SourceAnalysis &a, std::span<const DraftPoint> path,
                              std::span<const DraftPoint> authored, unsigned join, float mm,
                              std::vector<DraftPoint> &out, unsigned &new_join) {
    if (path.size() <= join + 5 || path.size() > max_curve_controls)
        return false;
    const auto turn = unsupported_return(a, path, authored, join, mm);
    if (!turn.last)
        return false;
    ArcStations arc;
    arc.set(path);
    const auto pos = [&](unsigned j) { return path[j].sample.position; };
    const unsigned end = unsigned(path.size() - 1);
    for (unsigned pad = 0; pad <= 6; ++pad) {
        const unsigned left = turn.first - std::min(turn.first, pad);
        for (unsigned right = turn.last; right <= std::min(end, turn.last + 6); ++right) {
            const auto p = pos(left), q = pos(right);
            const float span = length(q - p);
            if (span < 5.f * mm || span > .76f * (arc.distance[right] - arc.distance[left]))
                continue;
            const auto axis = unit(q - p);
            const auto enter = left ? unit(p - pos(left - 1)) : axis;
            const auto exit = right < end ? unit(pos(right + 1) - q) : axis;
            const unsigned base = std::max(3u, unsigned(std::ceil(span / (7.f * mm))));
            for (unsigned pieces : {base, base + 2, base + 4}) {
                if (left + pieces + path.size() - right > max_curve_controls)
                    continue;
                for (float handle : {.38f, .23f, .54f, .70f}) {
                    const auto c0 = p + enter * (span * handle), c1 = q - exit * (span * handle);
                    out.assign(path.begin(), path.begin() + left + 1);
                    unsigned departure = left < join ? std::max(2u, left + 1) : join;
                    auto prior = p;
                    for (unsigned j = 1; j <= pieces; ++j) {
                        const float t = float(j) / pieces, u = 1.f - t;
                        const auto pt = j == pieces ? q : p * (u * u * u) + c0 * (3.f * u * u * t) +
                            c1 * (3.f * u * t * t) + q * (t * t * t);
                        const auto surface = nearest_exterior(a, pt, 3.25f * mm);
                        if (left < join && left + j > departure && left + j <= std::min(join, max_gather_controls) &&
                            (!surface || !source_span_supported(a, prior, pt, 3.25f * mm)))
                            departure = left + j;
                        const bool shell = left + j > departure;
                        if (crosses_part(a, prior, pt) || crosses_cavity(a, prior, pt) ||
                            open_head_edit_blocked(a, pt) ||
                            (shell ? !surface || !source_span_supported(a, prior, pt, 3.25f * mm) : !scalp_approach_supported(a, prior, pt)))
                            break;
                        auto point = j == pieces ? path[right] :
                            arc.sample_at(path, std::lerp(arc.distance[left], arc.distance[right], t));
                        point.sample.position = pt;
                        if (j < pieces && shell) {
                            point.sample.outward = surface->normal;
                            point.sample.support = surface->ref;
                        }
                        out.push_back(point);
                        prior = pt;
                    }
                    if (out.size() != left + pieces + 1 || departure >= left + pieces)
                        continue;
                    out.insert(out.end(), path.begin() + right + 1, path.end());
                    if (curve_residual(out, departure, mm, false) <= 1.f) {
                        new_join = departure;
                        return true;
                    }
                }
            }
        }
        if (left == 0)
            break;
    }
    return false;
}

bool trim_free_tip(std::span<const DraftPoint> path, const ArcStations &arc, unsigned join, float end,
                   float mm, std::vector<DraftPoint> &out, bool compact) {
    const auto split = std::upper_bound(arc.distance.begin(), arc.distance.end(), end);
    const auto count = std::size_t(split - arc.distance.begin());
    if (count <= join + (compact ? 1u : 2u) || end >= arc.distance.back())
        return false;
    out.assign(path.begin(), path.begin() + count);
    const auto tip = arc.sample_at(path, end);
    if (length(tip.sample.position - out.back().sample.position) >= 2.02f * mm)
        out.push_back(tip);
    const float taper = std::min(22.f * mm, .18f * (end - arc.distance[join]));
    out.back().radius = path.back().radius;
    for (auto i = out.size() - 2; i > join && end - arc.distance[i] < taper; --i)
        out[i].radius = std::lerp(path.back().radius, out[i].radius, ease((end - arc.distance[i]) / taper));
    out.back().stream_u = 1.f;
    return true;
}

// A tight terminal return can leave no room to round the bend
// while retaining its original endpoint. End the free fiber at the fold.
bool release_folded_tip(const SourceAnalysis &a, std::span<const DraftPoint> path, unsigned join,
                        float mm, std::vector<DraftPoint> &out) {
    if (join == 0 || curve_residual(path, join, mm, false) <= 1.f)
        return false;
    ArcStations arc;
    arc.set(path);
    for (unsigned j = join; j + 1 < path.size(); ++j) {
        const auto p = path[j].sample.position;
        const auto incoming = unit(p - path[j - 1].sample.position);
        const auto outgoing = unit(path[j + 1].sample.position - p);
        if (turning(incoming, outgoing) <= .734f)
            continue;
        if (arc.distance.back() - arc.distance[j] > 18.f * mm)
            return false;
        out.assign(path.begin(), path.begin() + j + 1);
        if (j == join) {
            // Retain a real exterior chord after the pinned gather.
            auto tip = path[j + 1];
            const auto measured = tip.sample.position;
            const bool crosses_liner = crosses_cavity(a, p, measured);
            const float chord = std::clamp(length(measured - p), 2.025f * mm, 6.f * mm);
            for (float toward : {.65f, .79f, .51f, .34f}) {
                const auto step = unit(mix(incoming, outgoing, toward)) * chord;
                tip.sample.position = p + step;
                const auto wall = nearest_exterior(a, tip.sample.position, 3.4f * mm);
                // The last gather point can lie on an interior liner.
                // Preserve a short measured exit on that liner when the
                // exterior-only tree cannot witness the sub-mm adjustment.
                const bool supported = wall ?
                    dot(tip.sample.position - wall->position, wall->normal) <= 1.05f * mm :
                    length(tip.sample.position - measured) <= 1.02f * mm;
                if (!supported || turning(incoming, step) > .725f ||
                    (!crosses_liner && crosses_cavity(a, p, tip.sample.position)) ||
                    open_head_edit_blocked(a, tip.sample.position))
                    continue;
                out.push_back(tip);
                if (curve_residual(out, join, mm, false) <= 1.f)
                    break;
                out.pop_back();
            }
            if (out.size() == j + 1)
                return false;
        }
        out.back().radius = path.back().radius;
        out.back().stream_u = 1.f;
        return curve_residual(out, join, mm, false) <= 1.f;
    }
    return false;
}

// End a strand at its last supported hem before it picks up another tier.
// An enclosing tube can back a strand even deep below its visible surface.
bool release_unsupported_tail(const SourceAnalysis &a, std::span<const DraftPoint> path, unsigned join,
                              float mm, std::vector<DraftPoint> &out) {
    const auto foot = a.cranial.head_center.z - .82f * a.cranial.skull_radius;
    if (path.size() < join + 5 || path.back().sample.position.z > foot)
        return false;
    ArcStations arc;
    arc.set(path);
    const float end = arc.distance.back();
    const float start = std::max(end - 122.f * mm, std::lerp(arc.distance[join], end, .67f));
    float lost_at = end;
    const auto probes = unsigned(std::ceil((end - start) / (3.f * mm)));
    for (unsigned i = 0; i <= probes; ++i) {
        const float s = std::lerp(start, end, float(i) / std::max(1u, probes));
        const auto q = arc.sample_at(path, s).sample.position;
        const auto wall = nearest_exterior(a, q, 22.f * mm);
        const bool live = q.z > foot || (wall && (wall->distance <= 2.7f * mm ||
            (dot(q - wall->position, wall->normal) < .25f * mm && distal_tube_contains(a, q, *wall, 22.f * mm))));
        if (live)
            lost_at = end;
        else if (lost_at == end)
            lost_at = s;
    }
    // Only release an unsupported terminal run. A later supported section
    // is a continuation, even when the handoff crosses a thin surface gap.
    return end - lost_at >= 12.f * mm && trim_free_tip(path, arc, join, lost_at - 3.f * mm, mm, out);
}

// A near-antiparallel pair of overlapping edges indicates a return onto
// the same lock. Compare segments, since sparse fitted controls can straddle
// an entire contact even when no pair of control positions is close.
unsigned distal_retrace_cap(const SourceAnalysis &a, std::span<const DraftPoint> path, unsigned join, float mm) {
    const unsigned end = unsigned(path.size() - 1);
    for (unsigned j = join + 4; j < end; ++j) {
        const auto &p = path[j].sample;
        const auto &q = path[j + 1].sample;
        if (!distal_lock_zone(a, p.position))
            continue;
        const auto dir = unit(q.position - p.position);
        float walked = length(p.position - path[j - 1].sample.position);
        for (unsigned k = j - 2; k > join && walked < 78.f * mm; --k) {
            const auto &before = path[k].sample;
            const auto &after = path[k + 1].sample;
            const auto edge = after.position - before.position;
            const auto along = unit(edge);
            walked += length(edge);
            if (walked < 9.f * mm || dot(along, dir) > -.81f)
                continue;
            for (float t : {.10f, .32f, .55f, .78f, .94f}) {
                const auto witness = mix(p.position, q.position, t);
                const float u = dot(witness - before.position, along) / std::max(1e-10f, length(edge));
                if (u < 0.f || u > 1.f || length(witness - mix(before.position, after.position, u)) > 5.f * mm)
                    continue;
                // Overlapping limbs of a routed fiber can have different
                // support ids at a welded contact. The reversal and overlap
                // in 3D are the witness, even after the fit changes stations.
                // Keep the distal extremum on the incoming axis. If the
                // match is at a single turn without a return arm, leave it.
                unsigned cap = k + 1;
                for (unsigned i = k + 2; i <= j; ++i)
                    if (dot(path[i].sample.position - path[cap].sample.position, along) > 0.f)
                        cap = i;
                if (cap > k + 1 && cap < j)
                    return cap;
            }
        }
    }
    return end;
}

// A low return may be the exposed end of a lock. Test the whole removed
// arm, since a fixed number of controls depends on the fit's sampling.
bool supported_distal_hook(const SourceAnalysis &a, std::span<const DraftPoint> path,
                           const ArcStations &arc, unsigned join, unsigned cut, float mm) {
    if (a.scalp.is_explicit || cut <= join || cut + 1 >= path.size())
        return false;
    const float r = a.cranial.skull_radius;
    const float floor = a.cranial.head_center.z - 1.65f * r;
    const auto pos = [&](unsigned i) { return path[i].sample.position; };
    if (pos(cut).z > floor || arc.distance.back() - arc.distance[cut] < 7.f * mm)
        return false;
    const auto base = arc.sample_at(path, std::max(arc.distance[join], arc.distance[cut] - 15.f * mm)).sample.position;
    const auto incoming = unit(pos(cut) - base);
    float low = pos(cut).z, rise = 0.f, separation = 0.f;
    for (unsigned j = cut + 1; j < path.size(); ++j) {
        const auto p = pos(j);
        if (p.z > floor || (p.y - a.cranial.head_center.y) * (pos(cut).y - a.cranial.head_center.y) <= 0.f)
            return false;
        low = std::min(low, p.z);
        rise = std::max(rise, p.z - low);
        separation = std::max(separation, length(cross(incoming, p - pos(cut))));
    }
    if (rise < 2.4f * mm || separation < 6.f * mm)
        return false;
    const float reach = 4.5f * mm;
    const auto anchor = nearest_exterior(a, pos(cut), reach);
    if (!anchor)
        return false;
    auto component = a.faces[anchor->ref.face].component;
    for (unsigned j = cut + 1; j < path.size(); ++j) {
        const auto from = pos(j - 1), to = pos(j);
        if (crosses_cavity(a, from, to) || crosses_part(a, from, to) || open_head_edit_blocked(a, to))
            return false;
        if (source_span_supported(a, from, to, reach, component) &&
            nearest_exterior(a, to, reach, {{}, -1.f, component}))
            continue;
        const auto next = nearest_exterior(a, to, reach);
        if (!next)
            return false;
        const auto next_component = a.faces[next->ref.face].component;
        if (next_component == component)
            return false;
        // A seam can change component only where both source witnesses
        // overlap. This keeps a disconnected or airborne return ineligible.
        const auto cross_station = mix(from, to, .5f);
        if (!source_span_supported(a, from, cross_station, reach, component) ||
            !source_span_supported(a, cross_station, to, reach, next_component) ||
            !nearest_exterior(a, cross_station, reach, {{}, -1.f, component}) ||
            !nearest_exterior(a, cross_station, reach, {{}, -1.f, next_component}))
            return false;
        component = next_component;
    }
    return true;
}

// Find a coherent spatial return. Opposite bends of an S cancel in the
// rotation vector; projecting into any fixed view would conflate the two.
bool open_compact_crown_return(const SourceAnalysis &a, const DraftCurve &curve,
                               std::span<const DraftPoint> path, const ArcStations &arc,
                               unsigned join, float mm, std::vector<DraftPoint> &out) {
    if (length(curve.plume_width_axis) > .5f || curve.braid_bundle >= 0 ||
        curve.updo_region == MTG_UPDO_COIL || path.size() < join + 4)
        return false;
    const float r = a.cranial.skull_radius;
    if (arc.distance.back() - arc.distance[join] > .70f * r || arc.distance.back() > 1.12f * r)
        return false;
    const auto pos = [&](unsigned j) { return path[j].sample.position; };
    unsigned apex = join;
    for (unsigned j = join + 1; j < path.size(); ++j)
        if (pos(j).z > pos(apex).z)
            apex = j;
    const auto tail = unsigned(path.size() - 1);
    const auto roof = a.scalp.bvh.nodes.front().bounds.max.z;
    // The gather can end high on the rising side. Use the whole rooted
    // approach to identify the arch and require the tip to land back at its base.
    if (apex <= join || apex + 1 >= tail || pos(apex).z < roof + .075f * r ||
        pos(apex).z - pos(join).z < .027f * r || pos(apex).z - pos(0).z < .115f * r ||
        pos(apex).z - pos(tail).z < .126f * r || pos(tail).z > pos(0).z + .045f * r ||
        length(pos(tail) - pos(0)) > .255f * r || unit(pos(tail) - pos(tail - 1)).z > -.45f)
        return false;
    const float cap = std::lerp(arc.distance[apex], arc.distance[apex + 1],
                                std::lerp(.20f, .50f, curve.flyaway_key));
    return trim_free_tip(path, arc, join, cap, mm, out, true);
}

float closed_return_station(const SourceAnalysis &a, std::span<const DraftPoint> path,
                            const ArcStations &arc, unsigned join, bool raised, float mm, float phase) {
    const float end = arc.distance.back();
    const auto pos = [&](unsigned j) { return path[j].sample.position; };
    std::array<Vec3f, max_curve_controls> tangents{}, rotation{};
    for (unsigned j = join; j + 1 < path.size(); ++j) {
        tangents[j] = unit(pos(j + 1) - pos(j));
        if (j > join) {
            const auto before = tangents[j - 1], after = tangents[j];
            const Vec3f axis{before.y * after.z - before.z * after.y, before.z * after.x - before.x * after.z,
                             before.x * after.y - before.y * after.x};
            rotation[j] = unit(axis) * turning(before, after);
        }
    }
    const float r = a.cranial.skull_radius;
    const float foot = a.cranial.head_center.z - 1.80f * r;
    float cap = end;
    if (end - arc.distance[join] < 1.15f * r) {
        unsigned apex = join;
        for (unsigned j = join + 1; j < path.size(); ++j)
            if (pos(j).z > pos(apex).z)
                apex = j;
        const auto peak = pos(apex);
        const float rise = peak.z - pos(join).z;
        const auto scalp_top = a.scalp.bvh.nodes.front().bounds.max.z;
        if (apex > join && rise > .035f * r && rise < .37f * r &&
            peak.z > scalp_top + (raised ? .055f : .105f) * r) {
            for (unsigned j = apex + 2; j < path.size(); ++j) {
                if (peak.z - pos(j).z < .031f * r)
                    continue;
                for (unsigned k = join; k < apex; ++k) {
                    const auto walked = arc.distance[j] - arc.distance[k];
                    if (walked > 8.f * mm && walked < .73f * r &&
                        length(pos(j) - pos(k)) < .34f * walked && dot(tangents[k], tangents[j - 1]) < -.38f) {
                        const float cap_station = std::lerp(arc.distance[apex], arc.distance[j],
                                                           std::lerp(.12f, .36f, phase));
                        return cap_station;
                    }
                }
            }
        }
    }
    if (!raised) {
        unsigned low = join;
        for (unsigned j = join + 1; j < path.size(); ++j) {
            if (pos(j).z <= pos(low).z) {
                low = j;
                continue;
            }
            const bool outer = std::abs(pos(j).y - a.cranial.head_center.y) > 1.33f * r;
            if (pos(j).z > foot || pos(j).z - pos(low).z < (outer ? .18f : .26f) * r || low < join + 3)
                continue;
            for (unsigned k = low - 1; k > join && arc.distance[j] - arc.distance[k] < 3.30f * r; --k) {
                const float walked = arc.distance[j] - arc.distance[k];
                if (walked < 1.03f * r || pos(k).z - pos(low).z < .29f * r ||
                    length(pos(j) - pos(k)) > std::min(.66f * r, .43f * walked) ||
                    dot(tangents[k], tangents[j - 1]) > .18f)
                    continue;
                cap = std::lerp(arc.distance[low], arc.distance[j], std::lerp(.14f, .46f, phase));
                break;
            }
            if (cap < end)
                break;
        }
    }
    for (unsigned j = join + 4; j < path.size() && arc.distance[j] < cap; ++j) {
        if (!raised && pos(j).z > a.cranial.head_center.z - .64f * r)
            continue;
        Vec3f total{};
        for (unsigned k = j - 1; k > join; --k) {
            total = total + rotation[k];
            const float walked = arc.distance[j] - arc.distance[k - 1];
            if (walked > (raised ? 82.f * mm : 3.8f * r))
                break;
            if (walked < 20.f * mm)
                continue;
            const auto span = pos(j) - pos(k - 1);
            const float bend = length(total);
            if (bend >= 3.98f && length(span) <= .43f * walked) {
                const float far = walked > 1.25f * r ? .76f : .84f;
                return std::lerp(arc.distance[k - 1], arc.distance[j], std::lerp(far - .15f, far, phase));
            }
            const auto lateral = std::min(std::abs(pos(j).y - a.cranial.head_center.y),
                                          std::abs(pos(k - 1).y - a.cranial.head_center.y));
            if (raised || pos(j).z > foot || lateral < 1.13f * r || walked < 1.12f * r || bend < 3.18f ||
                length(span) > .53f * walked || dot(span, tangents[k - 1]) > .21f * walked)
                continue;
            float unsigned_bend = 0.f;
            for (auto turn = k; turn < j; ++turn)
                unsigned_bend += length(rotation[turn]);
            if (bend >= .81f * unsigned_bend)
                return std::lerp(arc.distance[k - 1], arc.distance[j], std::lerp(.72f, .87f, phase));
        }
    }
    return cap;
}

// Release narrow overlapping groups at nearby arc stations and converge the
// cross-section toward their lane guide. All edited chords must remain in
// the source lock and satisfy the same physical envelope as the fitted fiber.
bool feather_terminal(const SourceAnalysis &a, const DraftCurve &curve, std::span<const DraftPoint> path,
                      std::span<const DraftPoint> guide, unsigned join, float mm, bool has_plait,
                      bool paired_tails, std::vector<DraftPoint> &out, bool preserve_hooks) {
    const auto head = a.cranial.head_center;
    const float radius = a.cranial.skull_radius;
    const auto tip = path.back().sample.position;
    if (curve.kind == CurveKind::macro_guide || guide.size() < 4 || tip.z > head.z - 1.10f * radius)
        return false;
    ArcStations arc;
    arc.set(path);
    const float full = arc.distance.back(), exterior = full - arc.distance[join];
    if (exterior < 72.f * mm)
        return false;
    // The tuft of a plait loses the regular lobe structure measured at its
    // mount. Keep that identification through the end of the hanging bundle.
    const auto relative = tip - head;
    const bool plait = has_plait && relative.z < -1.53f * radius &&
        std::abs(relative.y) > 1.03f * radius && relative.x < .40f * radius;
    const float lay = std::clamp(.78f * curve.flyaway_key + .22f * curve.density_key, 0.f, 1.f);
    const float capacity = std::min(.12f * exterior, (plait ? 27.f : 16.f) * mm);
    float end = full - capacity * ease((lay - .16f) / .84f);
    if (paired_tails && exterior > 3.8f * radius) {
        const auto at = [&](float station) { return arc.sample_at(path, station).sample.position; };
        const auto direction = [&](float station) {
            return unit(at(std::min(full, station + 8.f * mm)) -
                        at(std::max(arc.distance[join], station - 8.f * mm)));
        };
        const float floor = head.z + .69f * (a.exterior_bvh.nodes.front().bounds.min.z - head.z);
        float descent = 0.f;
        float drop_start = full;
        for (float station = arc.distance[join] + 9.f * mm; station + 8.f * mm < full; station += 5.f * mm) {
            const auto p = at(station);
            const auto heading = direction(station);
            const float side = p.y - head.y;
            if (p.z > floor)
                continue;
            if (heading.z < -.53f && std::abs(side) > 1.06f * radius) {
                if (descent == 0.f)
                    drop_start = station;
                descent = std::min(70.f * mm, descent + 5.f * mm);
                continue;
            }
            if (descent < 30.f * mm || heading.z < -.35f || heading.y * side >= -.22f * std::abs(side)) {
                descent = std::max(0.f, descent - 3.f * mm);
                continue;
            }
            // Find where the falling shaft turns inward. End on the first J
            // sweep before a sculpted cap can flip up or roll across the tail.
            float far = std::min(full, station + 38.f * mm);
            for (float t = station + 5.f * mm; t < far; t += 4.f * mm) {
                const auto forward = direction(t);
                if (forward.z > .18f || dot(forward, heading) < .66f || forward.y * side >= 0.f) {
                    far = t;
                    break;
                }
            }
            const float near = std::max(drop_start, station - 41.f * mm);
            end = std::min(end, std::lerp(near, far, std::pow(1.f - lay, .68f)));
            break;
        }
        // A few lanes take a second dive toward the open midline after the
        // primary sweep. Their broken descent can evade the shaft run above.
        const auto released_tip = at(end);
        const float tip_side = released_tip.y - head.y;
        if (released_tip.z < floor && std::abs(tip_side) < 1.04f * radius && direction(end).z < -.54f) {
            const float search_start = std::max(arc.distance[join] + 10.f * mm, end - 1.60f * radius);
            for (float station = end - .32f * radius; station > search_start; station -= 4.f * mm) {
                const auto p = at(station);
                const float side = p.y - head.y;
                if (p.z > floor || p.z - released_tip.z < .27f * radius || side * tip_side <= 0.f ||
                    std::abs(side) < 1.04f * radius || std::abs(side) > 1.85f * radius)
                    continue;
                const auto heading = direction(station);
                if (heading.z > -.33f && heading.y * side < -.57f * std::abs(side)) {
                    end = std::min(end, station + std::lerp(2.f, 8.f, lay) * mm);
                    break;
                }
            }
        }
        // The paired-tail cut is a silhouette heuristic. A supported upward
        // turn must keep its full run after the ordinary retrace tests.
        const auto cut = unsigned(std::upper_bound(arc.distance.begin(), arc.distance.end(), end) -
                                  arc.distance.begin() - 1);
        if (preserve_hooks && supported_distal_hook(a, path, arc, join, cut, mm) &&
            distal_retrace_cap(a, path, join, mm) + 1 == path.size())
            return false;
        if (end >= full - 2.f * mm || !trim_free_tip(path, arc, join, end, mm, out))
            return false;
        // Keep the lane spacing of the J. Feathering the free length and
        // radius lets sub-locks taper without squeezing them into one tip.
        for (unsigned j = join + 1; j + 1 < out.size(); ++j) {
            const float taper = ease((end - arc.distance[j]) / (51.f * mm));
            out[j].radius = std::lerp(path.back().radius, out[j].radius, taper);
        }
        return true;
    }
    if (plait && exterior > 95.f * mm) {
        const auto at = [&](float s) { return arc.sample_at(path, s).sample.position; };
        for (float s = std::max(arc.distance[join] + 29.f * mm, full - 88.f * mm); s + 18.f * mm < full; s += 5.f * mm) {
            if ((at(s).z - head.z) > -1.63f * radius)
                continue;
            const auto incoming = unit(at(s) - at(s - 20.f * mm));
            const auto outgoing = unit(at(s + 18.f * mm) - at(s));
            if (dot(incoming, outgoing) < .48f && outgoing.z > -.48f) {
                end = std::min(end, s + std::lerp(21.f, -3.f, lay) * mm);
                break;
            }
        }
    }
    if (end < full - 2.f * mm) {
        if (!trim_free_tip(path, arc, join, end, mm, out))
            return false;
    } else {
        out.assign(path.begin(), path.end());
    }
    if (plait) {
        const float taper = 33.f * mm;
        const float tip_radius = path.back().radius;
        for (unsigned j = join + 1; j + 1 < out.size(); ++j) {
            const float edge = ease((end - arc.distance[j]) / taper);
            out[j].radius = std::lerp(tip_radius, out[j].radius, std::lerp(.12f, 1.f, edge));
        }
    }
    const float original = curve_residual(out, join, mm);
    const float shoulder = std::min((plait ? 42.f : 61.f) * mm, .37f * exterior);
    auto result = out;
    bool edited = plait || out.size() != path.size() ||
        length(out.back().sample.position - tip) > .05f * mm;
    for (unsigned j = join + 1; j < out.size(); ++j) {
        const float u = j + 1 == out.size() ? 1.f : ease((arc.distance[j] - (end - shoulder)) / shoulder);
        if (u <= 0.f)
            continue;
        const auto p = out[j].sample.position;
        const auto axis = unit(p - out[j - 1].sample.position);
        float best = 8.5f * mm;
        Vec3f target = p;
        for (unsigned k = 1; k < guide.size(); ++k) {
            const auto base = guide[k - 1].sample.position;
            const auto edge = guide[k].sample.position - base;
            const float h = length(edge);
            if (h <= 0.f || dot(axis, edge) < .80f * h)
                continue;
            const float t = dot(p - base, edge) / (h * h);
            if (t < 0.f || t > 1.f)
                continue;
            const auto point = base + edge * t;
            const float error = length(point - p);
            if (error < best) {
                best = error;
                target = point;
            }
        }
        if (best >= 8.5f * mm)
            continue;
        const auto delta = target - p;
        const auto transverse = delta - axis * dot(axis, delta);
        const auto q = p + transverse * (u * std::lerp(.44f, .76f, curve.density_key));
        if (length(q - p) < .07f * mm || !exterior_edit_supported(a, result[j - 1].sample.position, q, mm) ||
            (j + 1 < out.size() && !exterior_edit_supported(a, q, out[j + 1].sample.position, mm)))
            continue;
        result[j].sample.position = q;
    }
    if (curve_residual(result, join, mm, false) <= 1.f &&
        curve_residual(result, join, mm) <= original + .015f) {
        edited |= length(result.back().sample.position - tip) > .05f * mm;
        out.swap(result);
    }
    return edited;
}

bool continue_distal_tip(const SourceAnalysis &a, const FlowAndFeatures &flow, const DraftCurve &curve,
                         std::span<const DraftPoint> path, unsigned join, float mm, std::vector<DraftPoint> &out) {
    const auto tip = path.back().sample.position;
    const auto q = tip - a.cranial.head_center;
    const auto r = a.cranial.skull_radius;
    if (path.size() < join + 6 || path.size() + 2 > max_curve_controls || q.z > -2.1f * r ||
        curve.kind == CurveKind::macro_guide || curve.flyaway_key < .16f)
        return false;
    out.assign(path.begin(), path.end());
    const float original = curve_residual(path, join, mm);
    const auto terminal_radius = out.back().radius;
    const unsigned steps = unsigned(std::lerp(5.f, 12.f, curve.flyaway_key));
    for (unsigned step = 0; step < steps && out.size() < max_curve_controls; ++step) {
        auto last = out.back();
        const auto p = last.sample.position;
        const auto incoming = unit(p - out[out.size() - 2].sample.position);
        const auto side = last.sample.outward;
        const auto wall = nearest_exterior(a, p, 7.f * mm, {side, .12f});
        if (!wall)
            break;
        const float depth = std::clamp(dot(p - wall->position, wall->normal), -4.8f * mm, .60f * mm);
        const auto tangent = unit(incoming - wall->normal * dot(incoming, wall->normal));
        auto axis = flow.flow[wall->ref.face].tangent_axis;
        if (dot(axis, tangent) < 0.f)
            axis = axis * -1.f;
        const auto heading = dot(axis, tangent) > .54f ? unit(mix(tangent, axis, .25f)) : tangent;
        if (dot(heading, incoming) < .71f)
            break;
        std::optional<DraftPoint> continuation;
        for (const float pitch : {6.7f, 4.6f}) {
            const auto query = p + heading * (pitch * mm);
            const auto next = nearest_exterior(a, query - wall->normal * depth, 3.3f * mm, {wall->normal, .24f});
            if (!next)
                continue;
            const auto target = next->position + next->normal * depth;
            const auto edge = target - p;
            const auto dir = unit(edge);
            const auto next_axis = flow.flow[next->ref.face].tangent_axis;
            if (length(edge) < 3.15f * mm || dot(dir, incoming) < .83f || std::abs(dot(dir, next_axis)) < .55f ||
                !exterior_edit_supported(a, p, target, mm))
                continue;
            unsigned previous = 0;
            for (; previous + 4 < out.size(); ++previous) {
                if (length(out[previous].sample.position - target) < 4.f * mm)
                    break;
            }
            if (previous + 4 < out.size())
                continue;
            last.sample = {target, next->normal, next->ref};
            continuation = last;
            break;
        }
        if (!continuation)
            break;
        out.back().radius = std::min(out[out.size() - 2].radius, terminal_radius * 1.8f);
        out.push_back(*continuation);
    }
    if (out.size() <= path.size() || curve_residual(out, join, mm, false) > 1.f ||
        curve_residual(out, join, mm) > original + .045f)
        return false;
    ArcStations arc;
    arc.set(out);
    const auto anchor = unsigned(path.size() - 2);
    const float start = arc.distance[anchor], end = arc.distance.back();
    const float u = out[anchor].stream_u;
    const float shaft_radius = out[anchor].radius;
    for (unsigned j = anchor + 1; j < out.size(); ++j) {
        const float t = (arc.distance[j] - start) / (end - start);
        out[j].stream_u = std::lerp(u, 1.f, t);
        out[j].radius = std::lerp(shaft_radius, terminal_radius, ease(t));
    }
    return true;
}

bool bed_short_crown_tip(const SourceAnalysis &a, const DraftCurve &curve, std::span<const DraftPoint> path,
                         unsigned join, float mm, std::vector<DraftPoint> &out) {
    const auto tip = path.back().sample.position;
    const auto r = a.cranial.skull_radius;
    if (!crown_station(a, curve, tip) || tip.z < a.cranial.head_center.z + .56f * r ||
        (a.parting.split() && on_part(a, tip) && std::abs(a.parting.distance(tip)) < 8.f * mm))
        return false;
    ArcStations arc;
    arc.set(path);
    const float end = arc.distance.back(), exterior = end - arc.distance[join];
    if (exterior > .92f * r)
        return false;
    const float reach = std::min(34.f * mm, .77f * exterior);
    const float original = curve_residual(path, join, mm);
    for (float weight : {1.f, .60f}) {
        out.assign(path.begin(), path.end());
        bool edited = false;
        for (unsigned j = join + 1; j < path.size(); ++j) {
            const float fade = ease((arc.distance[j] - end + reach) / reach);
            if (fade < .015f)
                continue;
            const auto p = path[j].sample.position;
            const auto radial = unit(p - a.cranial.head_center);
            auto wall = ray_cast(a.mesh, a.exterior_bvh, p + radial * (9.f * mm), radial * -1.f, 17.f * mm);
            if (!wall || dot(radial, wall->normal) < .48f)
                wall = nearest_exterior(a, p, 6.f * mm, {path[j].sample.outward, .36f});
            if (!wall)
                continue;
            const float gap = dot(p - wall->position, wall->normal);
            if (gap < -3.1f * mm)
                continue;
            const auto q = p - wall->normal * (fade * weight * std::clamp(gap + 3.1f * mm, 0.f, 5.f * mm));
            if (open_head_edit_blocked(a, q) || crosses_cavity(a, out[j - 1].sample.position, q) ||
                (j + 1 < path.size() && crosses_cavity(a, q, path[j + 1].sample.position)))
                continue;
            out[j].sample = {q, unit(mix(path[j].sample.outward, wall->normal, fade)), wall->ref};
            out[j].radius = std::lerp(path[j].radius, path.back().radius, .74f * fade);
            edited = true;
        }
        if (edited && curve_residual(out, join, mm, false) <= 1.f &&
            curve_residual(out, join, mm) <= original + .025f)
            return true;
    }
    return false;
}

bool neck_zone(const SourceAnalysis &a, Vec3f p) {
    const auto q = p - a.cranial.head_center;
    const auto r = a.cranial.skull_radius;
    return q.z < -.63f * r && q.z > -2.95f * r && q.x > -.52f * r && std::abs(q.y) < 1.24f * r;
}

bool supported_by_peers(const ShaftField &field, Vec3f p, Vec3f axis, CurveId guide, float mm,
                        float reach, unsigned minimum) {
    const auto cell = cell_at(p, 7.f * mm, false);
    unsigned peers = 0;
    for (int dz = -1; dz <= 1; ++dz)
        for (int dy = -1; dy <= 1; ++dy)
            for (int dx = -1; dx <= 1; ++dx) {
                const auto near = field.find({cell.x + dx, cell.y + dy, cell.z + dz, false});
                if (near == field.end())
                    continue;
                for (const auto &peer : near->second) {
                    if (peer.guide == guide || dot(peer.tangent, axis) < .74f || length(peer.position - p) > reach)
                        continue;
                    if (++peers >= minimum)
                        return true;
                }
            }
    return false;
}

bool lower_return_zone(const SourceAnalysis &a, Vec3f p) {
    const auto h = a.cranial.head_center;
    const float r = a.cranial.skull_radius;
    // The isolated inside turns are deep within the lower bank of a
    // multi-layer curl. Side tufts and the main release of long tails stay.
    return p.z < h.z - 2.8f * r && p.x < h.x - 1.68f * r && std::abs(p.y - h.y) < 2.45f * r;
}

bool release_sparse_return(const SourceAnalysis &a, const DraftCurve &curve, std::span<const DraftPoint> path,
                           unsigned join, float mm, const ShaftField &field, std::vector<DraftPoint> &out) {
    const auto tip = path.back().sample.position;
    if (path.size() < join + 7 || !lower_return_zone(a, tip))
        return false;
    ArcStations arc;
    arc.set(path);
    const float end = arc.distance.back();
    unsigned bottom = unsigned(path.size() - 1);
    for (unsigned j = bottom; j > join + 2 && end - arc.distance[j] <= 71.f * mm; --j)
        if (path[j].sample.position.z < path[bottom].sample.position.z)
            bottom = j;
    const float foot = arc.distance[bottom];
    if (end - foot < 18.f * mm || tip.z - path[bottom].sample.position.z < 9.f * mm)
        return false;
    const auto heading = [&](float station) {
        return unit(arc.sample_at(path, std::min(end, station + 3.f * mm)).sample.position -
                    arc.sample_at(path, std::max(arc.distance[join], station - 4.f * mm)).sample.position);
    };
    if (dot(heading(foot - 18.f * mm), heading(end)) > .20f)
        return false;
    for (float s = end - 2.f * mm; s > foot + 9.f * mm; s -= 5.f * mm) {
        if (supported_by_peers(field, arc.sample_at(path, s).sample.position, heading(s), curve.guide_curve_index,
                               mm, 3.6f * mm, 9))
            return false;
    }
    const float cap = foot + std::lerp(2.5f, 9.f, curve.flyaway_key) * mm;
    return trim_free_tip(path, arc, join, cap, mm, out);
}

bool release_isolated_neck(const SourceAnalysis &a, const DraftCurve &curve, std::span<const DraftPoint> path,
                           unsigned join, float mm, const ShaftField &neck, std::vector<DraftPoint> &out) {
    const auto q = path.back().sample.position - a.cranial.head_center;
    const auto r = a.cranial.skull_radius;
    if (path.size() < join + 4 || !neck_zone(a, path.back().sample.position) || q.z > -1.48f * r ||
        q.x < .02f * r || std::abs(q.y) > 1.10f * r ||
        unit(path.back().sample.position - path[path.size() - 2].sample.position).z > -.54f)
        return false;
    ArcStations arc;
    arc.set(path);
    const float end = arc.distance.back(), start = arc.distance[join];
    if (end - start < 1.28f * r)
        return false;
    float last_shared = end;
    float last_tested = end;
    const auto floor = std::max(start + 21.f * mm, end - 1.82f * r);
    for (float s = end; s > floor; s -= 5.f * mm) {
        const auto p = arc.sample_at(path, s).sample.position;
        if (!neck_zone(a, p))
            break;
        last_tested = s;
        const auto dir = unit(arc.sample_at(path, std::min(end, s + 3.f * mm)).sample.position -
                              arc.sample_at(path, s - 4.f * mm).sample.position);
        if (supported_by_peers(neck, p, dir, curve.guide_curve_index, mm, 4.6f * mm, 5)) {
            last_shared = s;
            break;
        }
    }
    // The whole search interval can be isolated. In that case release at
    // its upper station only after a full neck-scale unsupported run.
    if (last_shared == end && end - last_tested >= 1.02f * r)
        last_shared = last_tested;
    return end - last_shared >= 29.f * mm && trim_free_tip(path, arc, join, last_shared + 2.5f * mm, mm, out);
}

// A compact lifted wisp can run off the top and re-enter the sheet even
// when it was too small to be detected as a separate raised component.
bool release_compact_crest(const SourceAnalysis &a, const DraftCurve &curve, std::span<const DraftPoint> path,
                            unsigned join, float mm, std::vector<DraftPoint> &out) {
    if (path.size() <= join + 3 || length(curve.plume_width_axis) > .5f)
        return false;
    const auto head = a.cranial.head_center;
    const float r = a.cranial.skull_radius;
    const auto peak = std::max_element(path.begin() + join + 1, path.end(), [](const auto &p, const auto &q) {
        return p.sample.position.z < q.sample.position.z;
    });
    const unsigned apex = unsigned(peak - path.begin());
    const auto p = peak->sample.position - head;
    const auto start = path.front().sample.position - head;
    if (apex + 1 >= path.size() || p.z < 1.34f * r || p.z > 1.54f * r ||
        std::hypot(p.x, p.y) > .67f * r || length(p - start) > .53f * r ||
        p.z - start.z < .092f * r || peak->sample.position.z - path.back().sample.position.z < .075f * r)
        return false;
    ArcStations arc;
    arc.set(path);
    if (arc.distance[apex] - arc.distance[join] > .68f * r)
        return false;
    const float level = peak->sample.position.z - std::lerp(.036f, .074f, curve.flyaway_key) * r;
    for (unsigned j = apex + 1; j < path.size(); ++j) {
        const float z = path[j].sample.position.z;
        if (z >= level)
            continue;
        const float previous = path[j - 1].sample.position.z;
        const float u = (previous - level) / (previous - z);
        const float end = std::lerp(arc.distance[j - 1], arc.distance[j], u);
        return trim_free_tip(path, arc, join, end, mm, out);
    }
    return false;
}

bool round_terminal_crest(const SourceAnalysis &a, const DraftCurve &curve, std::span<const DraftPoint> path,
                           unsigned join, float mm, std::vector<DraftPoint> &out) {
    // Measured plumes already release together in the transported cut.
    // Re-clipping at each fiber's apex reopens that tapered silhouette.
    if (path.size() < join + 6 || !curve.stem_routed || length(curve.plume_width_axis) > .5f)
        return false;
    const auto pos = [&](unsigned j) { return path[j].sample.position; };
    const auto head = a.cranial.head_center;
    const auto r = a.cranial.skull_radius;
    unsigned apex = join;
    for (unsigned j = join + 1; j < path.size(); ++j)
        if (pos(j).z > pos(apex).z)
            apex = j;
    if (apex < join + 3 || apex + 1 >= path.size() || pos(apex).z < head.z + 1.48f * r ||
        pos(apex).z - path.back().sample.position.z < .063f * r)
        return false;
    ArcStations arc;
    arc.set(path);
    const float start = arc.distance[join], peak = arc.distance[apex], end = arc.distance.back();
    if (peak - start < .63f * (end - start) || end - start > 1.62f * r)
        return false;
    const auto before = arc.sample_at(path, peak - 14.f * mm).sample.position;
    const auto after = arc.sample_at(path, std::min(end, peak + 12.f * mm)).sample.position;
    if (turning(pos(apex) - before, after - pos(apex)) < .36f)
        return false;
    const float phase = curve.kind == CurveKind::macro_guide ? .5f : curve.flyaway_key;
    const float cap = std::min(end, peak + std::lerp(11.f, 18.f, phase) * mm);
    const auto tip = arc.sample_at(path, cap);
    const auto after_cap = arc.sample_at(path, std::min(end, cap + 3.f * mm)).sample.position;
    const auto before_cap = arc.sample_at(path, cap - 4.f * mm).sample.position;
    const auto depart = unit(after_cap - before_cap);
    const float error = curve_residual(path, join, mm);
    const SurfaceFilter filter{{}, -1.f, curve.source_component};
    for (unsigned left = apex - 1; left > join; --left) {
        const float window = cap - arc.distance[left];
        if (window < 20.f * mm)
            continue;
        if (window > 56.f * mm)
            break;
        const auto base = pos(left);
        const auto enter = unit(base - pos(left - 1));
        const auto target = tip.sample.position;
        const auto span = target - base;
        const float chord = length(span);
        if (chord < 8.f * mm || chord < .45f * window)
            continue;
        const unsigned steps = std::max(3u, unsigned(std::ceil(window / (7.5f * mm))));
        if (left + steps + 1 > max_curve_controls)
            continue;
        for (float handles : {.34f, .47f, .25f}) {
            const auto first = base + enter * (chord * handles);
            const auto exit = unit(mix(unit(span), depart, .75f));
            const auto last = target - exit * (chord * handles);
            out.assign(path.begin(), path.begin() + left + 1);
            for (unsigned j = 1; j <= steps; ++j) {
                const float u = float(j) / steps, v = 1.f - u;
                auto station = arc.sample_at(path, std::lerp(arc.distance[left], cap, u));
                const auto q = base * (v * v * v) + first * (3.f * v * v * u) +
                    last * (3.f * v * u * u) + target * (u * u * u);
                const auto previous = out.back().sample.position;
                if (length(q - station.sample.position) > 6.f * mm || !nearest_exterior(a, q, 5.2f * mm, filter) ||
                    !source_span_supported(a, previous, q, 5.2f * mm, curve.source_component) || crosses_cavity(a, previous, q))
                    break;
                station.sample.position = q;
                station.radius = std::lerp(station.radius, path.back().radius, ease((u - .26f) / .74f));
                out.push_back(station);
            }
            if (out.size() != left + steps + 1 || curve_residual(out, join, mm, false) > 1.f ||
                curve_residual(out, join, mm) > error + .025f)
                continue;
            out.back().stream_u = 1.f;
            return true;
        }
    }
    return end - cap > 3.f * mm && trim_free_tip(path, arc, join, cap, mm, out);
}

bool fair_raised_crest(const SourceAnalysis &a, const DraftCurve &curve, std::span<const DraftPoint> path,
                       unsigned join, float mm, std::vector<DraftPoint> &out) {
    if (path.size() < join + 4)
        return false;
    ArcStations arc;
    arc.set(path);
    const auto pos = [&](unsigned j) { return path[j].sample.position; };
    const float end = arc.distance.back();
    const auto r = a.cranial.skull_radius;
    const auto crest = a.cranial.head_center.z + 1.15f * r;
    const bool short_crest = end - arc.distance[join] < 1.50f * r;
    const float motion = (short_crest ? 5.3f : 3.2f) * mm;
    const float fit_reach = (short_crest ? 5.6f : 4.2f) * mm;
    const auto initial = curve_residual(path, join, mm);
    out.assign(path.begin(), path.end());
    bool edited = false;
    for (unsigned j = join + 1; j + 1 < path.size(); ++j) {
        if (pos(j).z < crest)
            continue;
        const auto s = arc.distance[j];
        const float h = std::min({(short_crest ? 22.f : 13.f) * mm, s - arc.distance[join], end - s});
        if (h < 4.f * mm)
            continue;
        const auto before = arc.sample_at(path, s - h).sample.position;
        const auto after = arc.sample_at(path, s + h).sample.position;
        const float angle = turning(pos(j) - before, after - pos(j));
        if (angle < .36f)
            continue;
        const auto midpoint = mix(before, after, .5f);
        auto offset = (midpoint - pos(j)) * ((short_crest ? .97f : .65f) * ease((angle - .24f) / .55f));
        const float move = length(offset);
        if (move > motion)
            offset = offset * (motion / move);
        if (move < .10f * mm)
            continue;
        const SurfaceFilter filter{{}, -1.f, curve.source_component};
        for (float weight : {1.f, .56f}) {
            const auto q = pos(j) + offset * weight;
            if (!nearest_exterior(a, q, fit_reach, filter) ||
                !source_span_supported(a, out[j - 1].sample.position, q, fit_reach, curve.source_component) ||
                !source_span_supported(a, q, pos(j + 1), fit_reach, curve.source_component) ||
                crosses_cavity(a, out[j - 1].sample.position, q) || crosses_cavity(a, q, pos(j + 1)))
                continue;
            out[j].sample.position = q;
            edited = true;
            break;
        }
    }
    return edited && curve_residual(out, join, mm, false) <= 1.f &&
        curve_residual(out, join, mm) <= initial + .02f;
}

} // namespace precision_detail
} // namespace mtg
