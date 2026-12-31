#pragma once

#if defined(MTG_BUILD_CARDS_V2)
#include "card_ribbon_locks.hpp"

namespace mtg {

struct FlatFringe {
    float z, left, right;
    bool covers(float y, float margin = 0.f) const { return y >= left - margin && y <= right + margin; }
};

[[nodiscard]] std::optional<FlatFringe> detect_source_flat_fringe(const SourceAnalysis&);
[[nodiscard]] std::vector<LockIR> generate_recessed_base_shell_layer0(const SourceAnalysis&,
                                                                      const std::optional<FlatFringe>&);

} // namespace mtg
#endif
