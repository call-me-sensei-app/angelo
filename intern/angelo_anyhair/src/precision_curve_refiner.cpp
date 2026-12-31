#include <cmath> // INFINITY in groom_internal.hpp

#include "precision_internal.hpp"

namespace mtg {
using namespace precision_detail;

namespace precision_detail {
bool CurveRefiner::return_supported(Vec3f position, float reach) const {
    return reach == 0.f || !std::isfinite(reach) || has_exterior_within(source, position, reach);
}

bool CurveRefiner::barrier_clear(Vec3f a, Vec3f b) const {
    return !crosses_part(source, a, b) && !crosses_cavity(source, a, b) && !open_head_edit_blocked(source, b);
}

bool CurveRefiner::fit_span(Vec3f a, Vec3f b) const {
    return barrier_clear(a, b) && exterior_edit_supported(source, a, b, mm);
}

Vec3f CurveRefiner::limit_motion(Vec3f candidate, unsigned j, float reach, float normal_reach) const {
    const auto &seat = authored[j];
    if (distal_lock_zone(source, seat.position)) {
        reach = std::min(reach, 2.8f * mm);
        normal_reach = std::min(normal_reach, 1.05f * mm);
    }
    auto delta = candidate - seat.position;
    const float n = dot(delta, seat.outward);
    delta = delta + seat.outward * (std::clamp(n, -normal_reach, normal_reach) - n);
    const float magnitude = length(delta);
    if (magnitude > reach)
        delta = delta * (reach / magnitude);
    return seat.position + delta;
}

void CurveRefiner::trim_return(const DraftCurve &curve, unsigned pre, bool preserve_hooks) {
    if (curve.stem_routed || curve.braid_bundle >= 0 || curve.updo_region == MTG_UPDO_COIL)
        return;
    // Reversing along the same stroke after a sharp turn is an ambiguous
    // return into another layer. A continuous hook has a finite turn radius
    // and its two arms diverge. Keep the first, sculpted hem when the arms
    // instead retrace each other or the turn leaves the measured sheet.
    auto support_cap = distal_retrace_cap(source, work, pre, mm);
    const auto head = source.cranial.head_center;
    const float radius = source.cranial.skull_radius;
    const auto &box = source.exterior_bvh.nodes.front().bounds;
    const float route_reach = std::min(1.54f * (box.max.z - box.min.z), 1195.f * mm);
    arc.set(work);
    const float full_length = arc.distance.back();
    const float exterior_length = full_length - arc.distance[pre];
    const bool extended = exterior_length > 4.8f * radius;
    const bool exceeds_reach = full_length > route_reach;
    float best = -INFINITY;
    unsigned terminal = unsigned(work.size() - 1);
    float farthest = -INFINITY;
    unsigned high_station = pre;
    float high_walked = arc.distance[pre];
    unsigned outer_hem = pre;
    float outermost = 0.f;
    const auto progress = [&](unsigned i) {
        const auto face = work[i].sample.support.face;
        return face >= 0 ? geodesic.distance[face] : INFINITY;
    };
    const auto preserves_auto_hook = [&](unsigned pivot, unsigned future_i) {
        if (preserve_hooks && support_cap + 1 == work.size() &&
            supported_distal_hook(source, work, arc, pre, pivot, mm))
            return true;
        if (source.scalp.is_explicit || pivot == 0 || future_i >= work.size())
            return false;
        const auto &pivot_sample = work[pivot].sample;
        const auto incoming = unit(pivot_sample.position - work[pivot - 1].sample.position);
        const auto first_return = unit(work[pivot + 1].sample.position - pivot_sample.position);
        const auto future = work[future_i].sample.position;
        const auto return_dir = unit(future - pivot_sample.position);
        const auto component = pivot_sample.support.face >= 0 ?
            source.faces[pivot_sample.support.face].component : invalid_id;
        for (unsigned k = pivot + 1; k <= future_i; ++k) {
            const auto &from = work[k - 1].sample;
            const auto &to = work[k].sample;
            if (crosses_cavity(source, from.position, to.position) ||
                !source_span_supported(source, from.position, to.position, 4.5f * mm, component))
                return false;
        }
        return dot(return_dir, first_return) > .45f &&
            length(cross(incoming, future - pivot_sample.position)) > .18f * radius;
    };
    // A paired return through the same tube can have little change in
    // global potential. Match oppositely directed strokes across its
    // interior, then retain the first cap on the incoming axis.
    for (unsigned j = pre + 5; j < work.size() && j <= support_cap + 3; ++j) {
        const auto &q = work[j].sample;
        if (!distal_lock_zone(source, q.position) || q.support.face < 0)
            continue;
        const auto heading = unit(q.position - work[j - 2].sample.position);
        for (unsigned k = j - 4; k > pre + 1 && arc.distance[j] - arc.distance[k] < 78.f * mm; --k) {
            const auto &p = work[k].sample;
            if (p.support.face < 0 || arc.distance[j] - arc.distance[k] < 19.f * mm)
                continue;
            const auto incoming = unit(work[k + 1].sample.position - work[k - 1].sample.position);
            const auto across = q.position - p.position;
            const float gap = length(across);
            const bool retraces = gap < 6.f * mm && dot(heading, incoming) < -.78f;
            if (gap > 22.f * mm || dot(heading, incoming) > -.68f ||
                std::abs(dot(across, incoming)) > .62f * gap || (!retraces && dot(p.outward, q.outward) > .28f))
                continue;
            const auto component = source.faces[p.support.face].component;
            if (source.faces[q.support.face].component != component)
                continue;
            if (!retraces) {
                const auto center = mix(p.position, q.position, .5f);
                const auto wall = nearest_exterior(source, center, 16.f * mm, {{}, -1.f, component});
                if (!wall || !distal_tube_contains(source, center, *wall, 18.f * mm))
                    continue;
            }
            unsigned cap = k + 1;
            for (unsigned i = k + 2; i < j; ++i)
                if (dot(work[i].sample.position - work[cap].sample.position, incoming) > 0.f)
                    cap = i;
            if (cap > k + 1 && cap + 1 < j) {
                support_cap = std::min(support_cap, cap);
                break;
            }
        }
    }
    for (unsigned j = pre + 2; j + 3 < work.size(); ++j) {
        const auto &a = work[j - 2].sample;
        const auto &b = work[j].sample;
        const auto &c = work[j + 2].sample;
        const float walked = arc.distance[j];
        if (b.position.z > head.z + .32f * radius || walked < .18f * radius)
            continue;
        const auto u = unit(b.position - a.position);
        const auto v = unit(c.position - b.position);
        const float alignment = dot(u, v);
        const float station = progress(j);
        if (exceeds_reach && b.position.z < head.z - 2.2f * radius && walked > 3.f * radius) {
            const auto q = b.position - head;
            const float lateral = std::hypot(q.x, q.y);
            if (lateral > outermost) {
                outermost = lateral;
                outer_hem = j;
            } else if (j >= outer_hem + 4 && outermost > lateral + .30f * radius &&
                       work[outer_hem].sample.position.z < b.position.z + .75f * radius &&
                       !preserves_auto_hook(outer_hem, j + 5)) {
                // The descent has ended and the rail is walking back
                // across the hem. Keep the outer lock that it followed.
                terminal = outer_hem;
                break;
            }
        }
        if (std::isfinite(station)) {
            if (station > farthest + 1.5f * mm) {
                high_station = j;
                high_walked = walked;
                farthest = station;
            } else if (exceeds_reach && j > high_station + 5 && high_station > pre + 8 &&
                       station + .16f * radius < farthest && alignment < .83f &&
                       work[high_station].sample.position.z < head.z - .16f * radius) {
                if (high_walked > 2.3f * radius && high_walked < route_reach - .17f * radius) {
                    terminal = high_station;
                    break;
                }
            }
        }
        const bool new_lock = a.support.face >= 0 && c.support.face >= 0 &&
            source.faces[a.support.face].component != source.faces[c.support.face].component;
        const float separation = length(c.position - a.position);
        const bool retrace = alignment < -.44f && separation < (extended ? 7.f : 2.5f) * mm &&
            dot(u, unit(work[j + 3].sample.position - b.position)) < -.62f;
        if (alignment < -.22f && walked > .84f * radius && j + 4 < work.size() &&
            work.size() - j <= 20 && b.position.z < head.z - .22f * radius && std::isfinite(station)) {
            unsigned reverse_contacts = 0;
            const auto stop = std::min(unsigned(work.size()), j + 8);
            for (unsigned k = j + 3; k < stop; ++k) {
                const auto &next = work[k].sample;
                const auto reverse = unit(next.position - work[k - 1].sample.position);
                if (dot(reverse, u) > -.45f || progress(k) + 3.f * mm > station)
                    continue;
                const unsigned first = std::max(pre + 1, j > 11 ? j - 11 : pre + 1);
                for (unsigned l = first; l + 2 <= j; ++l) {
                    const auto origin = work[l - 1].sample.position;
                    const auto span = work[l].sample.position - origin;
                    const float t = std::clamp(dot(next.position - origin, span) /
                                               std::max(1e-12f, dot(span, span)), 0.f, 1.f);
                    if (length(next.position - (origin + span * t)) < 5.1f * mm &&
                        dot(unit(span), reverse) < -.70f && dot(work[l].sample.outward, next.outward) > .48f) {
                        ++reverse_contacts;
                        break;
                    }
                }
            }
            if (reverse_contacts >= 3) {
                terminal = j;
                break;
            }
        }
        // The long axial descent into a hem can be followed by a sweep
        // onto another sheet without revisiting the same 7 mm tube. A
        // broad change in heading after that descent is also a return
        // when the downstream direction heads back over the lower lock.
        const bool terminal_return = exceeds_reach && b.position.z < head.z - 2.2f * radius &&
            walked > 3.0f * radius && j + 8 < work.size() &&
            dot(unit(b.position - work[j - 4].sample.position),
                unit(work[j + 8].sample.position - b.position)) < -.20f;
        if (((retrace && (extended || (new_lock && dot(a.outward, c.outward) < .20f))) || terminal_return) &&
            !preserves_auto_hook(j, j + 5)) {
            if (!exceeds_reach || walked < route_reach - .10f * radius) {
                terminal = j;
                break;
            }
        }
        // Excessive routes can continue around a neighboring wall after
        // the first measured terminal bend. Prefer a distal low point
        // where the incoming lock turns upward and loses progress.
        if (exceeds_reach && walked < route_reach - .35f * radius && walked > 2.0f * radius &&
            b.position.z < head.z - .22f * radius &&
            ((u.z < -.08f && v.z > .08f && alignment < .78f) ||
             (alignment < .12f && separation < 12.f * mm))) {
            // An Auto path can contain a real C-shaped distal return. Keep it
            // only when the rising arm separates from the incoming axis and
            // every intervening chord remains source-supported and cavity-clear.
            // Folded-back sheet retraces stay on the incoming axis and still
            // take the terminal heuristic below.
            const float score = walked + (.8f - alignment) * radius - (b.position.z - head.z) * .20f;
            if (score > best && !preserves_auto_hook(j, j + 5)) {
                terminal = j;
                best = score;
            }
        }
    }
    // The first supported cap and the route reach are independent
    // bounds. A later contact cannot revive a previously rejected arm.
    terminal = std::min(terminal, support_cap);
    if (terminal + 1 < work.size()) {
        const auto current = work[terminal].radius;
        // A nonmonotone tip may be thicker than its replacement. Trimming
        // must never inflate that control or any of its upstream neighbors.
        const float taper = std::min(current, work.back().radius);
        const auto begin = terminal > 7 ? std::max(unsigned(pre), terminal - 7) : pre;
        if (taper < current) {
            const float ratio = taper / current;
            for (unsigned j = begin; j < terminal; ++j)
                work[j].radius *= std::lerp(1.f, ratio, ease(float(j - begin) / (terminal - begin)));
            work[terminal].radius = taper;
        }
        work[terminal].stream_u = 1.f;
        work.resize(terminal + 1);
    }
}

void CurveRefiner::remove_repeated_stroke(unsigned pre, bool ribbon) {
    if (ribbon)
        return;
    for (unsigned j = pre + 2; j + 5 < work.size(); ++j) {
        const auto before = work[j - 1].sample.position;
        const auto p = work[j].sample.position;
        const auto tangent = unit(p - before);
        const auto through = unit(work[j + 2].sample.position - p);
        if (dot(tangent, through) > .65f)
            continue;
        unsigned target = 0;
        for (unsigned k = j + 4; k < std::min(j + 28, unsigned(work.size()) - 1); ++k) {
            const auto q = work[k].sample.position;
            const auto v = q - p;
            const auto distance = length(v);
            if (distance > 9.5f * mm || distance < 1.8f * mm || dot(tangent, v) < .75f * distance)
                continue;
            const auto end = unit(work[k + 1].sample.position - q);
            if (dot(tangent, end) < .72f || dot(end, v) < .74f * distance ||
                dot(work[j].sample.outward, work[k].sample.outward) < .54f ||
                !source_span_supported(source, p, q, 4.f * mm) || !barrier_clear(p, q))
                continue;
            target = k;
            break;
        }
        if (target)
            work.erase(work.begin() + j + 1, work.begin() + target);
    }
}

void CurveRefiner::fit_bends(unsigned pre, bool ribbon) {
    const auto n = unsigned(work.size());
    if (n < 5)
        return;
    const auto position = [&](unsigned j) { return work[j].sample.position; };
    const auto bend_at = [&](unsigned j) {
        const auto u = position(j) - position(j - 1), v = position(j + 1) - position(j);
        return turning(u, v) * (2.f * mm / std::max(length(u) + length(v), .30f * mm));
    };
    for (unsigned j = 1; j + 1 < n; ++j) {
        const float limit = j > pre + .78f * (n - 1 - pre) ? .124f : .083f;
        if (bend_at(j) < limit || ribbon)
            continue;
        for (unsigned radius : {3u, 4u, 5u, 7u}) {
            const unsigned lo = j > radius ? j - radius : 0;
            const unsigned hi = std::min(n - 1, j + radius);
            if (hi - lo < 4)
                continue;
            const auto a = position(lo), b = position(hi);
            const auto delta = b - a;
            const auto d = length(delta);
            if (d < (hi - lo) * (2.05f * mm))
                continue;
            const auto entry = lo ? unit(position(lo + 1) - position(lo - 1)) : unit(position(1) - a);
            const auto exit = hi + 1 < n ? unit(position(hi + 1) - position(hi - 1)) : unit(b - position(hi - 1));
            if (dot(delta, entry) < -.15f * d || dot(delta, exit) < -.15f * d)
                continue;
            const float t = .94f + .060f * float(radius - 3);
            const auto h0 = unit(mix(entry, unit(delta), .12f)) * (t * d);
            const auto h1 = unit(mix(exit, unit(delta), .12f)) * (t * d);
            const auto step = float(hi - lo);
            const auto adjust = [&](unsigned i) {
                const float t = float(i - lo) / step, u = 1.f - t;
                return mix(a, b, t * t * (3.f - 2.f * t)) + (h0 * u - h1 * t) * (t * u);
            };
            bool clear = true;
            auto previous = a;
            float peak = 0.f, original = 0.f;
            Vec3f old_chord{};
            for (unsigned i = lo + 1; i <= hi; ++i) {
                const auto q = i == hi ? b : adjust(i);
                const auto chord = q - previous;
                if (i < hi) {
                    const auto &anchor = authored[i];
                    auto offset = q - anchor.position;
                    // Compare to the nearby supporting stroke, allowing
                    // the station to slide longitudinally in its tube.
                    if (length(offset) > 4.2f * mm) {
                        for (auto k = i > lo + 2 ? i - 2 : lo; k < std::min(hi, i + 3); ++k) {
                            const auto p = authored[k].position;
                            const auto v = authored[k + 1].position - p;
                            const auto fraction = std::clamp(dot(q - p, v) / std::max(dot(v, v), 1e-12f), 0.f, 1.f);
                            const auto candidate = q - (p + v * fraction);
                            if (dot(candidate, candidate) < dot(offset, offset))
                                offset = candidate;
                        }
                    }
                    if (length(q - anchor.position) > 21.f * mm || length(offset) > 9.4f * mm ||
                        std::abs(dot(offset, anchor.outward)) > 7.5f * mm || crosses_part(source, anchor.position, q)) {
                        clear = false;
                        break;
                    }
                    const auto face = work[i].sample.support.face;
                    if (i > pre && face >= 0 && length(offset) > 4.f * mm &&
                        !has_exterior_within(source, q, 8.6f * mm, {anchor.outward, .15f, source.faces[face].component})) {
                        clear = false;
                        break;
                    }
                }
                if (!barrier_clear(previous, q) ||
                    (i > pre && !exterior_edit_supported(source, previous, q, mm))) {
                    clear = false;
                    break;
                }
                if (i > lo + 1) {
                    peak = std::max(peak, turning(old_chord, chord) * (2.f * mm / std::max(length(old_chord) + length(chord), .30f * mm)));
                    original = std::max(original, bend_at(i - 1));
                }
                old_chord = chord;
                previous = q;
            }
            if (!clear || peak > std::max(limit * 1.04f, .78f * original))
                continue;
            for (unsigned i = lo + 1; i < hi; ++i)
                work[i].sample.position = adjust(i);
            break;
        }
    }
}

void CurveRefiner::relax_elastic(unsigned pre, bool ribbon) {
    const auto n = unsigned(work.size());
    if (n < 5 || ribbon)
        return;
    bending.assign(n, 0.f);
    bool any = false;
    for (unsigned j = 1; j + 1 < n; ++j) {
        const auto p = work[j].sample.position;
        const auto u = p - work[j - 1].sample.position;
        const auto v = work[j + 1].sample.position - p;
        const auto turn = turning(u, v);
        const auto density = 2.f * mm * turn / std::max(length(u) + length(v), .4f * mm);
        const auto required = j > pre + .78f * (n - pre) ? .109f : .071f;
        const float strength = 76.f * ease((density - required) / .16f);
        if (strength < .3f)
            continue;
        any = true;
        for (unsigned k = j > 3 ? j - 3 : 1u; k <= std::min(j + 3, n - 2); ++k)
            bending[k] = std::max(bending[k], strength / (1 + float(std::abs(int(j) - int(k)))));
    }
    if (!any)
        return;
    diagonal.assign(n, 1.f);
    lower.assign(n, 0.f);
    second.assign(n, 0.f);
    for (unsigned j = 1; j + 1 < n; ++j) {
        const float w = bending[j];
        diagonal[j - 1] += w;
        diagonal[j] += 4.f * w;
        diagonal[j + 1] += w;
        lower[j] -= 2.f * w;
        lower[j + 1] -= 2.f * w;
        second[j + 1] += w;
    }
    proposal.resize(n);
    for (unsigned j = 0; j < n; ++j)
        proposal[j] = work[j].sample.position;
    // Eliminate fixed root and tip before factorizing. Control the arc
    // departure by its station ID, which is retained throughout fitting.
    proposal[1] = proposal[1] - proposal.front() * lower[1];
    proposal[2] = proposal[2] - proposal.front() * second[2];
    proposal[n - 2] = proposal[n - 2] - proposal.back() * lower[n - 1];
    proposal[n - 3] = proposal[n - 3] - proposal.back() * second[n - 1];
    lower[1] = second[2] = 0.f;
    for (unsigned j = 1; j + 1 < n; ++j) {
        if (j > 2)
            second[j] /= diagonal[j - 2];
        else
            second[j] = 0.f;
        if (j > 1)
            lower[j] = (lower[j] - second[j] * lower[j - 1]) / diagonal[j - 1];
        diagonal[j] = std::sqrt(std::max(1e-7f, diagonal[j] - lower[j] * lower[j] - second[j] * second[j]));
        if (j > 2)
            proposal[j] = proposal[j] - proposal[j - 2] * second[j];
        if (j > 1)
            proposal[j] = proposal[j] - proposal[j - 1] * lower[j];
        proposal[j] = proposal[j] * (1.f / diagonal[j]);
    }
    for (unsigned j = n - 1; --j > 0;) {
        if (j + 2 < n - 1)
            proposal[j] = proposal[j] - proposal[j + 2] * second[j + 2];
        if (j + 1 < n - 1)
            proposal[j] = proposal[j] - proposal[j + 1] * lower[j + 1];
        proposal[j] = proposal[j] * (1.f / diagonal[j]);
    }
    for (unsigned parity = 0; parity < 2; ++parity)
        for (unsigned j = 1 + parity; j + 1 < n; j += 2) {
            const auto &anchor = authored[j];
            const auto q = limit_motion(proposal[j], j, 14.f * mm, 8.0f * mm);
            auto &position = work[j].sample.position;
            if (length(q - position) < .035f * mm || crosses_part(source, position, q) ||
                !barrier_clear(work[j - 1].sample.position, q) || !barrier_clear(q, work[j + 1].sample.position))
                continue;
            if (j > pre && (!exterior_edit_supported(source, work[j - 1].sample.position, q, mm) ||
                            !exterior_edit_supported(source, q, work[j + 1].sample.position, mm)))
                continue;
            const auto face = work[j].sample.support.face;
            if (j > pre && face >= 0 && length(q - anchor.position) > 5.f * mm &&
                !has_exterior_within(source, q, 8.8f * mm,
                                     {anchor.outward, .10f, source.faces[face].component}))
                continue;
            if (return_supported(q, authored[j].return_reach))
                position = q;
        }
}

unsigned CurveRefiner::choose_stations(unsigned gather, float spacing, bool ribbon, bool tight_budget) {
    const auto last = unsigned(work.size() - 1);
    incoming.clear();
    incoming.resize(work.size());
    const auto pos = [&](unsigned j) { return work[j].sample.position; };
    for (unsigned j = 1; j <= last; ++j) {
        const unsigned lower = j > gather ? gather : 0u;
        for (unsigned span = 1; span <= chord_choices && j >= lower + span; ++span) {
            const unsigned i = j - span;
            const bool exterior = i >= gather;
            if (exterior && arc.distance[j] - arc.distance[i] > 39.f * mm)
                break;
            const Vec3f v = pos(j) - pos(i);
            const float chord = length(v) / mm;
            const float min_chord = exterior ? 2.015f : .045f;
            if (chord < min_chord || chord > (exterior ? 26.0f : 37.f))
                continue;
            auto &edge = incoming[j][span - 1];
            edge.direction = v * (1.f / (chord * mm));
            edge.length_mm = chord;
            float deviation = 0.f;
            for (unsigned k = i + 1; k < j; ++k) {
                const auto q = pos(k) - pos(i);
                const auto projection = std::clamp(dot(q, edge.direction), 0.f, chord * mm);
                deviation = std::max(deviation, length(q - edge.direction * projection) / mm);
            }
            const auto from_head = pos(i) - source.cranial.head_center;
            const bool crown = from_head.z > .43f * source.cranial.skull_radius &&
                std::hypot(from_head.x, from_head.y) < 1.35f * source.cranial.skull_radius;
            const bool curl = exterior && !ribbon && distal_lock_zone(source, pos(i));
            const float tube = ribbon ? 1.05f : curl && !tight_budget ? 1.10f :
                               tight_budget ? 4.8f : crown ? 1.40f : 3.15f;
            if (deviation > tube || !barrier_clear(pos(i), pos(j)))
                continue;
            // Prefer longer spans where the supported curve is straight.
            const float pitch_cost = std::max(0.f, (chord * mm - spacing) / spacing);
            const bool misses_wall = curl && chord > 6.f &&
                !exterior_point_supported(source, mix(pos(i), pos(j), .5f), mm, true);
            // A one-control saving should not pay for skipping a full
            // requested interval on an explicit scalp's exterior rail.
            const float pitch_weight = source.scalp.is_explicit && exterior ? 4.f : .55f;
            const float weight = (tight_budget ? 22.f : 1.f) + .12f * deviation * deviation +
                pitch_weight * pitch_cost * pitch_cost + (misses_wall ? 42.f : 0.f);
            if (!i) {
                edge.cost = weight;
                edge.count = edge.prefix_count = 1;
                continue;
            }
            for (unsigned prev = 0; prev < chord_choices && prev < i; ++prev) {
                const auto &from = incoming[i][prev];
                if (!std::isfinite(from.cost) || from.count + 1 >= max_curve_controls ||
                    (!exterior && from.prefix_count >= max_gather_controls))
                    continue;
                // The root stub must contain an interior control.
                if (i == gather && from.prefix_count < 2)
                    continue;
                const float density = i > gather + .78f * (last - gather) ? .119f : .074f;
                const float cap = std::min(.648f, density * .5f * (edge.length_mm + from.length_mm));
                const float cosine = dot(edge.direction, from.direction);
                const float residual = std::max(0.f, std::cos(cap) - cosine);
                const float guard = tight_budget ? .18f : 1.f;
                const float cost = from.cost + weight + guard * (78.f * residual + 280.f * residual * residual);
                if (cost < edge.cost) {
                    edge.cost = cost;
                    edge.previous = prev;
                    edge.count = from.count + 1;
                    edge.prefix_count = from.prefix_count + !exterior;
                }
            }
        }
    }
    const auto &end = incoming.back();
    const auto best = std::min_element(end.begin(), end.end(), [](const Chord &a, const Chord &b) {
        return a.cost < b.cost;
    });
    if (!std::isfinite(best->cost))
        return 0;
    sites.clear();
    unsigned edge = unsigned(best - end.begin());
    for (unsigned j = last; j > 0;) {
        sites.push_back(j);
        const auto previous = incoming[j][edge].previous;
        j -= edge + 1;
        edge = previous;
    }
    sites.push_back(0);
    std::reverse(sites.begin(), sites.end());
    return best->prefix_count;
}

void CurveRefiner::relax_controls(unsigned join, bool ribbon) {
    const auto last = unsigned(sites.size() - 1);
    const auto position = [&](unsigned j) { return work[sites[j]].sample.position; };
    const auto witness = [&](unsigned j, Vec3f q) {
        const auto &anchor = authored[sites[j]];
        const auto delta = q - anchor.position;
        if (crosses_part(source, anchor.position, q))
            return false;
        const auto face = work[sites[j]].sample.support.face;
        if (j <= join || face < 0 || length(delta) <= 4.f * mm)
            return true;
        return has_exterior_within(source, q, 9.f * mm,
            {anchor.outward, .10f, source.faces[face].component});
    };
    const auto safe_segment = [&](Vec3f p, Vec3f q, unsigned j) {
        if (!barrier_clear(p, q))
            return false;
        const auto span = length(q - p);
        return j < join ? span > .035f * mm : span >= 2.005f * mm && span <= 26.f * mm;
    };
    // Project excessive angular strain onto all three participating
    // controls. Sharing the displacement avoids pinching the elbow into
    // one small chord and preserves more of the radius at tight curl tips.
    for (unsigned pass = 0; pass < 6; ++pass) {
        bool edited = false;
        for (unsigned k = 1; k < last; ++k) {
            const unsigned j = (pass & 1) ? last - k : k;
            const auto p = position(j - 1), q = position(j), r = position(j + 1);
            const auto u = q - p, v = r - q;
            const float h = length(u), l = length(v);
            if (std::min(h, l) < .02f * mm)
                continue;
            const auto t = u * (1.f / h), w = v * (1.f / l);
            const bool distal = j > join + .78f * (last - join);
            const auto density = distal ? .108f : .078f;
            const auto angular_cap = distal ? .661f : .652f;
            const auto turn_window = distal ? 1.53f : 1.12f;
            const float length_coefficient = density * .5f / mm;
            const float density_cap = length_coefficient * (h + l);
            float allowed = std::min(angular_cap, density_cap);
            if (j >= join && h + l < 15.f * mm) {
                float around = 0.f;
                if (j > 1) {
                    const auto prior = p - position(j - 2);
                    if (h + l + length(prior) < 15.f * mm)
                        around += turning(prior, u);
                }
                if (j + 1 < last) {
                    const auto ahead = position(j + 2) - r;
                    if (h + l + length(ahead) < 15.f * mm)
                        around += turning(v, ahead);
                }
                allowed = std::min(allowed, std::max(.28f, turn_window - around));
            }
            const auto angle = turning(t, w);
            if (angle < allowed + .012f)
                continue;
            const auto cosine = std::clamp(dot(t, w), -.9995f, .9995f);
            const auto sine = std::max(std::sin(angle), .035f);
            const auto kappa_gradient = allowed == density_cap ? length_coefficient : 0.f;
            const auto du = (t * cosine - w) * (1.f / (sine * h)) - t * kappa_gradient;
            const auto dv = (w * cosine - t) * (1.f / (sine * l)) - w * kappa_gradient;
            const std::array<Vec3f, 3> gradient{du * -1.f, du - dv, dv};
            const std::array<float, 3> weight{j > 1 ? .60f : 0.f, 1.f, j + 1 < last ? .60f : 0.f};
            const float norm2 = weight[0] * dot(gradient[0], gradient[0]) + weight[1] * dot(gradient[1], gradient[1]) +
                                 weight[2] * dot(gradient[2], gradient[2]);
            if (!(norm2 > 1e-10f))
                continue;
            const auto shift = [&](Vec3f a, unsigned i, unsigned k, float factor) {
                if (!weight[k])
                    return a;
                const float correction = (allowed - angle) / norm2;
                const auto delta = gradient[k] * (correction * factor * weight[k]);
                const auto p = a + delta;
                const float reach = ribbon ? 2.8f : 15.f;
                const float normal = ribbon ? 2.2f : 8.4f;
                return limit_motion(p, sites[i], reach * mm, normal * mm);
            };
            for (float factor : {1.0f, .52f, .25f}) {
                const auto a = shift(p, j - 1, 0, factor);
                const auto b = shift(q, j, 1, factor);
                const auto c = shift(r, j + 1, 2, factor);
                const auto before = j > 1 ? position(j - 2) : p;
                const auto after = j + 1 < last ? position(j + 2) : r;
                const auto strain = [&](Vec3f x, Vec3f y, Vec3f z) {
                    const auto left = y - x, right = z - y;
                    const auto limit = std::max(.09f, std::min(.69f, length_coefficient * (length(left) + length(right))));
                    const auto excess = std::max(0.f, turning(left, right) - limit);
                    return excess * excess;
                };
                const auto total_strain = [&](Vec3f x, Vec3f y, Vec3f z) {
                    return strain(x, y, z) + (j > 1 ? strain(before, x, y) : 0.f) +
                        (j + 1 < last ? strain(y, z, after) : 0.f);
                };
                if (turning(b - a, c - b) >= angle - .008f ||
                    total_strain(a, b, c) > total_strain(p, q, r) + .002f ||
                    !safe_segment(a, b, j - 1) || !safe_segment(b, c, j) ||
                    (j > 1 && !safe_segment(position(j - 2), a, j - 2)) ||
                    (j + 1 < last && !safe_segment(c, position(j + 2), j + 1)) ||
                    !witness(j - 1, a) || !witness(j, b) || !witness(j + 1, c))
                    continue;
                work[sites[j - 1]].sample.position = a;
                work[sites[j]].sample.position = b;
                work[sites[j + 1]].sample.position = c;
                edited = true;
                break;
            }
        }
        if (!edited)
            break;
    }
}

void CurveRefiner::redistribute_residual_chords(unsigned &join, bool ribbon) {
    const auto p = [&](unsigned j) { return controls[j].sample.position; };
    // Move stations along the authored polyline around surplus or short
    // spans. This preserves the control budget even on the longest locks.
    for (unsigned end = join + 1; end < controls.size(); ++end) {
        const float span = length(p(end) - p(end - 1));
        if (span >= 2.005f * mm && span <= 26.f * mm)
            continue;
        for (unsigned reach : {2u, 3u, 4u, 6u, 8u}) {
            const unsigned lo = std::max(join, end > reach ? end - reach : 0u);
            const unsigned hi = std::min(end + reach - 1, unsigned(controls.size() - 1));
            if (hi - lo < 2)
                continue;
            const auto count = hi - lo;
            const auto section = std::span<const DraftPoint>(controls).subspan(lo, count + 1);
            arc.set(section);
            const auto pitch = arc.distance.back() / float(count);
            if (pitch < 2.08f * mm || pitch > 25.997f * mm)
                continue;
            std::size_t cursor = 0;
            std::array<DraftPoint, 16> replacement;
            auto previous = p(lo);
            bool valid = true;
            for (unsigned j = 1; j <= count; ++j) {
                const unsigned first_edge = unsigned(cursor);
                const auto sample = arc.sample_at(section, j * pitch, cursor);
                const auto q = sample.sample.position;
                const auto chord = q - previous;
                const auto distance = length(chord);
                if (distance < 2.006f * mm || distance > 26.f * mm || crosses_part(source, previous, q) ||
                    !barrier_clear(previous, q)) {
                    valid = false;
                    break;
                }
                for (unsigned k = first_edge + 1; k <= cursor; ++k) {
                    if (arc.distance[k] <= (j - 1) * pitch)
                        continue;
                    const auto delta = section[k].sample.position - previous;
                    const float u = std::clamp(dot(delta, chord) / (distance * distance), 0.f, 1.f);
                    if (length(delta - chord * u) > (ribbon ? 1.f : 2.5f) * mm) {
                        valid = false;
                        break;
                    }
                }
                if (!valid)
                    break;
                if (j < count)
                    replacement[j - 1] = sample;
                previous = q;
            }
            if (valid) {
                std::copy_n(replacement.begin(), count - 1, controls.begin() + lo + 1);
                break;
            }
        }
    }
    // Handle terminal remainders with their adjacent exterior station.
    // A single exposed tip can be shorter than the physical pitch; move
    // the existing handoff along that same rooted approach, if clear.
    for (unsigned j = join + 1; j < controls.size();) {
        if (length(p(j) - p(j - 1)) >= 2.003f * mm) {
            ++j;
            continue;
        }
        if (j + 1 < controls.size() && barrier_clear(p(j-1), p(j+1)) &&
            length(p(j+1) - p(j-1)) <= 26.f * mm) {
            controls.erase(controls.begin() + j);
        } else if (j > join + 1 && j + 1 == controls.size() && barrier_clear(p(j-2), p(j)) &&
                   length(p(j) - p(j-2)) <= 26.f * mm) {
            controls.erase(controls.begin() + j - 1);
            --j;
        } else if (j == join + 1 && j + 1 == controls.size() && join >= 2) {
            const auto tip = p(j);
            // Move the station up the actual approach to split the last
            // exposed arc. Retain the pin, tip, and master bind station.
            for (unsigned before = join; before-- > 0;) {
                const auto base = p(before);
                const float span = length(tip - base);
                if (span <= 2.3f * mm || span > 29.f * mm || !barrier_clear(base, tip))
                    continue;
                const auto q = mix(tip, base, (2.12f * mm) / span);
                if (length(q - p(join)) > 3.2f * mm || crosses_part(source, p(join), q))
                    continue;
                if (before == 0 && join > 1) {
                    if (!barrier_clear(p(1), q) || length(p(1) - q) < .04f * mm)
                        continue;
                } else if (before + 1 < join) {
                    controls.erase(controls.begin() + before + 1, controls.begin() + join);
                    join = before + 1;
                }
                controls[join].sample.position = q;
                break;
            }
            if (length(controls.back().sample.position - p(join)) < 2.003f * mm) {
                const auto previous = p(join - 1);
                const auto current = p(join);
                const auto back = unit(previous - current);
                const auto offset = current - tip;
                const float radius = 2.05f * mm;
                const float projection = dot(offset, back);
                const float step = std::sqrt(std::max(0.f, projection * projection + radius * radius - dot(offset, offset))) - projection;
                const auto q = current + back * step;
                if (step > 0.f && step + .1f * mm < length(previous - current) &&
                    !crosses_part(source, current, q) && barrier_clear(previous, q) && barrier_clear(q, tip)) {
                    controls[join].sample.position = q;
                } else if (!ribbon) {
                    const auto advance = unit(tip - current);
                    const auto normal = controls.back().sample.outward;
                    auto &terminal = controls.back().sample;
                    const auto component = terminal.support.face >= 0 ? source.faces[terminal.support.face].component : invalid_id;
                    for (float lift : {0.f, .23f, .46f, .70f}) {
                        for (const auto heading : {advance, unit(mix(advance, unit(current - previous), .47f))}) {
                            const auto q = current + unit(heading + normal * lift) * radius;
                            if (length(q - tip) > 1.9f * mm || crosses_part(source, current, q) ||
                                !barrier_clear(current, q) ||
                                !has_exterior_within(source, q, 3.5f * mm, {normal, .15f, component}))
                                continue;
                            terminal.position = q;
                            break;
                        }
                        if (length(terminal.position - current) >= 2.003f * mm)
                            break;
                    }
                }
            }
            j = join + 2;
        } else {
            ++j;
        }
    }
    // A near-terminal bend can block both reallocation and merging. Move
    // the interior station along an adjoining span before re-fairing it.
    for (unsigned j = join + 1; j < controls.size(); ++j) {
        if (length(p(j) - p(j - 1)) >= 2.005f * mm)
            continue;
        for (unsigned k : {j - 1, j}) {
            if (k == 0 || k + 1 == controls.size())
                continue;
            const auto fixed = p(k == j ? k - 1 : k + 1), origin = p(k);
            const auto steer = unit(origin - fixed);
            const auto other = unit(p(k == j ? k + 1 : k - 1) - origin);
            const auto up = controls[k].sample.outward;
            bool moved = false;
            for (auto dir : {steer, unit(steer + other), other, unit(steer + up * .7f), unit(steer - up * .7f)}) {
                const auto offset = origin - fixed;
                const float proj = dot(offset, dir);
                const float step = std::sqrt(std::max(0.f, proj * proj + (2.035f * mm) * (2.035f * mm) -
                                                      dot(offset, offset))) - proj;
                const auto q = origin + dir * step;
                if (step <= 0.f || step > 2.f * mm || crosses_part(source, origin, q) ||
                    !barrier_clear(p(k - 1), q) || !barrier_clear(q, p(k + 1)))
                    continue;
                const float l = length(q - p(k - 1)), r = length(p(k + 1) - q);
                if (l < (k > join ? 2.005f : .18f) * mm || r < (k >= join ? 2.005f : .18f) * mm ||
                    (k > join && l > 25.995f * mm) || (k >= join && r > 25.995f * mm))
                    continue;
                controls[k].sample.position = q;
                moved = true;
                break;
            }
            if (moved)
                break;
        }
    }
    for (unsigned j = join + 1; j < controls.size(); ++j) {
        const auto a = p(j - 1), b = p(j);
        const float chord = length(b - a);
        if (chord <= 26.f * mm)
            continue;
        if (controls.size() >= max_curve_controls) {
            // Give the station to a long chord from a nearby almost
            // straight run. Never remove a control holding a bend.
            unsigned spare = 0;
            float error = (ribbon ? .65f : 2.35f) * mm;
            for (unsigned k = join + 1; k + 1 < controls.size(); ++k) {
                if (k + 1 >= j && k <= j + 1)
                    continue;
                const auto u = p(k) - p(k-1), v = p(k+1) - p(k);
                const auto d = u + v;
                const auto ell = length(d);
                if (ell < 2.01f * mm || ell > 26.f * mm || turning(u, v) > (ribbon ? .26f : .43f))
                    continue;
                const auto offset = length(u - d * (dot(u, d) / (ell * ell)));
                const auto before = k > join + 1 ? p(k - 1) - p(k - 2) : u;
                const auto after = k + 2 < controls.size() ? p(k + 2) - p(k + 1) : v;
                const float old_turn = std::max(turning(before, u), turning(v, after));
                const float new_turn = std::max(turning(before, d), turning(d, after));
                if (offset < error && new_turn <= std::max(.51f, old_turn) &&
                    barrier_clear(p(k - 1), p(k + 1))) {
                    spare = k;
                    error = offset;
                }
            }
            if (!spare)
                continue;
            controls.erase(controls.begin() + spare);
            j -= spare < j;
        }
        if (!barrier_clear(a, b))
            continue;
        const auto &from = controls[j - 1], &to = controls[j];
        const auto middle = DraftPoint{interpolate(from.sample, to.sample, .5f),
            std::lerp(from.radius, to.radius, .5f), std::lerp(from.volume_depth, to.volume_depth, .5f),
            std::lerp(from.stream_u, to.stream_u, .5f)};
        controls.insert(controls.begin() + j, middle);
        --j;
    }
}

void CurveRefiner::fair_residual_bends(unsigned &gather, bool recover, bool ribbon) {
    const auto position = [&](unsigned j) { return controls[j].sample.position; };
    const auto strain = [&](Vec3f p, Vec3f q, Vec3f r, bool tip) {
        const auto incoming = q - p, outgoing = r - q;
        const float radians = turning(incoming, outgoing);
        const float span = length(incoming) + length(outgoing);
        return radians / std::clamp(.5f * (tip ? .126f : .083f) * span / mm, .12f, .70f);
    };
    const bool part_launch = recover && on_part(source, position(0)) &&
        std::abs(source.parting.distance(position(0))) < 23.f * source.frame.scene_mm(1.f);
    for (unsigned k = recover && !ribbon ? 1u : gather + 1; k + 1 < controls.size(); ++k) {
        const bool tip = k >= .78f * (controls.size() - 1);
        float current_strain = strain(position(k - 1), position(k), position(k + 1), tip);
        if (recover && k + 2 < controls.size() && k + 1 >= gather) {
            const auto u = position(k) - position(k - 1);
            const auto v = position(k + 1) - position(k);
            const auto w = position(k + 2) - position(k + 1);
            const float span = length(u) + length(v);
            const float turns = turning(u, v) + turning(v, w);
            const float limit = tip ? 1.605f : 1.183f;
            if (span <= 12.f * mm)
                current_strain = std::max(current_strain, turns / limit);
            if (k + 3 < controls.size() && span + length(w) <= 15.f * mm)
                current_strain = std::max(current_strain, (turns + turning(w, position(k + 3) - position(k + 2))) / limit);
        }
        if (current_strain < (recover ? 1.012f : 1.08f))
            continue;
        bool fitted = false;
        for (unsigned reach : {2u, 3u, 4u, 6u, 8u}) {
            if (reach > 6u && !recover)
                break;
            const unsigned lo = std::max(recover && !ribbon ? 0u : gather, k > reach ? k - reach : 0u);
            const unsigned hi = std::min(k + reach, unsigned(controls.size() - 1));
            if (hi - lo < 2)
                continue;
            const auto start = position(lo), end = position(hi);
            const float span = length(end - start);
            if (span < 4.2f * mm || span > 125.f * mm)
                continue;
            const auto axis = (end - start) * (1.f / span);
            const bool meets_gather = lo < gather && hi > gather;
            const bool keep_gather = lo < gather && hi <= gather;
            const auto entering = lo ? unit(start - position(lo - 1)) :
                unit(mix(unit(position(1) - start), axis, recover ? .72f : 0.f));
            const auto leaving = hi + 1 < controls.size() ? unit(position(hi + 1) - end) :
                unit(mix(unit(end - position(hi - 1)), axis, recover ? .72f : 0.f));
            float old_peak = 0.f;
            for (unsigned j = lo; j <= std::min(hi, unsigned(controls.size() - 2)); ++j)
                if (j)
                    old_peak = std::max(old_peak, strain(position(j - 1), position(j), position(j + 1), tip));
            const float target = std::max(.995f, .81f * old_peak);
            const unsigned old_segments = hi - lo;
            const auto outward = unit(controls[lo].sample.outward + controls[k].sample.outward +
                                      controls[hi].sample.outward);
            struct Fit { float enter, leave, loft, follow; };
            std::array<Fit, 13> fits{{{1.06f, 1.06f, 0.f, .87f}, {.69f, .69f, 0.f, .87f},
                {1.38f, 1.38f, 0.f, .87f}, {.91f, .91f, 2.2f, .87f}, {1.18f, 1.18f, 4.2f, .87f},
                {.91f, .91f, -1.7f, .87f}, {.86f, .86f, 0.f, .50f}, {1.30f, 1.30f, 0.f, .67f},
                {1.05f, .65f, 0.f, .75f}, {.65f, 1.05f, 0.f, .75f}, {.92f, .92f, 0.f, .34f},
                {1.f, 1.f, 0.f, .07f}, {.85f, .85f, 0.f, .78f}}};
            if (recover) {
                // Fit the two independently scaled tangent handles to
                // the measured stations. A single length for both ends
                // overconstrains the join of a shallow arch and steep curl.
                std::array<float, max_curve_controls> abscissa{};
                for (unsigned j = lo + 1; j <= hi; ++j)
                    abscissa[j - lo] = abscissa[j - lo - 1] + length(position(j) - position(j - 1));
                const float arc = abscissa[old_segments];
                const float follow = fits.back().follow;
                const auto enter = unit(mix(axis, entering, follow));
                const auto leave = unit(mix(axis, leaving, follow));
                float xx = .004f, xy = 0.f, yy = .004f, xr = .004f * span, yr = xr;
                for (unsigned j = lo + 1; j < hi; ++j) {
                    const float t = abscissa[j - lo] / arc, u = 1.f - t;
                    const auto l = enter * (u * u * t), r = leave * (-u * t * t);
                    const auto rest = position(j) - mix(start, end, t * t * (3.f - 2.f * t));
                    xx += dot(l, l);
                    xy += dot(l, r);
                    yy += dot(r, r);
                    xr += dot(l, rest);
                    yr += dot(r, rest);
                }
                const float area = (xx * yy - xy * xy) * span;
                fits.back().enter = std::clamp((yy * xr - xy * yr) / area, .30f, 1.85f);
                fits.back().leave = std::clamp((xx * yr - xy * xr) / area, .30f, 1.85f);
            }
            for (unsigned fit_index = 0; fit_index < (recover ? fits.size() + 2u : 6u); ++fit_index) {
                const bool joined_arcs = fit_index >= fits.size();
                const auto &fit = fits[std::min<std::size_t>(fit_index, fits.size() - 1)];
                const float follow = joined_arcs ? (fit_index == fits.size() ? .92f : .67f) : fit.follow;
                const auto entrance = unit(mix(axis, entering, follow));
                const auto exit = unit(mix(axis, leaving, follow));
                const auto d0 = entrance * (fit.enter * span);
                const auto d1 = exit * (fit.leave * span);
                const auto construct = [&] {
                    if (!joined_arcs)
                        return std::array{CircularSpan(start, axis, end), CircularSpan(end, axis * -1.f, start)};
                    const auto displacement = end - start;
                    const float b = dot(displacement, entrance + exit);
                    const float a = 2.f * (1.f - std::clamp(dot(entrance, exit), -1.f, 1.f));
                    const float d = span * span / std::max(1e-8f, b + std::sqrt(b * b + a * span * span));
                    const auto middle = mix(start + entrance * d, end - exit * d, .5f);
                    return std::array{CircularSpan(start, entrance, middle), CircularSpan(end, exit * -1.f, middle)};
                };
                const auto spans = construct();
                const float biarc = spans[0].arc + spans[1].arc;
                if (joined_arcs && (spans[0].arc <= 0.f || spans[1].arc <= 0.f || biarc > 2.2f * span ||
                    std::max(spans[0].sweep, spans[1].sweep) > 3.15f))
                    continue;
                const auto evaluate = [&](float t) {
                    if (joined_arcs) {
                        const float station = t * biarc;
                        return station <= spans[0].arc ? spans[0].at(station / spans[0].arc) :
                            spans[1].at((biarc - station) / spans[1].arc);
                    }
                    const float u = 1.f - t, shoulder = t * u;
                    const float blend = recover ? t * t * (3.f - 2.f * t) : ease(t);
                    return mix(start, end, blend) + (d0 * u - d1 * t) * shoulder +
                           outward * (fit.loft * mm * 16.f * shoulder * shoulder);
                };
                // Use physical arc stations on the cubic. Uniform t
                // under-samples the curve where its speed is highest.
                constexpr unsigned probe = 20;
                std::array<float, probe + 1> arclength{}, density{};
                auto last = start;
                auto heading = unit(d0);
                float gather_arc = 0.f, gather_gap = INFINITY;
                for (unsigned i = 1; i <= probe; ++i) {
                    const auto q = evaluate(float(i) / probe);
                    const auto chord = q - last;
                    const float step = length(chord);
                    const float turn = turning(heading, chord);
                    arclength[i] = arclength[i - 1] + step;
                    density[i] = density[i - 1] + std::max(step, turn * (23.f * mm));
                    heading = unit(chord);
                    if (meets_gather) {
                        const auto delta = position(gather) - last;
                        const float t = std::clamp(dot(delta, chord) / std::max(1e-16f, dot(chord, chord)), 0.f, 1.f);
                        const float gap = length(delta - chord * t);
                        if (gap < gather_gap) {
                            gather_gap = gap;
                            gather_arc = std::lerp(arclength[i - 1], arclength[i], t);
                        }
                    }
                    last = q;
                }
                const auto distance = arclength.back();
                if (meets_gather && recover && lo == 0 && distance >= 5.7f * mm)
                    gather_arc = std::clamp(gather_arc, 2.1f * mm, distance - 2.35f * mm);
                if (meets_gather && (gather_gap > 4.5f * mm || gather_arc < .85f * mm ||
                                      distance - gather_arc < 2.13f * mm))
                    continue;
                const unsigned fewest = std::max(2u, unsigned(std::ceil(distance / (25.8f * mm))));
                const unsigned most = std::min<unsigned>({14u, unsigned(distance / (2.1f * mm)),
                    unsigned(max_curve_controls + old_segments - controls.size())});
                if (fewest > most)
                    continue;
                const std::array<unsigned, 6> counts{
                    std::clamp(old_segments, fewest, most),
                    std::clamp(unsigned(std::ceil(distance / (11.f * mm))), fewest, most),
                    std::clamp(old_segments + 2, fewest, most), fewest,
                    std::clamp(unsigned(std::ceil(density.back() / (9.0f * mm))), fewest, most),
                    std::clamp(unsigned(std::ceil(density.back() / (6.5f * mm))), fewest, most)};
                for (unsigned plan = 0; plan < (recover ? counts.size() : 4u); ++plan) {
                    const unsigned segments = counts[plan];
                    const auto &stations = plan < 4u ? arclength : density;
                    const auto total = stations.back();
                    auto gather_station = gather_arc;
                    if (meets_gather && plan >= 4u) {
                        const auto right = std::upper_bound(arclength.begin(), arclength.end(), gather_arc);
                        const auto i = std::min<unsigned>(unsigned(right - arclength.begin()), probe);
                        const auto t = (gather_arc - arclength[i - 1]) / std::max(1e-8f, arclength[i] - arclength[i - 1]);
                        gather_station = std::lerp(density[i - 1], density[i], t);
                    }
                    std::array<DraftPoint, 14> interior;
                    const auto sample_position = [&](float j, unsigned &cursor) {
                        const float station = j * total / segments;
                        while (cursor < probe && stations[cursor] < station)
                            ++cursor;
                        const float u = (station - stations[cursor - 1]) /
                            std::max(stations[cursor] - stations[cursor - 1], 1e-9f);
                        return evaluate((float(cursor - 1) + u) / probe);
                    };
                    if (keep_gather && segments != old_segments)
                        continue;
                    unsigned gather_sample = 0;
                    if (meets_gather) {
                        // Keep the master launch station while replacing
                        // clustered scalp samples by arc-length stations.
                        const unsigned min_prefix = std::max(1u, 2u - std::min(2u, lo));
                        const unsigned max_prefix = std::min(max_gather_controls - lo, segments - 1);
                        if (min_prefix > max_prefix)
                            continue;
                        gather_sample = std::clamp(unsigned(std::round(segments * gather_station / total)),
                                                   min_prefix, max_prefix);
                    }
                    const unsigned new_gather = meets_gather ? lo + gather_sample : gather;
                    unsigned cursor = 1;
                    auto previous = start, before = lo ? position(lo - 1) : start;
                    bool supported = true;
                    for (unsigned j = 1; j <= segments; ++j) {
                        const float at = !meets_gather ? float(j) : j <= gather_sample ?
                            (gather_station / total) * (float(j) / gather_sample) * segments :
                            std::lerp(gather_station / total, 1.f,
                                      float(j - gather_sample) / (segments - gather_sample)) * segments;
                        const auto q = j == segments ? end : sample_position(at, cursor);
                        const float chord = length(q - previous);
                        const bool exterior = lo + j > new_gather;
                        if (chord < (exterior || !recover ? 2.006f : .85f) * mm || chord > 26.f * mm ||
                            ((lo || j > 1) && strain(before, previous, q, tip) > target) || crosses_part(source, previous, q)) {
                            supported = false;
                            break;
                        }
                        if (j != segments) {
                            float step = INFINITY, fraction = 0.f;
                            unsigned edge = lo;
                            for (unsigned e = lo; e < hi; ++e) {
                                const auto from = position(e), v = position(e + 1) - from;
                                const float u = std::clamp(dot(q - from, v) / std::max(dot(v, v), 1e-12f), 0.f, 1.f);
                                const float gap = length(q - (from + v * u));
                                if (gap < step) {
                                    edge = e;
                                    fraction = u;
                                    step = gap;
                                }
                            }
                            const auto &l = controls[edge], &r = controls[edge + 1];
                            auto sample = interpolate(l.sample, r.sample, fraction);
                            const bool part_prefix = part_launch && lo + j <= new_gather;
                            const float lateral = ribbon ? 2.5f : part_prefix ? 4.5f : 9.f;
                            const float normal = ribbon ? 1.65f : part_prefix ? 2.5f : 6.2f;
                            if (step > lateral * mm || std::abs(dot(q - sample.position, sample.outward)) > normal * mm ||
                                (step > 3.6f * mm && sample.support.face >= 0 &&
                                 !has_exterior_within(source, q, 9.f * mm,
                                     {sample.outward, .12f, source.faces[sample.support.face].component}))) {
                                supported = false;
                                break;
                            }
                            sample.position = q;
                            const float stream = keep_gather ? controls[lo + j].stream_u : !meets_gather ?
                                std::lerp(controls[lo].stream_u, controls[hi].stream_u, float(j) / segments) :
                                j <= gather_sample ? std::lerp(controls[lo].stream_u, controls[gather].stream_u,
                                                              float(j) / gather_sample) :
                                std::lerp(controls[gather].stream_u, controls[hi].stream_u,
                                          float(j - gather_sample) / (segments - gather_sample));
                            interior[j - 1] = {sample, std::lerp(l.radius, r.radius, fraction),
                                std::lerp(l.volume_depth, r.volume_depth, fraction), stream};
                        }
                        before = previous;
                        previous = q;
                    }
                    if (!supported || (hi + 1 < controls.size() && strain(before, end, position(hi + 1), tip) > target))
                        continue;
                    previous = start;
                    for (unsigned j = 1; j <= segments; ++j) {
                        const auto q = j == segments ? end : interior[j - 1].sample.position;
                        if (!barrier_clear(previous, q) || (part_launch && lo + j <= new_gather &&
                            !scalp_approach_supported(source, previous, q))) {
                            supported = false;
                            break;
                        }
                        previous = q;
                    }
                    if (!supported)
                        continue;
                    if (recover) {
                        // Keep the reverse envelope as well. A candidate
                        // cannot shortcut a tight loop just because its
                        // new stations happen to be close to one wall.
                        const float room = (ribbon ? 1.5f : 5.6f) * mm;
                        for (unsigned j = lo + 1; supported && j < hi; ++j) {
                            const auto original = position(j);
                            float nearest = INFINITY;
                            auto left = start;
                            for (unsigned v = 1; v <= segments; ++v) {
                                const auto right = v == segments ? end : interior[v - 1].sample.position;
                                const auto d = right - left;
                                const float t = std::clamp(dot(original - left, d) / std::max(dot(d, d), 1e-16f), 0.f, 1.f);
                                nearest = std::min(nearest, length(original - (left + d * t)));
                                left = right;
                            }
                            supported = nearest <= room;
                        }
                        if (!supported)
                            continue;
                    }
                    if (preserve_return_support && lo + segments >= new_gather + 1) {
                        const auto added = segments - 1;
                        const auto size = unsigned(controls.size()) - (hi - lo - 1) + added;
                        const auto trial = [&](unsigned j) {
                            if (j <= lo)
                                return position(j);
                            if (j < lo + segments)
                                return interior[j - lo - 1].sample.position;
                            return position(j - (lo + segments) + hi);
                        };
                        compact_returns(size, new_gather, mm, trial, [&](unsigned left, unsigned right, float, float) {
                            for (unsigned j = std::max(lo + 1, left); supported && j <= std::min(right, lo + added); ++j) {
                                const auto &knot = interior[j - lo - 1];
                                const auto anchor = at_stream(controls, knot.stream_u).sample.position;
                                const auto seat = nearest_exterior(source, anchor, 12.f * mm);
                                if (seat)
                                    supported = return_supported(trial(j), std::max(1.8f * mm, seat->distance + .55f * mm));
                            }
                        });
                        if (!supported)
                            continue;
                    }
                    controls.erase(controls.begin() + lo + 1, controls.begin() + hi);
                    controls.insert(controls.begin() + lo + 1, interior.begin(), interior.begin() + segments - 1);
                    gather = new_gather;
                    k = std::min(k, lo + segments - 1);
                    fitted = true;
                    break;
                }
                if (fitted)
                    break;
            }
            if (fitted)
                break;
        }
    }
}

void CurveRefiner::redistribute_long_strand(unsigned join, bool ribbon) {
    bool needs_stations = false;
    for (unsigned j = join + 1; j < controls.size(); ++j)
        needs_stations |= length(controls[j].sample.position - controls[j - 1].sample.position) > 26.f * mm;
    if (!needs_stations)
        return;
    const auto section = std::span<const DraftPoint>(controls).subspan(join);
    arc.set(section);
    const float total = arc.distance.back();
    const unsigned count = max_curve_controls - join - 1;
    if (total > 25.96f * mm * count)
        return;
    measure.resize(section.size());
    for (float emphasis : {1.f, .62f, .25f, 0.f}) {
        measure.front() = 0.f;
        for (unsigned j = 1; j < section.size(); ++j) {
            const auto before = section[j - 1].sample.position, after = section[j].sample.position;
            const float angular = j + 1 < section.size() ?
                turning(after - before, section[j + 1].sample.position - after) : 0.f;
            measure[j] = measure[j - 1] + (arc.distance[j] - arc.distance[j - 1]) +
                emphasis * angular * (26.f * mm);
        }
        std::array<DraftPoint, max_curve_controls> stations;
        float prior = 0.f;
        std::size_t density = 1, edge = 0;
        auto previous = section.front().sample.position;
        bool valid = true;
        for (unsigned i = 1; i <= count; ++i) {
            const float target = measure.back() * float(i) / count;
            while (density + 1 < measure.size() && measure[density] < target)
                ++density;
            const float u = (target - measure[density - 1]) / std::max(measure[density] - measure[density - 1], 1e-9f);
            const float preferred = std::lerp(arc.distance[density - 1], arc.distance[density], u);
            const float lo = std::max(prior + 2.03f * mm, total - (count - i) * (25.96f * mm));
            const float hi = std::min(prior + 25.96f * mm, total - (count - i) * (2.03f * mm));
            if (lo > hi + 1e-6f * mm) {
                valid = false;
                break;
            }
            const float station = i == count ? total : std::clamp(preferred, std::min(lo, hi), hi);
            const auto before = edge;
            auto sample = i == count ? section.back() : arc.sample_at(section, station, edge);
            if (i == count)
                edge = section.size() - 1;
            const auto q = sample.sample.position, delta = q - previous;
            const float span = length(delta);
            if (span < 2.004f * mm || span > 26.f * mm || !barrier_clear(previous, q) ||
                crosses_part(source, previous, q)) {
                valid = false;
                break;
            }
            for (std::size_t j = before + 1; j <= edge; ++j) {
                const auto position = section[j].sample.position - previous;
                const float u = std::clamp(dot(position, delta) / (span * span), 0.f, 1.f);
                if (length(position - delta * u) > (ribbon ? 1.f : 3.8f) * mm) {
                    valid = false;
                    break;
                }
            }
            if (!valid)
                break;
            stations[i - 1] = sample;
            previous = q;
            prior = station;
        }
        if (!valid)
            continue;
        controls.resize(join + 1);
        controls.insert(controls.end(), stations.begin(), stations.begin() + count);
        return;
    }
}

void CurveRefiner::relax_emitted_bends(unsigned gather, bool ribbon, bool recover) {
    if (controls.size() < 3)
        return;
    const unsigned last = unsigned(controls.size() - 1);
    const unsigned first_ext = std::max(1u, gather - 1);
    const bool launch = source.parting.split() && on_part(source, controls.front().sample.position) &&
        std::abs(source.parting.distance(controls.front().sample.position)) < 23.f * source.frame.scene_mm(1.f);
    const float inverse_mm = 1.f / mm;
    std::array<Vec3f, max_curve_controls> position, original, previous;
    for (unsigned j = 0; j <= last; ++j)
        position[j] = original[j] = controls[j].sample.position * inverse_mm;
    const auto span = [&](unsigned edge) { return length(position[edge + 1] - position[edge]); };
    const auto distal = [&](unsigned j) { return j >= .78f * last; };
    const auto cap = [&](unsigned j, float mean) {
        return j < first_ext ? .716f : std::min(.716f, (distal(j) ? .134f : .087f) * mean);
    };
    const auto bend = [&](unsigned j) {
        return j >= first_ext && j < last ? turning(position[j] - position[j - 1], position[j + 1] - position[j]) : 0.f;
    };
    const auto energy = [&] {
        float strain = 0.f;
        const auto add = [&](float violation) { strain += std::max(0.f, violation) * std::max(0.f, violation); };
        for (unsigned j = 1; j < last; ++j) {
            const float chord = span(j), prior = span(j - 1);
            const float turn = turning(position[j] - position[j - 1], position[j + 1] - position[j]);
            add(turn - cap(j, .5f * (chord + prior)));
            add(1.7f * (turn - .716f));
            if (prior + chord <= 12.f)
                add(bend(j) + bend(j + 1) - (distal(j) ? 1.565f : 1.145f));
            if (j + 2 <= last && prior + chord + span(j + 1) <= 15.f)
                add(bend(j) + bend(j + 1) + bend(j + 2) - (distal(j) ? 1.565f : 1.145f));
        }
        for (unsigned j = gather; j < last; ++j) {
            add(.45f * (2.008f - span(j)));
            add(.45f * (span(j) - 25.995f));
        }
        return strain;
    };
    float strain = energy();
    if (strain < 1e-6f)
        return;
    std::array<float, max_curve_controls> support_radius{};
    support_radius.fill(9.f * mm);
    std::array<float, max_curve_controls> return_support{};
    if (preserve_return_support)
        return_support_reaches(source, controls, gather, mm, return_support);
    const auto mobility = [&](unsigned j) {
        if (j == 0 || j == last)
            return 0.f;
        return j <= gather && launch ? .45f : 1.f;
    };
    const auto move = [&](unsigned j, Vec3f delta) {
        const auto &anchor = controls[j].sample;
        auto displacement = position[j] + delta - original[j];
        const float reach = ribbon ? 2.8f : j <= gather && launch ? 3.5f : 15.f;
        const float normal_reach = ribbon ? 1.7f : j <= gather && launch ? 1.8f : recover ? 8.f : 6.1f;
        const float normal = dot(displacement, anchor.outward);
        displacement = displacement + anchor.outward * (std::clamp(normal, -normal_reach, normal_reach) - normal);
        position[j] = original[j] + displacement * std::min(1.f, reach / std::max(1e-6f, length(displacement)));
    };
    // A turn window couples at most five controls. The least-squares
    // system is banded even with all angle, curvature and length terms.
    constexpr unsigned half_band = 14;
    constexpr unsigned components = 3 * (max_curve_controls - 2);
    using Band = std::array<float, half_band + 1>;
    std::array<Band, components> stiffness;
    std::array<float, components> force;
    const unsigned unknowns = 3 * (last - 1);
    const auto constraint = [&](unsigned first, std::span<const Vec3f> gradient, float error, float weight = 1.f) {
        if (error < -.012f)
            return;
        std::array<float, 15> row{};
        const unsigned start = std::max(1u, first), end = std::min(last, first + unsigned(gradient.size()));
        for (unsigned j = start; j < end; ++j) {
            const auto g = gradient[j - first];
            const unsigned k = 3 * (j - start);
            row[k] = g.x;
            row[k + 1] = g.y;
            row[k + 2] = g.z;
        }
        const unsigned base = 3 * (start - 1);
        for (unsigned j = 0; j < 3 * (end - start); ++j) {
            const float weighted = row[j] * (weight * (1.f + 2.f * error * error));
            force[base + j] -= weighted * std::max(0.f, error);
            for (unsigned k = 0; k <= j; ++k)
                stiffness[base + j][j - k] += weighted * row[k];
        }
    };
    const auto solve = [&] {
        for (unsigned j = 0; j < unknowns; ++j) {
            const auto first = j > half_band ? j - half_band : 0u;
            auto &row = stiffness[j];
            for (unsigned k = first; k < j; ++k) {
                float value = row[j - k];
                const auto &other = stiffness[k];
                for (unsigned l = first; l < k; ++l)
                    value -= row[j - l] * other[k - l];
                row[j - k] = value / other[0];
                row[0] -= row[j - k] * row[j - k];
                force[j] -= row[j - k] * force[k];
            }
            row[0] = std::sqrt(std::max(1e-12f, row[0]));
            force[j] /= row[0];
        }
        for (unsigned j = unknowns; j-- > 0;) {
            for (unsigned k = j + 1; k < std::min(unknowns, j + half_band + 1); ++k)
                force[j] -= stiffness[k][k - j] * force[k];
            force[j] /= stiffness[j][0];
        }
    };
    const auto add_bend = [&](unsigned j, std::span<Vec3f, 3> gradient, bool physical_cap) {
        const auto u = position[j] - position[j - 1], v = position[j + 1] - position[j];
        const float h = std::max(.05f, length(u)), l = std::max(.05f, length(v));
        const auto t = u * (1.f / h), w = v * (1.f / l);
        const float turn = turning(t, w), c = dot(t, w), s = std::max(.03f, std::sin(turn));
        const float slope = j >= first_ext && physical_cap && cap(j, .5f * (h + l)) < .716f ?
            .5f * (distal(j) ? .134f : .087f) : 0.f;
        const auto a = (t * c - w) * (1.f / (s * h)) - t * slope;
        const auto b = (w * c - t) * (1.f / (s * l)) - w * slope;
        gradient[0] = gradient[0] - a;
        gradient[1] = gradient[1] + a - b;
        gradient[2] = gradient[2] + b;
        return physical_cap ? turn - cap(j, .5f * (h + l)) : turn;
    };
    const auto admissible = [&](unsigned j) {
        const auto chord = span(j);
        const auto prior = length(previous[j + 1] - previous[j]);
        if (j >= gather && (chord < std::min(2.004f, prior) || chord > std::max(25.9995f, prior)))
            return false;
        if (j < gather && chord < std::min(.20f, prior))
            return false;
        if (length(position[j] - previous[j]) < .001f && length(position[j + 1] - previous[j + 1]) < .001f)
            return true;
        const auto p = position[j] * mm, q = position[j + 1] * mm;
        const auto &seat = controls[j + 1].sample;
        if (!barrier_clear(p, q) || crosses_part(source, seat.position, q) ||
            !return_supported(p, return_support[j]) || !return_supported(q, return_support[j + 1]))
            return false;
        if (j < gather || seat.support.face < 0 || length(position[j + 1] - original[j + 1]) <= 3.8f)
            return true;
        const SurfaceFilter filter{seat.outward, .18f, source.faces[seat.support.face].component};
        auto &reach = support_radius[j + 1];
        bool within = has_exterior_within(source, q, reach, filter);
        if (!within && reach == 9.f * mm) {
            const auto original_support = nearest_exterior(source, seat.position, 22.f * mm, filter);
            reach = original_support ? std::max(9.001f * mm, original_support->distance + 2.7f * mm) : 9.001f * mm;
            within = has_exterior_within(source, q, reach, filter);
        }
        return within &&
            (reach <= 11.f * mm || source_span_supported(source, p, q, reach, filter.component));
    };
    const auto project_chords = [&] {
        for (unsigned pass = 0; pass < 4; ++pass)
            for (unsigned i = gather; i < last; ++i) {
                const unsigned j = pass % 2 ? last + gather - 1 - i : i;
                const auto chord = position[j + 1] - position[j];
                const auto distance = length(chord);
                const float correction = distance - std::clamp(distance, 2.008f, 25.995f);
                if (correction == 0.f)
                    continue;
                const float left = mobility(j), right = mobility(j + 1);
                const auto shift = chord * (correction / (std::max(.02f, distance) * (left + right)));
                if (left > 0.f)
                    move(j, shift * left);
                if (right > 0.f)
                    move(j + 1, shift * -right);
            }
    };
    const auto slide_contacts = [&] {
        for (unsigned pass = 0; pass < 2; ++pass) {
            for (unsigned j = 0; j < last; ++j) {
                if (length(position[j] - previous[j]) < .03f && length(position[j + 1] - previous[j + 1]) < .03f)
                    continue;
                const auto from = position[j] * mm, to = position[j + 1] * mm;
                const auto chord = to - from;
                const auto len = length(chord);
                const auto eps = std::min(.0008f * len, .025f * mm);
                if (len < .09f * mm)
                    continue;
                const auto axis = chord * (1.f / len);
                const auto hit = ray_cast(source.mesh, source.cavity_barrier_bvh, from + axis * eps, axis, len - 2.f * eps);
                if (!hit)
                    continue;
                const auto contact = hit->position * inverse_mm;
                const auto middle = mix(previous[j], previous[j + 1], std::clamp((hit->distance + eps) / len, 0.f, 1.f));
                const auto normal = hit->normal * std::copysign(1.f, dot(middle - contact, hit->normal));
                for (unsigned k : {j, j + 1}) {
                    if (!mobility(k))
                        continue;
                    const float depth = dot(position[k] - contact, normal);
                    if (depth < .08f && depth >= -4.f)
                        move(k, normal * (.08f - depth));
                }
            }
        }
    };
    for (unsigned pass = 0; pass < refinement_iterations + 2; ++pass) {
        previous = position;
        for (unsigned j = 0; j < unknowns; ++j) {
            stiffness[j].fill(0.f);
            stiffness[j][0] = .00065f / mobility(j / 3 + 1);
            force[j] = 0.f;
        }
        for (unsigned j = 1; j < last; ++j) {
            std::array<Vec3f, 3> gradient{};
            const auto error = add_bend(j, gradient, true);
            constraint(j - 1, gradient, error);
            if (bend(j) > .70f || j < first_ext) {
                std::array<Vec3f, 3> angle_gradient{};
                const auto angle = add_bend(j, angle_gradient, false);
                constraint(j - 1, angle_gradient, angle - .716f, 2.5f);
            }
            const float pair = span(j - 1) + span(j);
            for (unsigned bends = 2; bends <= 3; ++bends) {
                if (j + bends - 2 >= last || pair + (bends == 3 ? span(j + 1) : 0.f) > (bends == 2 ? 12.f : 15.f))
                    continue;
                float excess = distal(j) ? -1.565f : -1.145f;
                std::array<Vec3f, 5> window{};
                for (unsigned k = 0; k < bends && j + k < last; ++k)
                    if (j + k >= first_ext)
                        excess += add_bend(j + k, std::span<Vec3f, 3>(window.data() + k, 3), false);
                constraint(j - 1, std::span(window).first(std::min(bends + 2, last + 2 - j)), excess);
            }
        }
        for (unsigned j = gather; j < last; ++j) {
            const auto chord = position[j + 1] - position[j];
            const float distance = length(chord);
            const auto direction = unit(chord);
            if (distance < 2.35f)
                constraint(j, std::array{direction, direction * -1.f}, std::max(0.f, 2.06f - distance), .16f);
            if (distance > 25.62f)
                constraint(j, std::array{direction * -1.f, direction}, std::max(0.f, distance - 25.95f), .16f);
        }
        solve();
        bool accepted = false;
        for (const auto step : {1.f, .52f, .24f, .10f}) {
            position = previous;
            for (unsigned j = 1; j < last; ++j) {
                const unsigned k = 3 * (j - 1);
                const Vec3f delta{force[k], force[k + 1], force[k + 2]};
                move(j, delta * (step * std::min(1.f, 7.f / std::max(.01f, length(delta)))));
            }
            if (recover)
                slide_contacts();
            project_chords();
            // An immovable edge at a cut must not prevent improving a
            // disjoint bend on the same long curl.
            bool restored;
            do {
                restored = false;
                for (unsigned j = 0; j < last; ++j) {
                    const bool moved = length(position[j] - previous[j]) > 1e-5f ||
                                       length(position[j + 1] - previous[j + 1]) > 1e-5f;
                    if (moved && !admissible(j)) {
                        position[j] = previous[j];
                        position[j + 1] = previous[j + 1];
                        restored = true;
                    }
                }
            } while (restored);
            const auto error = energy();
            if (error < strain - 1e-7f) {
                strain = error;
                accepted = true;
                break;
            }
        }
        if (!accepted) {
            position = previous;
            if (!recover)
                break;
            for (unsigned k = 1; k < last; ++k) {
                const unsigned j = pass % 2 ? last - k : k;
                const unsigned at = 3 * (j - 1);
                const auto normal = controls[j].sample.outward;
                const Vec3f delta{force[at], force[at + 1], force[at + 2]};
                if (length(delta) < .001f)
                    continue;
                const auto toward = delta * std::min(1.f, 5.f / length(delta));
                const auto tangent = toward - normal * dot(toward, normal);
                for (const auto motion : {toward * .45f, tangent * .75f, toward * .14f, tangent * .20f}) {
                    move(j, motion);
                    if (admissible(j - 1) && admissible(j)) {
                        const auto error = energy();
                        if (error + 1e-7f < strain) {
                            strain = error;
                            accepted = true;
                            previous[j] = position[j];
                            break;
                        }
                    }
                    position[j] = previous[j];
                }
            }
            if (!accepted)
                break;
        }
        if (strain < 1e-6f)
            break;
    }
    for (unsigned j = 1; j < last; ++j)
        if (length(position[j] - original[j]) >= .001f)
            controls[j].sample.position = position[j] * mm;
}

unsigned CurveRefiner::roll_part_launch(const DraftCurve &curve, unsigned gather) {
    const auto &part = source.parting;
    if (!part.split() || curve.stem_routed || curve.braid_bundle >= 0 ||
        curve.updo_region == MTG_UPDO_COIL || curve.updo_region == MTG_UPDO_CAP)
        return gather;
    const auto root = controls.front();
    const auto p = root.sample.position;
    const float scene_mm = source.frame.scene_mm(1.f);
    const float bank_distance = part.distance(p);
    const float from_end = std::min(p.x - part.knots.front().x, part.knots.back().x - p.x);
    const float end_weight = ease((from_end + 8.f * mm) / (16.f * mm));
    const float blend = end_weight * ease((17.f * mm - std::abs(bank_distance)) / (10.f * mm));
    if (end_weight < .12f || std::abs(bank_distance) > 37.f * mm ||
        p.z < part.at(p.x).z - 25.f * mm || p.z > part.at(p.x).z + 5.f * mm)
        return gather;
    unsigned resume = 0;
    const float root_side = std::copysign(1.f, bank_distance);
    // A trace can climb back to the seam, double over, and then follow
    // the same bank downhill. Join the descending stroke directly when
    // the two arms are close and the turn runs back into the part.
    for (unsigned k = gather + 1; k + 3 < std::min(gather + 12, unsigned(controls.size())); ++k) {
        const auto u = controls[k - 1].sample.position;
        const auto q = controls[k].sample.position;
        const auto v = controls[k + 2].sample.position;
        const float bend = root_side * part.distance(q);
        if ((!on_part(source, q) && q.z < p.z) || std::abs(bend) > 12.f * mm ||
            std::min(root_side * part.distance(u), root_side * part.distance(v)) < bend + 5.f * mm ||
            dot(unit(q - u), unit(v - q)) > -.45f)
            continue;
        resume = k + 2;
        break;
    }
    if (!resume && blend < .12f)
        return gather;

    const float tangent_probe = 5.f * scene_mm;
    const float slope = (part.at(p.x + tangent_probe).y - part.at(p.x - tangent_probe).y) /
        (2.f * tangent_probe);
    const auto seam_axis = unit(Vec3f{1.f, slope, 0.f});
    const auto transverse = Vec3f{-seam_axis.y, seam_axis.x, 0.f};
    const auto &scalp = source.scalp;
    const auto &bounds = scalp.bvh.nodes.front().bounds;
    const float ray_top = bounds.max.z + scene_mm;
    const auto above_scalp = [&](Vec3f q) {
        const auto skin = ray_cast(scalp.mesh, scalp.bvh, {q.x, q.y, ray_top}, {0.f, 0.f, -1.f},
                                   ray_top - bounds.min.z + scene_mm);
        return !skin || q.z >= skin->position.z - .16f * scene_mm;
    };
    const auto gather_u = controls[gather].stream_u;
    const unsigned first_exit = resume ? resume : gather;
    for (unsigned exit = first_exit; exit <= first_exit + 2 && exit + 2 < controls.size(); ++exit) {
        const auto end = controls[exit];
        const auto q = end.sample.position;
        const auto delta = q - p;
        const auto span = length(delta);
        if (span > 37.f * mm)
            break;
        const auto forward = unit(controls[exit + 1].sample.position - q);
        const float side = std::copysign(1.f, part.distance(q));
        const auto away = transverse * side;
        const float across = dot(delta, away);
        if (span < 6.f * mm || (!resume && across < .30f * span) || dot(delta, forward) < .34f * span ||
            side * bank_distance < -4.5f * scene_mm || (resume && side != root_side))
            continue;
        // On a source-fitted bed, lean toward the shoulder in proportion to
        // its transverse run. Keep the steeper lift for skin pins and returns.
        const float follow = std::clamp(dot(delta, seam_axis) / span, -.55f, .55f);
        const float lean = source.source_fitted_bed() && !resume ? .65f * across / span : .13f;
        const auto raise = unit(Vec3f{0.f, 0.f, 1.f} + away * lean + seam_axis * (.32f * follow));
        const float lift = std::clamp(.48f * across + .32f * std::max(0.f, delta.z), 3.f * mm, 12.f * mm);
        const auto first = p + raise * lift;
        const auto last = q - forward * (.38f * span);
        if (dot(last - first, away) < 0.f || dot(q - last, away) < -.12f * span)
            continue;
        const auto evaluate = [&](float t) {
            const float u = 1.f - t;
            return p * (u * u * u) + first * (3.f * u * u * t) + last * (3.f * u * t * t) + q * (t * t * t);
        };
        const auto axis_at = [&](float t) {
            const float u = 1.f - t;
            return unit((first - p) * (u * u) + (last - first) * (2.f * u * t) + (q - last) * (t * t));
        };
        constexpr unsigned probes = 20;
        std::array<float, probes + 1> metric{};
        auto previous = p;
        auto tangent = axis_at(0.f);
        for (unsigned j = 1; j <= probes; ++j) {
            const float t = float(j) / probes;
            const auto point = evaluate(t), heading = axis_at(t);
            metric[j] = metric[j - 1] + std::max(length(point - previous) / (5.2f * mm),
                                                 turning(tangent, heading) / .38f);
            previous = point;
            tangent = heading;
        }
        const unsigned samples = std::clamp(unsigned(std::ceil(metric.back())), 4u, 8u);
        if (samples + controls.size() - exit > max_curve_controls)
            continue;
        std::array<DraftPoint, max_gather_controls + 1> launch;
        launch.front() = root;
        launch[samples] = end;
        launch[samples].stream_u = gather_u;
        bool clear = true;
        float furthest = side * bank_distance;
        unsigned cursor = 1;
        for (unsigned i = 1; i <= samples; ++i) {
            const float measure = metric.back() * float(i) / samples;
            while (cursor < probes && metric[cursor] < measure)
                ++cursor;
            const float t = i == samples ? 1.f : (float(cursor - 1) +
                (measure - metric[cursor - 1]) / std::max(metric[cursor] - metric[cursor - 1], 1e-8f)) / probes;
            const auto arch = evaluate(t);
            const float station = t * end.stream_u;
            const auto next = std::lower_bound(controls.begin() + 1, controls.begin() + exit + 1, station,
                [](const DraftPoint &a, float s) { return a.stream_u < s; });
            const auto &right = next == controls.begin() + exit + 1 ? end : *next;
            const auto &left = *(next - 1);
            const float alpha = std::clamp((station - left.stream_u) /
                std::max(right.stream_u - left.stream_u, 1e-8f), 0.f, 1.f);
            const auto authored = interpolate(left.sample, right.sample, alpha);
            const auto v = i == samples ? q : mix(authored.position, arch, resume ? 1.f : blend);
            const auto previous = launch[i - 1].sample.position;
            const float signed_distance = side * part.distance(v);
            if (length(v - previous) < 1.65f * mm || signed_distance < furthest - .85f * scene_mm || !above_scalp(v) ||
                !above_scalp(mix(previous, v, .5f)) || !barrier_clear(previous, v) ||
                !exterior_edit_supported(source, previous, v, mm, false) ||
                (resume ? !scalp_approach_supported(source, previous, v) :
                          length(v - authored.position) > 6.f * mm)) {
                clear = false;
                break;
            }
            furthest = std::max(furthest, signed_distance);
            if (i < samples) {
                auto sample = authored;
                sample.position = v;
                launch[i] = {sample, std::lerp(left.radius, right.radius, alpha),
                             std::lerp(root.volume_depth, end.volume_depth, t), t * gather_u};
            }
        }
        if (!clear)
            continue;
        if (exit != gather) {
            for (unsigned i = exit + 1; i < controls.size(); ++i) {
                const float t = (controls[i].stream_u - end.stream_u) / (1.f - end.stream_u);
                controls[i].stream_u = std::lerp(gather_u, 1.f, t);
            }
        }
        controls.erase(controls.begin(), controls.begin() + exit + 1);
        controls.insert(controls.begin(), launch.begin(), launch.begin() + samples + 1);
        return samples;
    }
    return gather;
}

void CurveRefiner::round_supported_corners(unsigned &gather, bool ribbon) {
    for (unsigned j = 1; j + 1 < controls.size(); ++j) {
        const auto before = controls[j - 1], pivot = controls[j], after = controls[j + 1];
        const auto p = before.sample.position, q = pivot.sample.position, r = after.sample.position;
        const auto u = unit(q - p), v = unit(r - q);
        const float turn = turning(u, v);
        if (turn <= .708f || turn >= 2.85f)
            continue;
        const bool approaches = j <= gather;
        const bool bind = j == gather;
        const float peak_room = (ribbon ? 1.6f : approaches ? 4.5f : 7.6f) * mm;
        const float available = std::min(length(q - p), length(r - q)) - 2.1f * mm;
        const float tangent_factor = std::tan(.5f * turn);
        const float maximum = available / tangent_factor;
        const float minimum = j >= .78f * (controls.size() - 1) ? 8.4f : 11.3f;
        if (maximum < minimum * mm)
            continue;
        const unsigned steps = std::max(2u, unsigned(std::ceil(turn / .48f)));
        const unsigned segments = steps + (bind && (steps & 1));
        if (controls.size() + segments > max_curve_controls ||
            (approaches && gather + (bind ? segments / 2 : segments) > max_gather_controls))
            continue;
        const auto section_component = pivot.sample.support.face >= 0 ?
            source.faces[pivot.sample.support.face].component : invalid_id;
        const SurfaceFilter filter{pivot.sample.outward, .14f, section_component};
        for (const float target : {16.f, 13.f, minimum}) {
            const float radius = std::min(maximum, target * mm);
            const float cut = radius * tangent_factor;
            const float shift = radius * (1.f / std::cos(.5f * turn) - 1.f);
            if (shift > peak_room || radius < minimum * mm)
                continue;
            const auto left = q - u * cut, right = q + v * cut;
            const CircularSpan round(left, u, right);
            if (round.arc <= 0.f || round.arc / segments <= 2.08f * mm)
                continue;
            const auto begin_u = std::lerp(pivot.stream_u, before.stream_u, cut / length(q - p));
            const auto end_u = std::lerp(pivot.stream_u, after.stream_u, cut / length(r - q));
            std::array<DraftPoint, 10> arc_points;
            auto previous = p;
            bool clear = true;
            for (unsigned k = 0; k <= segments; ++k) {
                const float t = float(k) / segments;
                const auto x = round.at(t);
                const auto along = t < .5f ? mix(left, q, 2.f * t) : mix(q, right, 2.f * t - 1.f);
                const float chord = length(x - previous);
                if (chord < 2.005f * mm || chord > 25.995f * mm || !barrier_clear(previous, x) ||
                    crosses_part(source, along, x) ||
                    (length(x - along) > 3.8f * mm && !has_exterior_within(source, x, 10.f * mm, filter))) {
                    clear = false;
                    break;
                }
                auto point = pivot;
                point.sample.position = x;
                point.stream_u = t <= .5f ? std::lerp(begin_u, pivot.stream_u, 2.f * t) :
                                            std::lerp(pivot.stream_u, end_u, 2.f * t - 1.f);
                if (t <= .5f) {
                    point.radius = std::lerp(before.radius, pivot.radius, 1.f - cut / length(q - p) * (1.f - 2.f * t));
                    point.volume_depth = std::lerp(before.volume_depth, pivot.volume_depth, 1.f - cut / length(q - p) * (1.f - 2.f * t));
                } else {
                    point.radius = std::lerp(pivot.radius, after.radius, cut / length(r - q) * (2.f * t - 1.f));
                    point.volume_depth = std::lerp(pivot.volume_depth, after.volume_depth, cut / length(r - q) * (2.f * t - 1.f));
                }
                arc_points[k] = point;
                previous = x;
            }
            if (!clear || length(r - previous) < 2.005f * mm || !barrier_clear(previous, r))
                continue;
            controls.erase(controls.begin() + j);
            controls.insert(controls.begin() + j, arc_points.begin(), arc_points.begin() + segments + 1);
            if (approaches)
                gather += bind ? segments / 2 : segments;
            j += segments;
            break;
        }
    }
}

unsigned CurveRefiner::filter_residual(std::span<const DraftPoint> path, unsigned gather, bool ribbon,
                         float &best, std::vector<DraftPoint> &result) {
    ArcStations input;
    input.set(path);
    const unsigned last = unsigned(path.size() - 1);
    const float entry = input.distance[gather], total = input.distance.back();
    const unsigned prefix = std::max(2u, unsigned(std::ceil(entry / (1.8f * mm))));
    float entry_bend = 0.f;
    for (unsigned j = 1; j <= gather; ++j)
        entry_bend = std::max(entry_bend, turning(path[j].sample.position - path[j - 1].sample.position,
                                                 path[j + 1].sample.position - path[j].sample.position));
    const unsigned suffix = std::max(2u, unsigned(std::ceil((total - entry) / (1.8f * mm))));
    std::array<Vec3f, max_curve_controls> velocity_change{};
    for (unsigned j = 1; j < last; ++j)
        velocity_change[j] = unit(path[j + 1].sample.position - path[j].sample.position) -
                             unit(path[j].sample.position - path[j - 1].sample.position);
    const bool launch = !ribbon && source.parting.split() && on_part(source, path.front().sample.position) &&
        std::abs(source.parting.distance(path.front().sample.position)) < 23.f * source.frame.scene_mm(1.f);
    const auto distance_to_lane = [](Vec3f p, std::span<const DraftPoint> lane) {
        float nearest = INFINITY;
        for (unsigned i = 1; i < lane.size(); ++i) {
            const auto d = lane[i].sample.position - lane[i - 1].sample.position;
            const auto q = p - lane[i - 1].sample.position;
            const auto t = std::clamp(dot(q, d) / std::max(1e-16f, dot(d, d)), 0.f, 1.f);
            nearest = std::min(nearest, dot(q - d * t, q - d * t));
        }
        return std::sqrt(nearest);
    };
    const auto supported = [&](std::span<const DraftPoint> fit, unsigned join) {
        const float room = (ribbon ? 2.4f : 9.f) * mm;
        for (unsigned j = 1; j < fit.size(); ++j) {
            const auto p = fit[j - 1].sample.position, q = fit[j].sample.position;
            const auto &seat = fit[j].sample;
            const bool original_prefix = join == gather && j <= join &&
                length(p - path[j - 1].sample.position) < .001f * mm &&
                length(q - path[j].sample.position) < .001f * mm;
            if (original_prefix)
                continue;
            if (!barrier_clear(p, q) || (launch && j <= join && !scalp_approach_supported(source, p, q)))
                return false;
            const auto along = at_stream(path, fit[j].stream_u).sample;
            const auto delta = q - along.position;
            const float gap = length(delta);
            if (crosses_part(source, along.position, q) || (launch && j <= join && gap > 5.f * mm) ||
                distance_to_lane(q, path) > room || distance_to_lane(mix(p, q, .5f), path) > room)
                return false;
            if (j > join && gap > 3.f * mm && seat.support.face >= 0) {
                const auto component = source.faces[seat.support.face].component;
                const SurfaceFilter filter{along.outward, .12f, component};
                const float reach = (ribbon ? 6.f : 11.f) * mm;
                if (!has_exterior_within(source, q, reach, filter)) {
                    const auto old = nearest_exterior(source, along.position, 20.f * mm, filter);
                    if (!old || !has_exterior_within(source, q, old->distance + 2.5f * mm, filter))
                        return false;
                }
            }
        }
        for (const auto &station : path)
            if (distance_to_lane(station.sample.position, fit) > room)
                return false;
        return true;
    };
    unsigned best_join = 0;
    const bool protect_prefix = entry_bend <= .70f;
    for (float width : {14.f, 24.f, 34.f, 46.f, 58.f}) {
        if ((ribbon && width > 34.f) || width * mm > total)
            break;
        const float half_width = width * mm;
        const auto kernel = [&](float d) {
            const float w = std::max(0.f, 1.f - std::abs(d) / half_width);
            return (half_width / 6.f) * w * w * w;
        };
        work.clear();
        work.reserve(prefix + suffix + 1);
        std::size_t edge = 0;
        for (unsigned j = 0; j <= prefix + suffix; ++j) {
            const float s = j <= prefix ? (entry * j) / prefix :
                std::lerp(entry, total, float(j - prefix) / suffix);
            auto p = input.sample_at(path, s, edge);
            Vec3f displacement{};
            if (!protect_prefix || j > prefix) {
                const float start = protect_prefix ? entry : 0.f;
                for (unsigned k = protect_prefix ? gather + 1 : 1; k < last; ++k) {
                    const float sk = input.distance[k];
                    const float weight = kernel(s - sk) - kernel(s + sk - 2.f * start) - kernel(s + sk - 2.f * total);
                    displacement = displacement + velocity_change[k] * weight;
                }
            }
            const float room = (ribbon ? 2.0f : launch && j <= prefix ? 4.0f : 9.f) * mm;
            p.sample.position = p.sample.position + displacement * std::min(1.f, room / std::max(1e-8f, length(displacement)));
            work.push_back(p);
        }
        work.front() = path.front();
        work[prefix].stream_u = path[gather].stream_u;
        work.back() = path.back();
        arc.set(work);
        for (float target_turn : {.42f, .32f}) {
            measure.assign(work.size(), 0.f);
            for (unsigned j = 1; j < work.size(); ++j) {
                const auto v = work[j].sample.position - work[j - 1].sample.position;
                const float bend = j + 1 < work.size() ? turning(v, work[j + 1].sample.position - work[j].sample.position) : 0.f;
                measure[j] = measure[j - 1] + std::max(length(v) / (23.f * mm), bend / target_turn);
            }
            unsigned pre_count = protect_prefix ? gather :
                std::clamp(unsigned(std::ceil(measure[prefix])), 2u, max_gather_controls);
            const unsigned post_count = std::max(1u, unsigned(std::ceil(measure.back() - measure[prefix])));
            if (pre_count + post_count >= max_curve_controls)
                continue;
            controls.clear();
            controls.push_back(work.front());
            std::size_t k = 0;
            const auto emit = [&](unsigned first, unsigned end, unsigned count) {
                for (unsigned i = 1; i < count; ++i) {
                    const float t = std::lerp(measure[first], measure[end], float(i) / count);
                    while (k + 1 < end && measure[k + 1] < t)
                        ++k;
                    const auto fraction = (t - measure[k]) / std::max(1e-8f, measure[k + 1] - measure[k]);
                    controls.push_back(arc.sample_at(work, std::lerp(arc.distance[k], arc.distance[k + 1], fraction), k));
                }
                controls.push_back(work[end]);
                k = end;
            };
            if (protect_prefix) {
                controls.assign(path.begin(), path.begin() + gather + 1);
                k = prefix;
            } else {
                emit(0, prefix, pre_count);
            }
            emit(prefix, unsigned(work.size() - 1), post_count);
            float strain = curve_residual(controls, pre_count, mm);
            if (strain > std::max(1.85f, best + .32f) || !supported(controls, pre_count))
                continue;
            if (strain > 1.f) {
                redistribute_residual_chords(pre_count, ribbon);
                relax_emitted_bends(pre_count, ribbon, true);
                strain = curve_residual(controls, pre_count, mm);
                if (!supported(controls, pre_count))
                    continue;
            }
            if (strain + .0001f < best) {
                best = strain;
                best_join = pre_count;
                result.assign(controls.begin(), controls.end());
            }
            if (best <= 1.f)
                return best_join;
        }
    }
    return best_join;
}

unsigned CurveRefiner::expand_bending_span(std::span<const DraftPoint> path, unsigned join, bool ribbon,
                             std::vector<DraftPoint> &output) {
    const unsigned last = unsigned(path.size() - 1);
    std::array<float, max_curve_controls> activity{}, lengths{}, turns{};
    auto position = [&](unsigned j) { return path[j].sample.position; };
    for (unsigned j = 0; j < last; ++j) {
        lengths[j] = length(position(j + 1) - position(j)) / mm;
        if (j)
            turns[j] = turning(position(j) - position(j - 1), position(j + 1) - position(j));
    }
    const auto first = std::max(1u, join - 1);
    const auto ext = [&](unsigned j) { return j >= first ? turns[j] : 0.f; };
    for (unsigned j = 1; j < last; ++j) {
        float demand = turns[j];
        const auto adjacent = lengths[j - 1] + lengths[j];
        if (adjacent <= 12.f && ext(j) + ext(j + 1) > 1.23f)
            demand = std::max(demand, .75f * (ext(j) + ext(j + 1)));
        if (j + 2 <= last && adjacent + lengths[j + 1] <= 15.f && ext(j) + ext(j + 1) + ext(j + 2) > 1.23f)
            demand = std::max(demand, .75f * (ext(j) + ext(j + 1) + ext(j + 2)));
        if (demand > .665f) {
            for (unsigned k = j > 2 ? j - 2 : 0; k < std::min(last, j + 3); ++k)
                activity[k] = std::max(activity[k], demand / (1.f + .3f * float(std::abs(int(k) - int(j)))));
        }
    }
    const auto before = curve_residual(path, join, mm, false);
    auto best = before;
    unsigned best_join = 0;
    std::vector<DraftPoint> fit;
    const auto max_motion = (ribbon ? 2.6f : 8.2f) * mm;
    for (float spacing : {6.5f, 4.5f, 9.f, 3.15f, 7.75f, 5.5f}) {
        std::array<unsigned, max_curve_controls> additions{};
        std::array<bool, max_curve_controls> omitted{};
        unsigned added = 0, prefix = join;
        for (unsigned j = 0; j < last; ++j) {
            if (activity[j] <= .35f)
                continue;
            const auto chord = length(position(j + 1) - position(j)) / mm;
            if (chord < 4.4f || (j < join && prefix == max_gather_controls))
                continue;
            const unsigned extra = std::min(unsigned(std::floor(chord / spacing)), j < join ?
                std::min(1u, max_gather_controls - prefix) : 3u);
            additions[j] = extra;
            added += extra;
            prefix += j < join ? extra : 0;
        }
        if (!added)
            continue;
        for (unsigned j = join + 1; path.size() + added > max_curve_controls && j < last; ++j) {
            if (activity[j - 1] > 0.f || activity[j] > 0.f || omitted[j - 1])
                continue;
            const auto p = position(j - 1), q = position(j), r = position(j + 1);
            const auto chord = length(r - p);
            if (chord < 2.1f * mm || chord > 25.9f * mm || turning(q - p, r - q) > .125f ||
                !barrier_clear(p, r))
                continue;
            omitted[j] = true;
            --added;
        }
        if (path.size() + added > max_curve_controls)
            continue;
        controls.clear();
        for (unsigned j = 0; j <= last; ++j) {
            if (omitted[j])
                continue;
            controls.push_back(path[j]);
            for (unsigned k = 1; k <= additions[j]; ++k) {
                const float t = float(k) / (additions[j] + 1);
                const auto &a = path[j], &b = path[j + 1];
                controls.push_back({interpolate(a.sample, b.sample, t), std::lerp(a.radius, b.radius, t),
                    std::lerp(a.volume_depth, b.volume_depth, t), std::lerp(a.stream_u, b.stream_u, t)});
            }
        }
        fit = controls;
        relax_emitted_bends(prefix, ribbon, true);
        const float strain = curve_residual(controls, prefix, mm, false);
        if (strain + .0001f >= best || curve_residual(controls, prefix, mm) >
                std::max(1.f, 1.05f * curve_residual(path, join, mm)))
            continue;
        bool clear = true;
        for (unsigned j = 1; j < controls.size(); ++j) {
            const auto p = controls[j - 1].sample.position, q = controls[j].sample.position;
            const auto old = fit[j].sample.position;
            if (length(q - old) > max_motion || crosses_part(source, old, q) ||
                (j > prefix && (length(q - p) < 2.003f * mm || length(q - p) > 26.f * mm))) {
                clear = false;
                break;
            }
        }
        if (!clear)
            continue;
        best = strain;
        best_join = prefix;
        output.assign(controls.begin(), controls.end());
        if (best <= 1.f)
            break;
    }
    return best_join;
}

CurveRefiner::CurveRefiner(const SourceAnalysis &a, const GeodesicField &g)
    : source(a), geodesic(g), mm(a.frame.canonical_mm(1.f)) {}

void CurveRefiner::resume_bending(std::span<DraftPoint> path, unsigned gather) {
    controls.assign(path.begin(), path.end());
    relax_emitted_bends(gather, false);
    std::copy(controls.begin(), controls.end(), path.begin());
}

unsigned CurveRefiner::recover(std::span<const DraftPoint> path, unsigned join, bool ribbon,
                 std::vector<DraftPoint> &result) {
    controls.assign(path.begin(), path.end());
    float best = curve_residual(path, join, mm);
    const unsigned input_join = join;
    unsigned best_join = 0;
    const float reach = (ribbon ? 2.8f : 9.f) * mm;
    const auto near = [&](Vec3f p, std::span<const DraftPoint> targets, unsigned first) {
        float gap = INFINITY;
        for (unsigned i = first + 1; i < targets.size(); ++i) {
            const auto from = targets[i - 1].sample.position;
            const auto axis = targets[i].sample.position - from;
            const auto t = std::clamp(dot(p - from, axis) / std::max(1e-15f, dot(axis, axis)), 0.f, 1.f);
            gap = std::min(gap, length(p - from - axis * t));
        }
        return gap <= reach;
    };
    for (unsigned pass = 0; pass < 2 && best > 1.f; ++pass) {
        // A local cubic gives the rod room when a neighboring short
        // chord locks a bend. Keep both sides of the authored envelope.
        round_supported_corners(join, ribbon);
        fair_residual_bends(join, true, ribbon);
        redistribute_residual_chords(join, ribbon);
        redistribute_long_strand(join, ribbon);
        relax_emitted_bends(join, ribbon, true);
        const float score = curve_residual(controls, join, mm);
        if (score >= best - .001f)
            break;
        bool supported = true;
        for (unsigned j = join; supported && j < controls.size(); ++j) {
            if (j > join) {
                const float span = length(controls[j].sample.position - controls[j - 1].sample.position);
                supported = span >= 2.f * mm && span <= 26.0001f * mm;
            }
            supported &= near(controls[j].sample.position, path, 0u);
        }
        for (const auto &station : path)
            if (supported)
                supported = near(station.sample.position, controls, 0u);
        if (!supported)
            break;
        result.assign(controls.begin(), controls.end());
        best = score;
        best_join = join;
    }
    if (best > 1.f) {
        if (auto filtered = filter_residual(path, input_join, ribbon, best, result))
            best_join = filtered;
        const auto fit = result.empty() ? path : std::span<const DraftPoint>(result);
        const auto fit_join = result.empty() ? input_join : best_join;
        std::vector<DraftPoint> expanded;
        auto candidate = fit;
        auto candidate_join = fit_join;
        for (unsigned pass = 0; pass < 2 && curve_residual(candidate, candidate_join, mm, false) > 1.f; ++pass) {
            if (const auto expanded_join = expand_bending_span(candidate, candidate_join, ribbon, expanded)) {
                result.swap(expanded);
                candidate = result;
                candidate_join = best_join = expanded_join;
                expanded.clear();
            } else {
                break;
            }
        }
    }
    return best_join;
}

void CurveRefiner::prepare_pass1(const DraftCurve &curve, std::span<const DraftPoint> path,
                                 const CrownDirections &directions, bool preserve_hooks) {
    const unsigned gather = std::clamp(curve.scalp_gather_end, 1u, unsigned(path.size() - 2));
    const bool ribbon = curve.stem_routed || length(curve.plume_width_axis) > .5f;
    arc.set(path);
    const float entry = arc.distance[gather], total = arc.distance.back();
    const unsigned pre = std::max(2u, unsigned(std::ceil(entry / (5.5f * mm))));
    const float grid_pitch = total - entry > 7.8f * source.cranial.skull_radius ? 3.58f : 4.5f;
    const unsigned post = std::max(1u, unsigned(std::ceil((total - entry) / (grid_pitch * mm))));
    work.clear();
    work.reserve(pre + post + 1);
    std::size_t edge = 0;
    for (unsigned i = 0; i <= pre; ++i)
        work.push_back(arc.sample_at(path, entry * (float(i) / pre), edge));
    for (unsigned i = 1; i <= post; ++i)
        work.push_back(arc.sample_at(path, std::lerp(entry, total, float(i) / post), edge));
    work.front() = path.front();
    work.back() = path.back();
    trim_return(curve, pre, preserve_hooks);
    if (curve.braid_bundle < 0 && curve.updo_region != MTG_UPDO_COIL)
        remove_repeated_stroke(pre, ribbon);
    preserve_return_support = !ribbon && curve.braid_bundle < 0 && curve.updo_region < 0;
    if (preserve_return_support) {
        return_reach.resize(work.size());
        return_support_reaches(source, work, pre, mm, return_reach);
    }
    authored.clear();
    authored.reserve(work.size());
    for (std::size_t j = 0; j < work.size(); ++j) {
        const auto &seat = work[j].sample;
        authored.push_back({seat.position, preserve_return_support ? return_reach[j] : 0.f, seat.outward, {}});
    }
    constexpr unsigned comb_count = 18;
    std::array<Vec3f, comb_count> comb{};
    if (!ribbon && length(directions.front().direction) > .5f) {
        for (unsigned j = pre; j + 1 < work.size() && j < pre + comb_count; ++j) {
            if (!crown_station(source, curve, work[j].sample.position))
                continue;
            const float u = work[j].stream_u;
            unsigned right = 1;
            while (right < directions.size() && length(directions[right].direction) > .5f &&
                   directions[right].station < u)
                ++right;
            const auto &left = directions[right - 1];
            if (right < directions.size() && length(directions[right].direction) > .5f) {
                const auto &next = directions[right];
                const auto t = std::clamp((u - left.station) / std::max(next.station - left.station, 1e-6f), 0.f, 1.f);
                comb[j - pre] = unit(mix(left.direction, next.direction, t));
                auto &sample = work[j].sample;
                sample.outward = unit(mix(sample.outward, unit(mix(left.normal, next.normal, t)), .32f));
            } else if (u <= left.station + .06f) {
                comb[j - pre] = left.direction;
                auto &sample = work[j].sample;
                sample.outward = unit(mix(sample.outward, left.normal, .32f));
            }
        }
    }
    // Integrate the directed reference over each contiguous crown run.
    // Center it on the authored lane so a uniform heading correction
    // can rotate the run without translating the entire sheet.
    for (unsigned first = pre; first + 2 < work.size() && first < pre + comb_count;) {
        if (length(comb[first - pre]) < .5f) {
            ++first;
            continue;
        }
        unsigned last = first;
        while (last + 1 < work.size() && last + 1 < pre + comb_count && length(comb[last + 1 - pre]) > .5f)
            ++last;
        if (last - first >= 2) {
            auto integrated = work[first].sample.position;
            Vec3f drift{};
            for (unsigned j = first + 1; j <= last; ++j) {
                const auto authored_step = work[j].sample.position - work[j - 1].sample.position;
                const auto heading = unit(comb[j - pre] + comb[j - 1 - pre]);
                const auto turned = unit(mix(unit(authored_step), heading, .44f));
                integrated = integrated + turned * length(authored_step);
                authored[j].comb = integrated - work[j].sample.position;
                drift = drift + authored[j].comb;
            }
            const auto mean = drift * (1.f / float(last - first + 1));
            for (unsigned j = first; j <= last; ++j)
                authored[j].comb = authored[j].comb - mean;
        }
        first = last + 1;
    }
    pass1_pre_ = pre;
    pass1_ribbon_ = ribbon;
}

void CurveRefiner::run_pass1_cpu() {
    proposal.resize(work.size());
    for (unsigned j = pass1_pre_; j + 1 < work.size(); ++j) {
        const float mag = length(authored[j].comb);
        if (mag <= .12f * mm)
            continue;
        const auto correction = authored[j].comb * std::min(1.f, 5.f * mm / mag);
        const auto combed = authored[j].position + correction;
        const auto &seat = authored[j];
        authored[j].comb = (!crosses_part(source, seat.position, combed) &&
                          exterior_edit_supported(source, seat.position, combed, mm, false)) ? correction : Vec3f{};
    }
    const unsigned pre = pass1_pre_;
    const unsigned post = unsigned(work.size() - pre - 1);
    const bool ribbon = pass1_ribbon_;
    // Jacobi relaxation is local to a strand. Arc-length weights avoid
    // dragging a short bend toward the endpoint of a longer adjacent span.
    for (unsigned iteration = 0; iteration < refinement_iterations; ++iteration) {
        for (unsigned j = 1; j + 1 < work.size(); ++j) {
            const auto p = work[j - 1].sample.position;
            const auto q = work[j].sample.position;
            const auto r = work[j + 1].sample.position;
            proposal[j] = q;
            const float l = length(q - p), h = length(r - q);
            if (l + h < 1e-8f)
                continue;
            const float bend = turning(q - p, r - q);
            const float allowance = j > pre + .78f * post ? .122f : .078f; // radians per mm
            const float density = bend * (2.f * mm / (l + h));
            const float excess = std::clamp((density - .40f * allowance) / allowance, 0.f, 1.f);
            const float stiff = j <= pre + 3 ? .22f : .14f;
            auto target = mix(q, mix(p, r, l / (l + h)), stiff + .64f * excess);
            if (excess > .30f && j > 1 && j + 2 < work.size()) {
                const auto left = work[j - 2].sample.position;
                const auto right = work[j + 2].sample.position;
                const float u = length(p - left) + l, v = length(right - r) + h;
                target = mix(target, mix(left, right, u / std::max(u + v, 1e-8f)), .46f * excess);
            }
            if (j >= pre && length(authored[j].comb) > .12f * mm) {
                const auto combed = authored[j].position + authored[j].comb;
                target = mix(target, combed, .56f);
            }
            const float reach = (ribbon ? 2.2f : j <= pre + 2 ? 12.f : 9.5f) * mm;
            const float normal = (ribbon ? 1.65f : j <= pre + 2 ? 7.f : 5.5f) * mm;
            target = limit_motion(target, j, reach, normal);
            if (length(target - q) > .025f * mm && !barrier_clear(q, target))
                target = q;
            proposal[j] = target;
        }
        // Use alternating sites so both accepted edges see the actual
        // positions of their endpoints. Fixed endpoints include the pin.
        for (unsigned parity = 0; parity != 2; ++parity)
            for (unsigned j = 1 + parity; j + 1 < work.size(); j += 2) {
                const auto q = proposal[j];
                auto &current = work[j].sample.position;
                if (length(q - current) > .025f * mm &&
                    return_supported(q, authored[j].return_reach) &&
                    barrier_clear(work[j - 1].sample.position, q) &&
                    barrier_clear(q, work[j + 1].sample.position) &&
                    (j <= pre || exterior_edit_supported(source, work[j - 1].sample.position, q, mm)) &&
                    (j < pre || exterior_edit_supported(source, q, work[j + 1].sample.position, mm)))
                    current = q;
            }
    }
}

unsigned CurveRefiner::finish_pass1(const DraftCurve &curve, float base_spacing,
                                    std::vector<DraftPoint> &output) {
    const unsigned pre = pass1_pre_;
    const bool ribbon = pass1_ribbon_;
    relax_elastic(pre, ribbon);
    fit_bends(pre, ribbon);

    // Redistribute with a physical length/turn metric. Curve-index
    // decimation hides corners and does not bound physical chord lengths.
    arc.set(work);
    measure.assign(work.size(), 0.f);
    for (unsigned j = 1; j < work.size(); ++j) {
        const auto p = work[j - 1].sample.position, q = work[j].sample.position;
        const float angle = j + 1 < work.size() ? turning(q - p, work[j + 1].sample.position - q) : 0.f;
        const float chord = arc.distance[j] - arc.distance[j - 1];
        const bool crown = !ribbon && crown_station(source, curve, p) && j > pre;
        const float bend = std::min(chord / (2.7f * mm), angle / (crown ? .19f : .29f));
        const float curvature = angle / std::max(.1f * mm, chord);
        const float pitch = !ribbon && j > pre && distal_lock_zone(source, p) && curvature > 0.f ?
            std::clamp(std::sqrt(8.f * .70f * mm / curvature), 3.5f * mm, base_spacing) : base_spacing;
        measure[j] = measure[j - 1] + std::max(chord / pitch, bend);
    }
    const unsigned prefix = std::clamp(unsigned(std::ceil(measure[pre])), 2u,
                                       std::min(pre, max_gather_controls));
    const auto minimum = unsigned(std::ceil((arc.distance.back() - arc.distance[pre]) / (24.f * mm)));
    const unsigned suffix = std::clamp(std::max(minimum, unsigned(std::ceil(measure.back() - measure[pre]))),
                                        ribbon ? 15u : 1u, max_curve_controls - prefix - 1);
    sites.clear();
    sites.reserve(prefix + suffix + 1);
    sites.push_back(0);
    const auto redistribute = [&](unsigned first, unsigned last, unsigned count) {
        unsigned cursor = first;
        for (unsigned i = 1; i < count; ++i) {
            const float wanted = std::lerp(measure[first], measure[last], float(i) / count);
            while (cursor + 1 < last && measure[cursor] < wanted)
                ++cursor;
            if (cursor > std::max(first + 1, sites.back() + 1) && wanted - measure[cursor - 1] < measure[cursor] - wanted)
                --cursor;
            if (cursor <= sites.back())
                continue;
            auto a = work[sites.back()].sample.position;
            auto b = work[cursor].sample.position;
            if (length(b - a) < 2.05f * mm && first >= pre)
                continue;
            sites.push_back(cursor);
        }
        sites.push_back(last);
    };
    redistribute(0, pre, prefix);
    unsigned join = unsigned(sites.size() - 1);
    redistribute(pre, unsigned(work.size() - 1), suffix);

    // Certify redistributed chords along the relaxed lane. Put controls
    // back on spans with a geometric or barrier witness that needs one.
    for (unsigned j = 1; j < sites.size(); ++j) {
        const auto l = sites[j - 1], r = sites[j];
        const auto p = work[l].sample.position, q = work[r].sample.position;
        const float chord = length(q - p);
        const bool exterior = j > join;
        if (r - l < 2 || sites.size() >= max_curve_controls || (!exterior && join >= max_gather_controls))
            continue;
        float deviation = 0.f;
        unsigned split = 0;
        float split_balance = INFINITY;
        for (unsigned k = l + 1; k < r; ++k) {
            const auto offset = work[k].sample.position - p;
            const float t = std::clamp(dot(offset, q - p) / std::max(chord * chord, 1e-20f), 0.f, 1.f);
            const float gap = length(offset - (q - p) * t);
            const float from = length(offset), to = length(work[k].sample.position - q);
            if (exterior && std::min(from, to) < 2.05f * mm)
                continue;
            deviation = std::max(deviation, gap);
            const float balance = std::max(from, to) - .5f * gap;
            if (balance < split_balance) {
                split = k;
                split_balance = balance;
            }
        }
        const bool curl = exterior && !ribbon && distal_lock_zone(source, p);
        const bool skips_shell = split && exterior && chord > 6.f * mm && deviation > .45f * mm &&
            !fit_span(p, q);
        const float max_pitch = source.scalp.is_explicit ? std::min(26.f * mm, 1.35f * base_spacing) : 26.f * mm;
        if (split && ((exterior && chord > max_pitch) || !barrier_clear(p, q) || skips_shell ||
                      deviation > (ribbon ? .90f : curl ? 1.12f : 1.65f) * mm)) {
            sites.insert(sites.begin() + j, split);
            join += !exterior;
            --j;
        }
    }
    // The final station is the measured end. Merge a short remnant into
    // the preceding segment instead of stacking controls at the tip.
    for (unsigned j = join + 1; j < sites.size(); ++j) {
        const auto point = [&](unsigned k) { return work[sites[k]].sample.position; };
        if (length(point(j) - point(j - 1)) >= 2.05f * mm)
            continue;
        const unsigned remove = j + 1 == sites.size() ? j - 1 : j;
        if (remove > join && length(point(remove + 1) - point(remove - 1)) <= 26.f * mm &&
            barrier_clear(point(remove - 1), point(remove + 1)))
            sites.erase(sites.begin() + remove), --j;
    }
    bool needs_lattice = false;
    for (unsigned j = 1; j < sites.size() && !needs_lattice; ++j) {
        const auto position = [&](unsigned i) { return work[sites[i]].sample.position; };
        const auto u = position(j) - position(j - 1);
        const float chord = length(u) / mm;
        needs_lattice = j > join && (chord > 26.f || chord < 2.0f ||
            (chord > 7.f && distal_lock_zone(source, position(j - 1)) && !fit_span(position(j - 1), position(j))));
        if (j + 1 < sites.size()) {
            const auto v = position(j + 1) - position(j);
            const auto turn = turning(u, v);
            const float density = j > join + .78f * (sites.size() - 1 - join) ? .122f : .081f;
            needs_lattice |= turn > .70f || (j + 1 >= join && turn > density * .5f * (chord + length(v) / mm));
        }
    }
    if (needs_lattice) {
        auto refined = choose_stations(pre, base_spacing, ribbon);
        if (!refined)
            refined = choose_stations(pre, base_spacing, ribbon, true);
        if (refined)
            join = refined;
        relax_controls(join, ribbon);
    }
    controls.clear();
    controls.reserve(sites.size());
    for (const auto j : sites)
        controls.push_back(work[j]);
    redistribute_residual_chords(join, ribbon);
    redistribute_long_strand(join, ribbon);
    if (!ribbon) {
        fair_residual_bends(join);
        join = roll_part_launch(curve, join);
    }
    relax_emitted_bends(join, ribbon);
    redistribute_residual_chords(join, ribbon);
    const auto begin = output.size();
    output.insert(output.end(), controls.begin(), controls.end());
    // Keep the handoff's master-u anchor and the authored root-to-tip
    // mapping, including the scalp prefix lifted from the original fiber.
    output[begin].stream_u = 0.f;
    output.back().stream_u = 1.f;
    for (std::size_t j = output.size() - 2; j > begin; --j)
        output[j].stream_u = std::min(output[j].stream_u, std::nextafter(output[j + 1].stream_u, 0.f));
    return join;
}

void CurveRefiner::apply_pass1_positions(std::span<const Vec3f> positions) {
    const std::size_t n = std::min(positions.size(), work.size());
    for (std::size_t i = 0; i < n; ++i)
        work[i].sample.position = positions[i];
}

unsigned CurveRefiner::run(const DraftCurve &curve, std::span<const DraftPoint> path, float base_spacing,
             const CrownDirections &directions, std::vector<DraftPoint> &output, bool preserve_hooks) {
    prepare_pass1(curve, path, directions, preserve_hooks);
    run_pass1_cpu();
    return finish_pass1(curve, base_spacing, output);
}

float curve_residual(std::span<const DraftPoint> path, unsigned join, float mm, bool physical) {
    // The final physical chord subdivision can exceed the fitter's work budget.
    std::array<float, 2 * max_curve_controls> scratch{};
    std::vector<float> overflow;
    if (path.size() > max_curve_controls)
        overflow.resize(2 * path.size());
    auto samples = overflow.empty() ? std::span<float>(scratch) : std::span<float>(overflow);
    auto chords = samples.first(path.size()), angle = samples.subspan(path.size(), path.size());
    float score = 1.f;
    Vec3f previous{};
    const unsigned last = unsigned(path.size() - 1);
    for (unsigned j = 0; j < last; ++j) {
        const auto chord = path[j + 1].sample.position - path[j].sample.position;
        chords[j] = length(chord) / mm;
        angle[j] = j ? turning(previous, chord) : 0.f;
        previous = chord;
        if (j >= join)
            score = std::max({score, chords[j] / 26.f, 2.f / std::max(.001f, chords[j])});
        score = std::max(score, angle[j] / .734f);
    }
    const auto first = std::max(1u, join - 1);
    for (unsigned j = first > 2 ? first - 2 : 1u; j < last; ++j) {
        const bool distal = j >= .78f * last;
        const auto turn = [&](unsigned k) { return k >= first ? angle[k] : 0.f; };
        const float pair = chords[j - 1] + chords[j];
        if (physical && angle[j] > .139626f && j >= first) {
            const float cap = distal ? .139626f : .090757f;
            score = std::max(score, angle[j] / (std::max(.05f, .5f * pair) * cap));
        }
        const float limit = physical ? (distal ? 1.6057f : 1.1868f) : 1.610f;
        if (pair <= 12.f)
            score = std::max(score, (turn(j) + turn(j + 1)) / limit);
        if (j + 2 <= last && pair + chords[j + 1] <= 15.f)
            score = std::max(score, (turn(j) + turn(j + 1) + turn(j + 2)) / limit);
    }
    return score;
}


// Leave room for conversion to float32 world positions and check the gather exit.
constexpr float min_exterior_mm = 2.001f, max_exterior_mm = 25.999f;
constexpr float turn_limit_cos = .744f;

SamplingFault sampling_fault(std::span<const DraftPoint> path, unsigned join, float mm,
                             unsigned first, unsigned last) {
    SamplingFault fault;
    Vec3f before{};
    for (unsigned j = std::max(1u, first); j < path.size() && j <= last + (last != UINT_MAX); ++j) {
        const auto step = path[j].sample.position - path[j - 1].sample.position;
        const float chord = length(step) / mm;
        const auto direction = unit(step);
        const auto note = [&](float error) {
            if (error > fault.error)
                fault = {j - 1, error};
        };
        if (j > join)
            note(std::max(chord / max_exterior_mm, min_exterior_mm / std::max(.001f, chord)) - 1.f);
        if (j > std::max(1u, first) && (j > join ||
            (path[j - 2].radius > 0.f && path[j - 1].radius > 0.f && path[j].radius > 0.f)))
            note(2.f * (turn_limit_cos - dot(before, direction)));
        before = direction;
    }
    return fault;
}

DraftPoint blend_control(const DraftPoint &p, const DraftPoint &q, float t) {
    return {interpolate(p.sample, q.sample, t), std::lerp(p.radius, q.radius, t),
            std::lerp(p.volume_depth, q.volume_depth, t), std::lerp(p.stream_u, q.stream_u, t)};
}

// Fair a local neighborhood with fixed entry/exit directions. Additional
// samples resolve tight turns without resampling or shrinking the whole lock.
bool finish_sampling(const SourceAnalysis &a, std::span<const DraftPoint> input, unsigned &join,
                     float mm, std::vector<DraftPoint> &out) {
    out.clear();
    out.push_back(input.front());
    for (unsigned j = 1; j < input.size(); ++j) {
        const auto &p = input[j - 1], &q = input[j];
        const auto chord = length(q.sample.position - p.sample.position);
        const unsigned count = j > join && chord > max_exterior_mm * mm ?
            unsigned(std::ceil(chord / (25.8f * mm))) : 1;
        for (unsigned k = 1; k < count; ++k)
            out.push_back(blend_control(p, q, float(k) / count));
        out.push_back(q);
    }
    unsigned departure = join;
    std::vector<DraftPoint> trial, best;
    for (unsigned pass = 0; pass < 12; ++pass) {
        const auto fault = sampling_fault(out, departure, mm);
        if (fault.error == 0.f) {
            join = departure;
            return true;
        }
        const auto j = fault.station;
        const auto tail = unsigned(out.size() - 1);
        float best_cost = INFINITY;
        unsigned best_join = departure;
        for (unsigned width = 1; width <= 5; ++width) {
            const unsigned lo = j > width ? j - width : 0, hi = std::min(tail, j + width + 1);
            const auto p = out[lo].sample.position, q = out[hi].sample.position;
            const auto direct = unit(q - p);
            const auto entry = lo ? unit(p - out[lo - 1].sample.position) : direct;
            const auto exit = hi < tail ? unit(out[hi + 1].sample.position - q) : direct;
            float arc = 0.f;
            for (unsigned k = lo; k < hi; ++k)
                arc += length(out[k + 1].sample.position - out[k].sample.position);
            const float gap = length(q - p);
            if (gap < .1f * mm)
                continue;
            const auto base = std::max(1u, unsigned(std::ceil(gap / (25.f * mm))));
            for (unsigned edges = base; edges <= std::min(12u, base + 7); ++edges) {
                const auto size = lo + edges + tail - hi + 1;
                if (size < 4 || size > std::max(std::size_t(max_curve_controls), out.size()))
                    continue;
                unsigned next_join = departure;
                if (hi <= departure)
                    next_join = departure - (hi - lo) + edges;
                else if (lo < departure)
                    next_join = std::clamp(lo + unsigned(std::round(float(edges * (departure - lo)) / (hi - lo))), 2u, size - 2);
                if (next_join < 2 || next_join + 1 >= size)
                    continue;
                for (float softness : {.55f, .34f, .19f}) {
                    trial.assign(out.begin(), out.begin() + lo + 1);
                    for (unsigned k = 1; k < edges; ++k) {
                        const float t = float(k) / edges, v = 1.f - t;
                        const float handle = softness * std::min(arc, gap * 1.75f);
                        auto control = blend_control(out[lo], out[hi], t);
                        control.sample.position = p * (v * v * (1.f + 2.f * t)) + q * (t * t * (3.f - 2.f * t)) +
                            (entry * v - exit * t) * (3.f * v * t * handle);
                        trial.push_back(control);
                    }
                    trial.insert(trial.end(), out.begin() + hi, out.end());
                    if (sampling_fault(trial, next_join, mm, lo, lo + edges).error > 0.f)
                        continue;
                    float deviation = 0.f;
                    bool feasible = true;
                    for (unsigned k = lo; k < lo + edges; ++k) {
                        const auto x = trial[k].sample.position, y = trial[k + 1].sample.position;
                        const auto mid = mix(x, y, .5f);
                        if (crosses_cavity(a, x, y) || open_head_edit_blocked(a, mid) || open_head_edit_blocked(a, y)) {
                            feasible = false;
                            break;
                        }
                        float nearest = INFINITY;
                        for (unsigned v = lo; v < hi; ++v) {
                            const auto u = out[v].sample.position, leg = out[v + 1].sample.position - u;
                            const float t = std::clamp(dot(mid - u, leg) / std::max(1e-20f, dot(leg, leg)), 0.f, 1.f);
                            nearest = std::min(nearest, length(mid - (u + leg * t)) / mm);
                        }
                        deviation = std::max(deviation, nearest);
                    }
                    const float cost = deviation + .30f * width + .03f * edges;
                    if (feasible && cost < best_cost && deviation <= 7.f) {
                        best = trial;
                        best_cost = cost;
                        best_join = next_join;
                    }
                }
            }
            if (best_cost < 1.5f)
                break;
        }
        if (!std::isfinite(best_cost))
            break;
        out.swap(best);
        departure = best_join;
    }
    return false;
}

DraftPoint at_stream(std::span<const DraftPoint> path, float u) {
    const auto hi = std::upper_bound(path.begin() + 1, path.end(), u,
        [](float u, const DraftPoint &p) { return u < p.stream_u; });
    const auto j = std::min(std::size_t(hi - path.begin()), path.size() - 1);
    const auto &l = path[j - 1], &r = path[j];
    const float t = std::clamp((u - l.stream_u) / std::max(1e-10f, r.stream_u - l.stream_u), 0.f, 1.f);
    return {interpolate(l.sample, r.sample, t), std::lerp(l.radius, r.radius, t),
            std::lerp(l.volume_depth, r.volume_depth, t), u};
}

// Transfer only the coherent part of a neighboring fit. The six offset
// anchors are local to the authored curve, so this retains its scalp pin,
// terminal location, and position within the lock's cross-section.
bool align_with_sibling(const SourceAnalysis &a, std::span<const DraftPoint> path, unsigned join,
                        std::span<const DraftPoint> sibling, unsigned sibling_join, float mm, bool preserve_launch,
                        std::vector<DraftPoint> &result) {
    const float gather_u = path[join].stream_u;
    const float sibling_u = sibling[sibling_join].stream_u;
    const auto station = [&](float u) {
        return u <= sibling_u ? u * gather_u / std::max(sibling_u, 1e-10f) :
            std::lerp(gather_u, 1.f, (u - sibling_u) / std::max(1.f - sibling_u, 1e-10f));
    };
    const std::array<float, 6> stations{0.f, sibling_u, std::lerp(sibling_u, 1.f, .25f),
                                      std::lerp(sibling_u, 1.f, .50f), std::lerp(sibling_u, 1.f, .75f), 1.f};
    std::array<Vec3f, 6> offsets;
    for (unsigned i = preserve_launch ? 1 : 0; i < stations.size(); ++i) {
        const auto donor = at_stream(sibling, stations[i]);
        const auto own = at_stream(path, station(stations[i]));
        offsets[i] = own.sample.position - donor.sample.position;
        if (length(offsets[i]) > (i == 0 || i == 5 ? 8.f : 12.f) * mm ||
            (i && dot(donor.sample.outward, own.sample.outward) < .23f))
            return false;
    }
    if (preserve_launch && join + sibling.size() - sibling_join > max_curve_controls)
        return false;
    result.assign(path.begin(), path.begin() + (preserve_launch ? join + 1 : 1));
    for (unsigned i = preserve_launch ? sibling_join + 1 : 1; i < sibling.size(); ++i) {
        const auto &sample = sibling[i];
        const auto u = sample.stream_u;
        const auto next = std::upper_bound(stations.begin() + 1, stations.end(), u);
        const auto j = std::min(std::size_t(next - stations.begin()), stations.size() - 1);
        const float t = std::clamp((u - stations[j - 1]) / std::max(1e-10f, stations[j] - stations[j - 1]), 0.f, 1.f);
        auto own = at_stream(path, station(u));
        auto q = sample.sample.position + mix(offsets[j - 1], offsets[j], ease(t));
        if (i + 1 == sibling.size())
            q = path.back().sample.position;
        if (length(q - own.sample.position) > (i < sibling_join ? 8.f : 10.f) * mm ||
            crosses_part(a, q, own.sample.position) || crosses_cavity(a, result.back().sample.position, q) ||
            open_head_edit_blocked(a, q))
            return false;
        if (i > sibling_join && !exterior_edit_supported(a, result.back().sample.position, q, mm))
            return false;
        own.sample.position = q;
        result.push_back(own);
    }
    return true;
}
thread_local RefineDiagnostics refine_diagnostics;

double refine_elapsed(PostpassClock::time_point start) {
    return std::chrono::duration<double, std::milli>(PostpassClock::now() - start).count();
}

} // namespace precision_detail
} // namespace mtg
