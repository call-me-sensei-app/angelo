# Third-Party Notices (`intern/angelo_deformable`)

1. **Neural Deformable Optimizer (NeDO)**
   - Authors: Jingyu Zhou, Chenyang Zhou, Junjie Cao, Miles Macklin, Anka He Chen
   - Source: https://github.com/zhojyu/nedo
   - License: Apache License 2.0 (`doc/license/Apache2-license.txt`)
   - Scope: 113,574-parameter learned iterative optimizer graph architecture and pretrained checkpoint (`deformable_opt_2026_12_08.npz`).

2. **Divide-and-Truncate (DAT) Contact Projection**
   - Copyright (c) 2025-2026 The Newton Developers
   - Source: https://github.com/newton-physics/newton
   - License: Apache License 2.0 (`doc/license/Apache2-license.txt`)
   - Scope: Separating-plane vertex-triangle and edge-edge displacement truncation formulation.

3. **Meshlet-kNN Spatio-Temporal GPU Broadphase (`meshlet-knn`)**
   - Authors: LuckyIYI / `fast-collision-detection` contributors
   - Source: https://github.com/LuckyIYI/fast-collision-detection
   - License: MIT License (reproduced below)
   - Scope: Clean-room Metal/CUDA/CPU implementation of 2-level FP16 `SuperBox32`/`MeshletBox32` broadphase culling, `<=32F`/`<=32V` meshlet packing, CFL-gated temporal KNN reuse, fixed-width topological adjacency filtering, and K=4 VT/EE collision pair extraction.

4. **ThreadFit Algorithmic Techniques (`ThreadFit`)**
   - Copyright (c) 2026 ThreadFit contributors
   - Source: https://github.com/ycwdjb599-hub/ThreadFit
   - License: MIT License (reproduced below)
   - Scope: Clean-room cross-platform (macOS/Windows/Linux, CPU/Metal/CUDA) adaptations of exact directional tri-vs-tri prism witness inter-layer projection with monotone Lipschitz slope-limited feathering, in-place O(N) BVH refitting, active-set ping-pong strain wake masks, and opt-in deterministic local sleep certificates for settled analytical sessions.

5. **Physika Cloth, Volumetric Soft-Body & Cosserat Hair Solver (`voyager-so/physika` `cloth/`)**
   - Copyright (c) 2026 Nullframe, Inc.
   - Upstream Source: https://github.com/voyager-so/physika (`cloth/` at commit `8afe868`, Ravi Parikh / Voyager)
   - License: Dual-licensed under MIT License or Apache License 2.0 (`intern/angelo_deformable/ipc_cloth/LICENSE-MIT`, `LICENSE-APACHE`); integrated into Angelo under the **MIT License** option for GPL-2.0-or-later compatibility.
   - Scope: Implicit Incremental Potential Contact (IPC) cloth & volumetric Finite-Cell/Virtual-Node soft-body solver (`solver.cpp`, `solid.h`, `lids.h`, `schwarz.h`, `tangle.h`), ideal-gas closed-shell pressure, Metal (`kernels.metal`/`apple.mm`) & CUDA (`kernels.cu`/`cuda.h`) GPU kernels, and direct banded $O(N)$ Cosserat rod hair/fur solver (`hair/strand.h`, `hair/hair.cpp`). Adapted for cross-platform MSVC/Clang/GCC builds with portable C++20 `std::atomic_ref` and 8-lane fallback.

```
MIT License

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```
