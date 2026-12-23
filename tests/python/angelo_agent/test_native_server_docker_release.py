# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host-side validation of Linux Dockerfiles, docker-compose, CMake presets, CUDA build hooks & shell entrypoints."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import json
import re
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
DOCKER_DIR = ROOT / "build_files" / "docker" / "angelo-server"
CMAKE_DIR = ROOT / "build_files" / "cmake" / "config"
SCRIPTS_DIR = ROOT / "scripts" / "angelo"


class TestServerDockerAndCmakeConfigs(unittest.TestCase):
    def test_dockerfiles_non_root_and_runtime_env(self):
        for fname in ("Dockerfile.cpu", "Dockerfile.gpu"):
            p = DOCKER_DIR / fname
            self.assertTrue(p.is_file(), f"Missing {p}")
            txt = p.read_text(encoding="utf-8")
            self.assertIn("USER angelo", txt, f"{fname} must drop to non-root USER angelo")
            self.assertIn("findutils", txt, f"{fname} must install findutils for Rocky 8 minimal")
            self.assertIn("shadow-utils", txt, f"{fname} must install shadow-utils for useradd")
            self.assertIn("HEALTHCHECK", txt, f"{fname} must declare container HEALTHCHECK")
            self.assertIn("ANGELO_HEADLESS=1", txt)
            self.assertIn("ANGELO_DISABLE_KEYCHAIN=1", txt)
            self.assertIn("ANGELO_DISABLE_LOCAL_CLI=1", txt)
            self.assertIn("ANGELO_SERVER_MODE=both", txt)
            self.assertIn("ANGELO_SERVER_MAX_WORKER_RSS_MB=", txt)
            self.assertIn("ANGELO_AGENT_IDLE_SECONDS=", txt)
            self.assertIn("ARG ANGELO_INCLUDE_AGENT_RUNTIME=1", txt)
            self.assertIn("COPY scripts/angelo/server_async_api.py", txt)
            self.assertIn("COPY scripts/angelo/angelo_server_mcp.py", txt)
            self.assertIn("COPY scripts/angelo/angelo_headless_app.py", txt)
            self.assertIn('ENTRYPOINT ["/usr/local/bin/angelo-server"]', txt)
            self.assertIn("EXPOSE 8420", txt)
            self.assertNotIn(
                '-name "__pycache__"',
                txt,
                f"{fname} must keep precompiled runtime __pycache__/*.pyc files for fast cold worker startup",
            )

        gpu_txt = (DOCKER_DIR / "Dockerfile.gpu").read_text(encoding="utf-8")
        self.assertIn("docker.io/nvidia/cuda:", gpu_txt, "Must use fully-qualified registry for Podman/CRI-O")
        self.assertIn("libEGL_nvidia.so.0", gpu_txt)
        self.assertIn("NVIDIA_DRIVER_CAPABILITIES=compute,graphics,utility,video", gpu_txt)
        # Verify the embedded NVIDIA EGL ICD JSON snippet parses cleanly
        m = re.search(r"'(\{)'\s*\\\s*'([^']+)'\s*\\\s*'([^']+)'\s*\\\s*'(\})'", gpu_txt)
        self.assertIsNotNone(m, "Dockerfile.gpu must emit valid NVIDIA EGL ICD JSON")
        icd = json.loads("\n".join(m.groups()))
        self.assertEqual(icd["ICD"]["library_path"], "libEGL_nvidia.so.0")

    def test_docker_compose_cpu_and_gpu_services(self):
        comp = (DOCKER_DIR / "docker-compose.yml").read_text(encoding="utf-8")
        self.assertIn("angelo-server-cpu:", comp)
        self.assertIn("angelo-server-gpu:", comp)
        self.assertIn("ANGELO_SERVER_AUTH_TOKEN", comp)
        self.assertIn("ANGELO_SERVER_HARD_WORKER_RSS_MB", comp)
        self.assertIn("ANGELO_SERVER_MAX_TOTAL_RSS_MB", comp)
        self.assertIn("ANGELO_SERVER_PARK_ON_SHUTDOWN", comp)
        self.assertIn("ANGELO_SERVER_PERSIST_DIR", comp)
        self.assertIn("ANGELO_AGENT_ALLOW_REQUEST_TOKEN", comp)
        self.assertIn("stop_grace_period: 60s", comp)
        self.assertIn("127.0.0.1", comp)
        self.assertIn("angelo_persist_cpu:", comp)
        self.assertIn("angelo_persist_gpu:", comp)
        self.assertIn("dockerfile: build_files/docker/angelo-server/Dockerfile.cpu", comp)
        self.assertIn("dockerfile: build_files/docker/angelo-server/Dockerfile.gpu", comp)
        self.assertIn("driver: nvidia", comp)

    def test_cmake_server_presets_and_native_lib_installs(self):
        cpu = (CMAKE_DIR / "angelo_server_cpu.cmake").read_text(encoding="utf-8")
        gpu = (CMAKE_DIR / "angelo_server_gpu.cmake").read_text(encoding="utf-8")
        self.assertIn("WITH_HEADLESS", cpu)
        self.assertIn("WITH_INSTALL_PORTABLE", cpu)
        self.assertIn("WITH_CYCLES_DEVICE_CUDA", cpu)
        for unused_flag in (
            "set(WITH_JOLT                      OFF",
            "set(WITH_FREESTYLE                 OFF",
            "set(WITH_IMAGE_CINEON              OFF",
            "set(WITH_HARU                      OFF",
            "set(WITH_POTRACE                   OFF",
        ):
            self.assertIn(unused_flag, cpu, f"Expected unused server lib disabled: {unused_flag}")
        # MaterialX (USD usdMtlx) and OpenJPEG (static Linux FFmpeg libavcodec) must remain ON.
        self.assertIn("set(WITH_MATERIALX                 ON", cpu)
        self.assertIn("set(WITH_IMAGE_OPENJPEG            ON", cpu)
        cpu_df = (DOCKER_DIR / "Dockerfile.cpu").read_text(encoding="utf-8")
        self.assertIn("libglvnd-glx", cpu_df, "Dockerfile.cpu must install libglvnd-glx for libusd_ms.so")
        self.assertNotIn("io_curve_svg", cpu_df)
        self.assertNotIn("pose_library", cpu_df)
        self.assertNotIn("studiolights", (DOCKER_DIR / "Dockerfile.gpu").read_text(encoding="utf-8"))
        self.assertIn('include("${CMAKE_CURRENT_LIST_DIR}/angelo_server_cpu.cmake")', gpu)
        self.assertIn("set(WITH_OPENGL_BACKEND", gpu)
        self.assertIn("ANGELO_DEFORMABLE_ENABLE_CUDA", gpu)
        self.assertIn("ANGELO_GPU_SIM_ENABLE_CUDA", gpu)

        intern_cm = (ROOT / "intern" / "CMakeLists.txt").read_text(encoding="utf-8")
        self.assertIn("add_subdirectory(angelo_deformable)", intern_cm)
        self.assertIn("add_subdirectory(angelo_gpu_sim)", intern_cm)

        creator_cm = (ROOT / "source" / "creator" / "CMakeLists.txt").read_text(encoding="utf-8")
        self.assertIn("TARGET bf_intern_angelo_deformable", creator_cm)
        self.assertIn("TARGET bf_intern_angelo_gpu_sim", creator_cm)

        gpu_sim_cm = (ROOT / "intern" / "angelo_gpu_sim" / "CMakeLists.txt").read_text(encoding="utf-8")
        self.assertIn("ANGELO_GPU_SIM_ENABLE_CUDA", gpu_sim_cm)
        self.assertIn("gpu_sim_cuda.cu", gpu_sim_cm)
        self.assertIn("gpu_sim_metal.mm", gpu_sim_cm)

    def test_shell_scripts_syntax_clean(self):
        for sh_name in ("build_server_linux.sh", "angelo_server_entrypoint.sh", "publish_server_images.sh"):
            sh_path = SCRIPTS_DIR / sh_name
            self.assertTrue(sh_path.is_file(), f"Missing {sh_path}")
            proc = subprocess.run(["bash", "-n", str(sh_path)], capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, f"bash -n failed for {sh_name}: {proc.stderr}")
        help_proc = subprocess.run(
            ["bash", str(SCRIPTS_DIR / "publish_server_images.sh"), "--help"],
            capture_output=True, text=True,
        )
        self.assertEqual(help_proc.returncode, 0, f"publish_server_images.sh --help failed: {help_proc.stderr}")
        self.assertIn("--registry", help_proc.stdout)
        self.assertIn("--digest-out", help_proc.stdout)
        self.assertIn("--push", help_proc.stdout)
        self.assertIn("--platform", help_proc.stdout)
        self.assertIn("3.3.1", help_proc.stdout)

    def test_one_command_deploy_manifests(self):
        deploy_dir = DOCKER_DIR / "deploy"
        cr_gpu = (deploy_dir / "cloudrun-gpu.yaml").read_text(encoding="utf-8")
        cr_cpu = (deploy_dir / "cloudrun-cpu.yaml").read_text(encoding="utf-8")
        for name, txt in (("cloudrun-gpu.yaml", cr_gpu), ("cloudrun-cpu.yaml", cr_cpu)):
            self.assertIn("containerPort: 8420", txt, name)
            self.assertIn("path: /healthz", txt, name)
            self.assertIn("path: /readyz", txt, name)
            self.assertIn("ANGELO_SERVER_AUTH_TOKEN", txt, name)
            self.assertIn("ANGELO_SERVER_HARD_WORKER_RSS_MB", txt, name)
            self.assertIn("ANGELO_SERVER_MAX_TOTAL_RSS_MB", txt, name)
            self.assertIn("ANGELO_SERVER_PARK_ON_IDLE", txt, name)
            self.assertIn("ANGELO_SERVER_PARK_ON_SHUTDOWN", txt, name)
            self.assertIn("ANGELO_SERVER_PERSIST_DIR", txt, name)
            self.assertIn("execution-environment: gen2", txt, name)
            self.assertIn('maxScale: "1"', txt, name)
            self.assertIn("secretKeyRef:", txt, name)
            self.assertNotIn("call-me-sensei", txt, f"{name} must not hardcode private GCP project IDs")
        self.assertIn("nvidia-l4", cr_gpu)
        self.assertIn("nvidia.com/gpu:", cr_gpu)
        self.assertIn("ANGELO_SERVER_CPU_AUTHOR", cr_gpu)
        self.assertIn("ANGELO_CACHE_DIR", cr_gpu)

        fc_cpu = (deploy_dir / "alibabacloud-fc3-cpu.yaml").read_text(encoding="utf-8")
        fc_gpu = (deploy_dir / "alibabacloud-fc3-gpu.yaml").read_text(encoding="utf-8")
        for name, txt in (("alibabacloud-fc3-cpu.yaml", fc_cpu), ("alibabacloud-fc3-gpu.yaml", fc_gpu)):
            self.assertIn("edition: 3.0.0", txt, name)
            self.assertIn("component: fc3", txt, name)
            self.assertIn("port: 8420", txt, name)
            self.assertIn("httpGetUrl: /readyz", txt, name)
            self.assertIn("handler: GET /pre-stop", txt, name)
            self.assertIn("ANGELO_SERVER_AUTH_TOKEN: ${env(ANGELO_SERVER_AUTH_TOKEN)}", txt, name)
            self.assertIn("ANGELO_SERVER_HARD_WORKER_RSS_MB", txt, name)
            self.assertIn("ANGELO_SERVER_PARK_ON_SHUTDOWN", txt, name)
            self.assertIn("ANGELO_SERVER_PERSIST_DIR", txt, name)
            self.assertIn("sessionAffinity: HEADER_FIELD", txt, name)
            self.assertNotIn("call-me-sensei", txt, name)
        self.assertIn("fc.gpu.ampere.1", fc_gpu)
        self.assertIn("cpu: 8", fc_gpu)
        self.assertIn("memorySize: 32768", fc_gpu)
        self.assertIn("ANGELO_SERVER_CPU_AUTHOR", fc_gpu)

        ros = (deploy_dir / "alibabacloud-ros.yaml").read_text(encoding="utf-8")
        self.assertIn("ROSTemplateFormatVersion: '2015-09-01'", ros)
        self.assertIn("ALIYUN::FC3::Function", ros)
        self.assertIn("ALIYUN::FC3::Trigger", ros)
        self.assertIn("Handler: index.handler", ros)
        self.assertIn("Port: 8420", ros)
        self.assertIn("HttpGetUrl: /readyz", ros)
        self.assertIn("Handler: GET /pre-stop", ros)
        self.assertIn("NoEcho: true", ros)
        self.assertIn("OPENAI_API_KEY:", ros)
        self.assertIn("GEMINI_API_KEY:", ros)
        self.assertIn("ANGELO_AGENT_ALLOW_REQUEST_TOKEN", ros)
        self.assertIn("ANGELO_SERVER_PARK_ON_SHUTDOWN", ros)
        self.assertIn("ANGELO_SERVER_PERSIST_DIR", ros)
        self.assertIn("EndpointUrl:", ros)
        self.assertNotIn("call-me-sensei", ros)

        rp_raw = (deploy_dir / "runpod-template.json").read_text(encoding="utf-8")
        rp = json.loads(rp_raw)
        self.assertEqual(rp["name"], "angelo-server-gpu")
        self.assertIn("8420/http", rp["ports"])
        env_map = {item["key"]: item["value"] for item in rp["env"]}
        self.assertIn("ANGELO_SERVER_AUTH_TOKEN", env_map)
        self.assertEqual(env_map["ANGELO_SERVER_AUTH_TOKEN"], "", "RunPod template must not ship a hardcoded token")
        self.assertIn("ANGELO_SERVER_WORKERS", env_map)

    def test_gpu_sim_cuda_source_4_of_4_parity_and_no_stubs(self):
        cu = (ROOT / "intern" / "angelo_gpu_sim" / "gpu_sim_cuda.cu").read_text(encoding="utf-8")
        for sym in (
            "angelo_gpu_sim_cuda_available",
            "angelo_gpu_sim_cuda_smoke",
            "angelo_gpu_sim_cuda_liquid",
            "angelo_gpu_sim_cuda_erosion",
            "angelo_gpu_sim_cuda_proctex",
            "cu_smoke_vort_curl",
            "cu_pbf_density_lambda",
            "cu_pbf_delta_collide",
            "cu_ero_rain_flux",
            "cu_proctex_pattern",
        ):
            self.assertIn(sym, cu, f"Missing CUDA kernel/entrypoint: {sym}")
        self.assertNotIn("return -29", cu, "CUDA PBF liquid must be implemented, not stubbed")

    def test_deformable_cuda_source_full_gpu_parity_no_cpu_fallback(self):
        cu = (ROOT / "intern" / "angelo_deformable" / "deformable_cuda.cu").read_text(encoding="utf-8")
        for sym in (
            "cu_predict_step",
            "cu_body_bvh_query",
            "cu_vt_knn",
            "cu_ee_knn",
            "cu_cloth_stretch_grad",
            "cu_cloth_bend_grad",
            "cu_tet_grad",
            "cu_self_vt_grad",
            "cu_self_ee_grad",
            "cu_gemm_nt",
            "cu_dat_vt_clip",
            "cu_dat_ee_clip",
            "cuda_neural_forward_eval",
            "ANGELO_DEF_BACKEND_CUDA",
        ):
            self.assertIn(sym, cu, f"Missing full-GPU CUDA deformable kernel/entrypoint: {sym}")
        self.assertNotIn("cpu_step_frame(", cu, "cuda_step_frame must run natively on CUDA GPU, not delegate to CPU")


if __name__ == "__main__":
    unittest.main()
