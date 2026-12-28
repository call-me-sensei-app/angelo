# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Contract tests for Angelo v2.4.0 Cycles CUDA, OptiX, and shared GPU optimizations.

Because macOS builds compile the Metal backend rather than CUDA/OptiX, these source-level
checks pin the CUDA/OptiX invariants alongside our live macOS Metal render and parity checks.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login.

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
CYCLES = ROOT / "intern/cycles"


def read(relative):
    return (CYCLES / relative).read_text(encoding="utf-8")


def strip_comments(code):
    return re.sub(r"/\*.*?\*/|//[^\n]*", "", code, flags=re.S)


def function_body(code, signature):
    start = code.index(signature)
    open_brace = code.index("{", start)
    depth = 0
    for index in range(open_brace, len(code)):
        depth += {"{": 1, "}": -1}.get(code[index], 0)
        if depth == 0:
            return code[open_brace + 1:index]
    raise AssertionError("unbalanced " + signature)


class OptiXOptimizationTests(unittest.TestCase):
    def test_optix_queue_enqueue_eliminates_per_launch_stream_sync(self):
        queue_cpp = strip_comments(read("device/optix/queue.cpp"))
        enqueue = function_body(queue_cpp, "bool OptiXDeviceQueue::enqueue(")
        self.assertNotIn("cuStreamSynchronize", enqueue)
        self.assertIn("ensure_launch_params_ring()", enqueue)
        self.assertIn("cuEventSynchronize(launch_params_events_[slot])", enqueue)
        self.assertIn("cuEventRecord(launch_params_events_[slot], cuda_stream_)", enqueue)
        self.assertIn("offsetof(KernelParamsOptiX, data)", enqueue)
        self.assertIn("cuMemcpyHtoDAsync(launch_params_ptr, &slot_host, copy_size, cuda_stream_)", enqueue)

    def test_optix_queue_destructor_cleans_up_ring_and_events(self):
        queue_cpp = strip_comments(read("device/optix/queue.cpp"))
        dtor = function_body(queue_cpp, "OptiXDeviceQueue::~OptiXDeviceQueue()")
        self.assertIn("cuStreamSynchronize(cuda_stream_)", dtor)
        self.assertIn("cuEventDestroy", dtor)
        self.assertIn("cuMemFree(launch_params_ring_dev_)", dtor)
        self.assertIn("cuMemFreeHost(launch_params_ring_host_)", dtor)

    def test_optix_load_kernels_binds_kernel_features_and_keeps_builtins_unbound(self):
        dev_cpp = strip_comments(read("device/optix/device_impl.cpp"))
        load = function_body(dev_cpp, "bool OptiXDevice::load_kernels(")
        self.assertIn("OptixModuleCompileBoundValueEntry", load)
        self.assertIn("offsetof(KernelData, kernel_features)", load)
        self.assertIn("module_options.numBoundValues = 1;", load)
        self.assertIn("builtin_module_options.boundValues = nullptr;", load)
        self.assertIn("builtin_module_options.numBoundValues = 0;", load)
        self.assertNotIn("optixBuiltinISModuleGet(\n        context, &module_options", load)
        self.assertIn("update_launch_params(", load)

    def test_optix_bvh_build_uses_dedicated_stream_and_pinned_readback(self):
        dev_cpp = strip_comments(read("device/optix/device_impl.cpp"))
        build = function_body(dev_cpp, "bool OptiXDevice::build_optix_bvh(")
        self.assertNotIn("static thread_mutex", build)
        self.assertIn("bvh_build_mutex_", build)
        self.assertIn("CUstream stream = bvh_build_stream_;", build)
        self.assertIn("cuMemcpyDtoHAsync(", build)
        before_build, from_build = build.split("optixAccelBuild(", 1)
        # Wait for pageable cuMemcpyHtoD uploads on the legacy default stream before building on
        # the non-blocking BVH stream (prevents stale reads / Xid 13 & 31).
        self.assertIn("cuStreamSynchronize(nullptr)", before_build)
        # Keep the build, compaction readback, and compaction itself off the default stream.
        self.assertNotIn("cuStreamSynchronize(nullptr)", from_build)

    def test_optix_bvh_uses_inline_traverse_without_optix_trace(self):
        bvh_h = strip_comments(read("kernel/device/optix/bvh.h"))
        self.assertNotIn("optixTrace(", bvh_h)
        intersect = function_body(bvh_h, "ccl_device_intersect bool scene_intersect(")
        self.assertIn("optixTraverse(", intersect)
        self.assertIn("optixHitObjectIsHit()", intersect)
        self.assertIn("get_hit_object_intersection(isect)", intersect)
        self.assertIn("isect->t = ray->tmax;", intersect)
        vol = function_body(bvh_h, "ccl_device_intersect bool scene_intersect_volume(")
        self.assertIn("optixTraverse(", vol)
        self.assertIn("get_hit_object_intersection(isect)", vol)


