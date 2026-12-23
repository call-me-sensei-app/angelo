# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Whether this machine can run a motion model: the one capability check (doc/angelo/ai_motion.rst, "Who can run it").

Generated motion is for a capable machine (the maintainer, 2026-10-24: no degraded modes below the bar). Each engine
has its bar; below it the card says, in plain words, what is missing, and nothing downloads or runs. There is no CPU
fallback for Kimodo and no "try anyway".

* **Kimodo** (``kimodo``): an NVIDIA GPU (CUDA compute capability ``KIMODO_MIN_COMPUTE`` or newer) with
  ``KIMODO_MIN_VRAM_GB`` of video memory, a driver new enough for the runtime's CUDA (``MIN_DRIVER``), Windows or
  Linux on x86-64. Its 8-billion-parameter text encoder runs on the GPU when the card has ``KIMODO_ENCODER_VRAM_GB``,
  otherwise on the CPU, which then needs ``KIMODO_ENCODER_RAM_GB`` of system memory (measured: NVIDIA's README,
  ~17 GB on the GPU, <3 GB with the encoder on the CPU).
* **MotionBricks** (``motionbricks``): ONNX Runtime on the CPU, so any 64-bit Windows or Linux PC (x86-64 or Arm) or
  Apple Silicon Mac on macOS ``MOTIONBRICKS_MIN_MACOS`` or later, with ``MOTIONBRICKS_MIN_RAM_GB`` of memory; no GPU (one in-between takes 40-55 ms on a cloud
  vCPU, measured, so a GPU would save nothing a person notices).
* **Disk**: the pack's size plus the runtime plus ``DISK_SPARE_GB`` free where it installs.

