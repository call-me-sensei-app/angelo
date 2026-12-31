// SPDX-FileCopyrightText: 2026 baitouwuya
// SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
// SPDX-License-Identifier: Apache-2.0
// Modified by Hyperbond Studio Pte. Ltd. (2026): Cross-platform deterministic CPU-parity
// stub for GpuSurfaceAccel (excludes the Windows-only D3D11 backend so macOS, Windows,
// and Linux execute the identical BVH4 SSE2/NEON multithreaded CPU solver).

#include "gpu_surface_accel.hpp"

namespace mtg {

std::unique_ptr<GpuSurfaceAccel> GpuSurfaceAccel::create(const SourceAnalysis &, GpuAccelStats &attempt) {
    attempt = {};
    attempt.backend = "none";
    attempt.fallback_reason = "cpu_parity_mode";
    return nullptr;
}

} // namespace mtg