class CUDASimpleSurfaceTests(unittest.TestCase):
    def test_enum_keeps_gpu_integrator_queue_count_unchanged(self):
        types_h = strip_comments(read("kernel/types.h"))
        enum_body = function_body(types_h, "enum DeviceKernel : int")
        self.assertLess(
            enum_body.index("DEVICE_KERNEL_INTEGRATOR_MEGAKERNEL"),
            enum_body.index("DEVICE_KERNEL_INTEGRATOR_SHADE_SURFACE_SIMPLE"),
        )
        self.assertLess(
            enum_body.index("DEVICE_KERNEL_PREFIX_SUM"),
            enum_body.index("DEVICE_KERNEL_INTEGRATOR_SHADE_SURFACE_SIMPLE"),
        )
        self.assertIn("DEVICE_GPU_KERNEL_INTEGRATOR_NUM = DEVICE_KERNEL_INTEGRATOR_MEGAKERNEL", types_h)

    def test_simple_surface_is_cuda_optional_and_preserves_queue_slot(self):
        kernel_cpp = strip_comments(read("device/kernel.cpp"))
        has_gpu = function_body(kernel_cpp, "bool device_kernel_has_gpu_function(")
        self.assertIn("DEVICE_KERNEL_INTEGRATOR_SHADE_SURFACE_SIMPLE", has_gpu)

        cuda_kernel_cpp = strip_comments(read("device/cuda/kernel.cpp"))
        self.assertIn("DEVICE_KERNEL_INTEGRATOR_SHADE_SURFACE_SIMPLE", cuda_kernel_cpp)

        cuda_queue_cpp = strip_comments(read("device/cuda/queue.cpp"))
        enqueue = function_body(cuda_queue_cpp, "bool CUDADeviceQueue::enqueue(")
        self.assertIn("KERNEL_FEATURE_SURFACE_SIMPLE_UNSUPPORTED", enqueue)
        self.assertIn("DEVICE_KERNEL_INTEGRATOR_SHADE_SURFACE_SIMPLE", enqueue)

        shade_h = strip_comments(read("kernel/integrator/shade_surface.h"))
        simple_fn = function_body(shade_h, "ccl_device_forceinline void integrator_shade_surface_simple(")
        self.assertIn("KERNEL_FEATURE_NODE_MASK_SURFACE_SIMPLE", simple_fn)
        self.assertIn("DEVICE_KERNEL_INTEGRATOR_SHADE_SURFACE", simple_fn)
        self.assertNotIn("DEVICE_KERNEL_INTEGRATOR_SHADE_SURFACE_SIMPLE", simple_fn)

        config_h = strip_comments(read("kernel/device/cuda/config.h"))
        self.assertIn("GPU_KERNEL_BLOCK_NUM_THREADS_SIMPLE 192", config_h)
        self.assertIn("GPU_KERNEL_MAX_REGISTERS_SIMPLE 112", config_h)

        oneapi_cpp = strip_comments(read("kernel/device/oneapi/kernel.cpp"))
        self.assertIn("case DEVICE_KERNEL_INTEGRATOR_SHADE_SURFACE_SIMPLE:", oneapi_cpp)

    def test_cuda_pins_small_control_buffers(self):
        cuda_cpp = strip_comments(read("device/cuda/device_impl.cpp"))
        alloc_fn = function_body(cuda_cpp, "void *CUDADevice::host_alloc(")
        free_fn = function_body(cuda_cpp, "void CUDADevice::host_free(")
        self.assertIn("PINNED_HOST_ALLOC_MAX_BYTES", alloc_fn)
        self.assertIn("cuMemHostAlloc", alloc_fn)
        self.assertIn("pinned_host_allocs_.insert", alloc_fn)
        self.assertIn("pinned_host_allocs_.erase", free_fn)
        self.assertIn("cuMemFreeHost", free_fn)


class SharedGPUOptimizationTests(unittest.TestCase):
    def test_gpu_device_load_image_info_has_lock_free_fast_path(self):
        dev_h = strip_comments(read("device/device.h"))
        self.assertIn("std::atomic<bool> need_image_info", dev_h)
        dev_cpp = strip_comments(read("device/device.cpp"))
        fn = function_body(dev_cpp, "bool GPUDevice::load_image_info(")
        self.assertLess(
            fn.index("need_image_info.load(std::memory_order_acquire)"),
            fn.index("image_info_resize_mutex"),
        )

    def test_path_trace_work_gpu_skips_sorting_for_single_shader_scenes(self):
        ptw_cpp = strip_comments(read("integrator/path_trace_work_gpu.cpp"))
        uses_sort = function_body(ptw_cpp, "bool PathTraceWorkGPU::kernel_uses_sorting(")
        self.assertIn("max_shaders <= 1", uses_sort)
        alloc_sort = function_body(ptw_cpp, "void PathTraceWorkGPU::alloc_integrator_sorting()")
        self.assertIn("max_shaders <= 1", alloc_sort)
        self.assertIn("sort_partition_divisor = max(max_num_paths_, 1);", alloc_sort)


if __name__ == "__main__":
    unittest.main()