``assess`` is pure (host-tested); ``probe`` reads the facts: ``nvidia-smi`` (the NVIDIA driver's own tool, in a child
process with a time limit, so a hung driver can't stall Angelo), the platform, memory and free disk. No bpy at import.
"""

import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field

KIMODO_MIN_COMPUTE = (7, 5)     # Turing (T4, RTX 20) and newer: what the runtime's CUDA wheels support.
KIMODO_MIN_VRAM_GB = 6.0        # The denoiser and its working memory with the encoder on the CPU, with room.
KIMODO_ENCODER_VRAM_GB = 20.0   # Enough to keep the bf16 encoder (16 GB) on the GPU beside the denoiser.
KIMODO_ENCODER_RAM_GB = 32.0    # The encoder on the CPU (16 GB) beside Angelo and the system.
MOTIONBRICKS_MIN_MACOS = (14, 0)   # ONNX Runtime's Mac wheels.
MOTIONBRICKS_MIN_RAM_GB = 8.0     # The 760 MB FP32 graph and ONNX Runtime's working memory beside Angelo.
# Where ONNX Runtime publishes CPU wheels for Python 3.12 and the private runtime has a Python (motion_runtime.PYTHON:
# x86-64 Windows and Linux, Apple silicon; Arm Linux has no runtime yet, so it isn't offered, NIT 4).
MOTIONBRICKS_PLATFORMS = {("win32", "amd64"), ("win32", "x86_64"), ("linux", "x86_64"), ("darwin", "arm64")}
MIN_DRIVER = {"linux": (525, 60), "win32": (528, 33)}   # CUDA 12's minimum drivers.
RUNTIME_GB = {"kimodo": 6.0, "motionbricks": 0.5, "kimodo_ggml": 0.25}   # The private runtime of each pack.
GGML_MIN_MACOS = (14, 0)
GGML_MIN_RAM_GB = 8.0
GGML_PLATFORMS = {("win32", "amd64"), ("win32", "x86_64"), ("linux", "x86_64"), ("darwin", "arm64")}
DISK_SPARE_GB = 2.0
PROBE_TIMEOUT_S = 8


@dataclass(frozen=True)
class Gpu:
    name: str
    vram_gb: float
    driver: tuple            # (major, minor)
    compute: tuple           # (major, minor)
    index: int = 0           # nvidia-smi's index (PCI bus order): the worker is pinned to it (break-it NIT1).
    uuid: str = ""           # "GPU-..." (a CUDA_VISIBLE_DEVICES entry may name it).


@dataclass(frozen=True)
class Facts:
    platform: str            # sys.platform: "linux", "win32", "darwin".
    machine: str             # platform.machine(), lower case.
    ram_gb: float
    free_disk_gb: float
    gpus: tuple = ()         # NVIDIA GPUs only.
    macos: tuple = ()        # (major, minor) on a Mac.


@dataclass(frozen=True)
class Verdict:
    pack: str                # The pack this machine would download, "" when it can't run the engine.
    ok: bool
    missing: tuple = field(default_factory=tuple)   # (code, {details}) pairs, in the order the card lists them.
    gpu: str = ""
    encoder_on: str = ""     # Kimodo: "gpu" or "cpu".
    gpu_index: int = -1      # Kimodo: the chosen GPU's nvidia-smi index, -1 without one.

    def codes(self):
        return [code for code, _ in self.missing]


def _best(gpus):
    return max(gpus, key=lambda g: (g.compute, g.vram_gb)) if gpus else None


def visible(gpus, environ=None):
    """(the GPUs the worker may use, whether the person chose them). With the person's own ``CUDA_VISIBLE_DEVICES``
    the worker keeps it and runs on the first device it names, so the verdict is about that GPU: named by UUID, or by
    index in PCI bus order (``CUDA_DEVICE_ORDER=PCI_BUS_ID``, nvidia-smi's order); by index in CUDA's own order
    (fastest first, which nvidia-smi doesn't show) it could be any listed GPU, so the weakest stands for it; empty
    or ``-1``: none."""
    env = os.environ if environ is None else environ
    value = next((v for k, v in env.items() if k.upper() == "CUDA_VISIBLE_DEVICES"), None)
    if value is None:
        return tuple(gpus), False
    order = next((v for k, v in env.items() if k.upper() == "CUDA_DEVICE_ORDER"), "").strip().upper()
    entries = [e.strip() for e in value.split(",") if e.strip()]
    chosen = []
    for entry in entries:
        if entry.startswith("-"):
            break   # CUDA stops at the first invalid entry.
        if entry.upper().startswith(("GPU-", "MIG-")):
            match = [g for g in gpus if g.uuid and g.uuid.upper().startswith(entry.upper())]
        elif entry.isdigit() and order == "PCI_BUS_ID":
            match = [g for g in gpus if g.index == int(entry)]
        elif entry.isdigit():
            weakest = min(gpus, key=lambda g: (g.compute, g.vram_gb)) if gpus else None
            match = [weakest] if weakest is not None and int(entry) < len(gpus) else []
        else:
            match = []
        if not match:
            break
        chosen.append(match[0])
    return tuple(chosen[:1]), True


def _driver_ok(facts, gpu):
    need = MIN_DRIVER.get(facts.platform)
    return need is None or tuple(gpu.driver) >= need


def assess(engine, facts, pack_gb, environ=None, *, already_installed=False):
    """The verdict for ``engine`` ("kimodo" or "motionbricks") on a machine with ``facts``; ``pack_gb`` maps each pack
    id to its download size (motion_models.pack_size / 1e9). Kimodo's GPU: the best one, or the one the person's
    ``CUDA_VISIBLE_DEVICES`` gives the worker (``visible``)."""
    x86 = facts.machine in ("x86_64", "amd64")
    gpus, _ = visible(facts.gpus, environ)
    gpu = _best(gpus)
    if engine == "kimodo":
        missing = []
        if facts.platform not in ("linux", "win32") or not x86:
            missing.append(("platform", {"platform": facts.platform}))
        if gpu is None:
            missing.append(("nvidia_gpu", {}))
        else:
            if tuple(gpu.compute) < KIMODO_MIN_COMPUTE:
                missing.append(("gpu_too_old", {"gpu": gpu.name}))
            if gpu.vram_gb < KIMODO_MIN_VRAM_GB:
                missing.append(("vram", {"have": round(gpu.vram_gb, 1), "need": KIMODO_MIN_VRAM_GB}))
            if not _driver_ok(facts, gpu):
                need = MIN_DRIVER[facts.platform]
                missing.append(("driver", {"have": "%d.%02d" % tuple(gpu.driver), "need": "%d.%02d" % need}))
        encoder = "gpu" if gpu is not None and gpu.vram_gb >= KIMODO_ENCODER_VRAM_GB else "cpu"
        if encoder == "cpu" and facts.ram_gb < KIMODO_ENCODER_RAM_GB:
            missing.append(("ram", {"have": round(facts.ram_gb, 1), "need": KIMODO_ENCODER_RAM_GB}))
        pack = "kimodo"
    elif engine == "motionbricks":
        missing, encoder, pack = [], "", "motionbricks"
        if (facts.platform, facts.machine) not in MOTIONBRICKS_PLATFORMS:
            pack = ""
            missing.append(("platform", {"platform": facts.platform}))
        elif facts.platform == "darwin" and tuple(facts.macos) < MOTIONBRICKS_MIN_MACOS:
            missing.append(("macos", {"have": "%d.%d" % tuple((tuple(facts.macos) + (0, 0))[:2]),
                                      "need": "%d.%d" % MOTIONBRICKS_MIN_MACOS}))
        if facts.ram_gb < MOTIONBRICKS_MIN_RAM_GB:
            missing.append(("ram", {"have": round(facts.ram_gb, 1), "need": MOTIONBRICKS_MIN_RAM_GB}))
    elif engine == "kimodo_ggml":
        from . import motion_ggml
        missing, pack = [], "kimodo_ggml"
        encoder = motion_ggml.detect_ggml_backend(facts)
        if (facts.platform, facts.machine) not in GGML_PLATFORMS:
            pack = ""
            missing.append(("platform", {"platform": facts.platform}))
        elif facts.platform == "darwin" and tuple(facts.macos) < GGML_MIN_MACOS:
            missing.append(("macos", {"have": "%d.%d" % tuple((tuple(facts.macos) + (0, 0))[:2]),
                                      "need": "%d.%d" % GGML_MIN_MACOS}))
        if facts.ram_gb < GGML_MIN_RAM_GB:
            missing.append(("ram", {"have": round(facts.ram_gb, 1), "need": GGML_MIN_RAM_GB}))
    else:
        raise ValueError("unknown engine %r" % engine)
    if pack:
        if already_installed:
            need = 0.25   # Already installed: only temporary clip scratch space needed at run time.
        else:
            need = pack_gb.get(pack, 5.6 if pack == "kimodo_ggml" else 0.0) + RUNTIME_GB[pack] + DISK_SPARE_GB
        if facts.free_disk_gb < need:
            missing.append(("disk", {"have": round(facts.free_disk_gb, 1), "need": round(need, 1)}))
    ok = not missing
    return Verdict(pack, ok, tuple(missing), gpu.name if gpu else (encoder.upper() if engine == "kimodo_ggml" and ok else ""),
                   encoder if ok else "", gpu.index if gpu is not None and engine == "kimodo" else -1)


def choose_motion_engine(base, facts, pack_gb, environ=None):
    """Pick the best local text-to-motion engine (``kimodo`` CUDA vs ``kimodo_ggml`` Metal/Vulkan/CPU)."""
    from . import motion_ggml, motion_install, motion_runtime
    cuda_ready = base is not None and motion_install.installed(base, "kimodo") and motion_runtime.installed(base, "kimodo")
    ggml_ready = base is not None and motion_ggml.ggml_installed(base)
    cuda_v = assess("kimodo", facts, pack_gb, environ, already_installed=cuda_ready)
    ggml_v = assess("kimodo_ggml", facts, pack_gb, environ, already_installed=ggml_ready)
    if cuda_v.ok and cuda_ready:
        return "kimodo", cuda_v
    if ggml_v.ok and ggml_ready:
        return "kimodo_ggml", ggml_v
    if cuda_v.ok:
        return "kimodo", cuda_v
    if ggml_v.ok:
        return "kimodo_ggml", ggml_v
    return "kimodo", cuda_v


def _version(text):
    parts = [p for p in text.strip().split(".") if p.isdigit()]
    return tuple(int(p) for p in (parts + ["0", "0"])[:2])


def parse_nvidia_smi(text):
    """GPUs from ``nvidia-smi --query-gpu=name,memory.total,driver_version,compute_cap,index,uuid
    --format=csv,noheader,nounits`` (a line without the index takes its position; without the uuid, none)."""
    gpus = []
    for line in text.splitlines():
        cells = [c.strip() for c in line.split(",")]
        if len(cells) not in (4, 5, 6) or not cells[0]:
            continue
        try:
            vram = float(cells[1]) / 1024.0   # MiB -> GiB.
            index = int(cells[4]) if len(cells) >= 5 else len(gpus)
        except ValueError:
            continue
        gpus.append(Gpu(cells[0][:80], vram, _version(cells[2]), _version(cells[3]), index,
                        cells[5][:64] if len(cells) == 6 else ""))
    return tuple(gpus)


def _nvidia_smi():
    names = ["nvidia-smi"]
    if sys.platform == "win32":
        root = os.environ.get("SystemRoot", r"C:\Windows")
        names.append(os.path.join(root, "System32", "nvidia-smi.exe"))
    for name in names:
        exe = shutil.which(name) or (name if os.path.isabs(name) and os.path.exists(name) else None)
        if not exe:
            continue
        try:
            done = subprocess.run([exe, "--query-gpu=name,memory.total,driver_version,compute_cap,index,uuid",
                                   "--format=csv,noheader,nounits"], capture_output=True, text=True,
                                  timeout=PROBE_TIMEOUT_S, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except (OSError, subprocess.SubprocessError):
            continue
        if done.returncode == 0:
            return parse_nvidia_smi(done.stdout)
    return ()


CACHE_S = 600.0   # Seconds a probe's facts stand for (the card's check fills it; a job then starts without probing).
_cache = {}


def remember(install_root, facts):
    _cache[str(install_root)] = (time.monotonic(), facts)


def recent(install_root):
    """The facts a probe of ``install_root`` found in the last ``CACHE_S`` seconds, or None."""
    hit = _cache.get(str(install_root))
    return hit[1] if hit is not None and time.monotonic() - hit[0] < CACHE_S else None


def _existing_ancestor(path):
    cur = Path(path)
    while not cur.exists() and cur.parent != cur:
        cur = cur.parent
    return cur


def probe(install_root, *, create=True):
    """This machine's facts (a few hundred milliseconds: run it off the main thread)."""
    from .parallel_capability import _memory_gb
    from . import owned_paths
    free = 0.0
    if install_root:
        try:
            if create:
                os.makedirs(owned_paths.require_writable(install_root), exist_ok=True)   # The motion folder (C vouches).
                free = shutil.disk_usage(install_root).free / 1e9
            else:
                free = shutil.disk_usage(_existing_ancestor(install_root)).free / 1e9
        except OSError:
            free = 0.0
    gpus = () if sys.platform == "darwin" else _nvidia_smi()
    macos = _version(platform.mac_ver()[0]) if sys.platform == "darwin" else ()
    facts = Facts(sys.platform, platform.machine().lower(), _memory_gb(), free, gpus, macos)
    if install_root:
        remember(install_root, facts)
    return facts
