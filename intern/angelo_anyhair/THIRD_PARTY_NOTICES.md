# Third-Party Notices (`intern/angelo_anyhair`)

1. **AnyHair Native Volumetric Hair Groom, Facial Hair & Cards v2 Solver (`baitouwuya/any-hair`)**
   - Copyright 2026 baitouwuya
   - Upstream Source: https://github.com/baitouwuya/any-hair (v1.4.3, commit `0918d6a`)
   - License: Apache License, Version 2.0 (reproduced in `intern/angelo_anyhair/LICENSE` and `doc/license/Apache2-license.txt`)
   - Scope: Native C++20 BVH4 SIMD volumetric head-hair groom solver (`ABI 101`), native sculpted facial-hair / beard solver (`mtg_solve_facial_groom_v1`), and Hair Cards v2 solver (`ABI 2`: VRoid closed anime blades `ANIME_VROID_TUBE` and MetaHuman layered alpha-atlas strips `REALISTIC_MH_STRIP` with procedural 3-plane atlas baking and `AhCardsMotionRig` sidecar).
   - Modifications by Hyperbond Studio Pte. Ltd. (Apache-2.0 Section 4(b) notice):
     1. Excluded `gpu_surface_accel_d3d11.cpp` (Windows-only D3D11 compute backend) and `wasm_api.cpp` (browser Emscripten bridge), replacing the D3D11 hook with `src/gpu_surface_accel_stub.cpp` so macOS, Windows, and Linux execute the identical deterministic BVH4 SSE2/NEON multithreaded CPU path.
     2. Replaced `std::jthread` with portable RAII `std::thread` joining in `src/c_api.cpp` and `src/spatial_and_manifold.cpp` for uniform C++20 standard-library portability across macOS, Linux, and Windows toolchains.
     3. Added Angelo CMake target integration (`CMakeLists.txt`) building `bf_intern_angelo_anyhair`.
