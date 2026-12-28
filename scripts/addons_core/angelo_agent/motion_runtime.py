# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Angelo's private motion runtime: its own Python with PyTorch, for the motion worker (doc/angelo/ai_motion.rst,
"The runtime").

Blender's Python never loads PyTorch or CUDA: the motion model runs in a separate Python that Angelo installs on
demand in its motion folder (``motion_install.root()/runtime/<engine>``), from pinned files only:

* the interpreter: a python-build-standalone ``install_only`` build (``PYTHON``), its size and SHA-256 pinned,
  downloaded from its GitHub release and unpacked;
* the packages: ``pip install --require-hashes --only-binary :all: --no-deps`` from a lock file
  (``motion_runtime_<engine>-<platform>.lock`` beside this module: every wheel's exact version and SHA-256), from PyPI and,
  for PyTorch's CUDA build, download.pytorch.org: the official CDNs, so the files never pass through Angelo's
  servers (the infrastructure rule), and pip refuses any file whose digest isn't the lock's;
* pure-Python packages published only as source (NVIDIA's Apache-2.0 ``kimodo`` at a pinned commit,
  ``antlr4-python3-runtime``), unpacked from pinned archives (``SOURCES``).

The runtime folder is in Angelo's motion folder, which agent scripts can't write (``motion_install``); before it
starts, the interpreter is vouched for as a program (``owned_paths.vouch_program``), so C starts exactly that file.
No bpy.
"""

import os
import re
import shutil
import time
import subprocess
import sys
import tarfile
from pathlib import Path

from . import motion_engine, motion_install, owned_paths, update_download

PYTHON_RELEASE = "20261110"
PYTHON = {   # (url, size, sha256) of python-build-standalone's install_only build of CPython 3.12.16.
    "linux": ("https://github.com/astral-sh/python-build-standalone/releases/download/20261110/"
              "cpython-3.12.16%2B20261110-x86_64-unknown-linux-gnu-install_only.tar.gz", 68163679,
              "c2f87d4b4e8db3abddb0f116c6ccfc503d0cbdbb9ee8faacddad1b679ec12e99"),
    "win32": ("https://github.com/astral-sh/python-build-standalone/releases/download/20261110/"
              "cpython-3.12.16%2B20261110-x86_64-pc-windows-msvc-install_only.tar.gz", 47438699,
              "e23fe5b16926de1d81661b1a97352e89fb167549c55a6825796ccd0f32ec7f1b"),
    "darwin": ("https://github.com/astral-sh/python-build-standalone/releases/download/20261110/"
               "cpython-3.12.16%2B20261110-aarch64-apple-darwin-install_only.tar.gz", 25371130,
               "e956e60bc9465d577ef8062059aa05cd3a2665b4b8678a2ed24e432368330b8f"),
}
# Pure-Python packages that exist only as source, unpacked from their pinned archives into the runtime's
# site-packages (no build step, so nothing unpinned runs to install them; the lock leaves them out with
# ``--no-emit-package``): NVIDIA's kimodo (Apache-2.0) at a pinned commit, and antlr4-python3-runtime 4.9.3 (BSD-3, the
# version omegaconf requires; PyPI has no wheel of it). GitHub's archive of one commit has been byte-stable; if it ever
# changes, the digest check refuses it and the install fails closed.
SOURCES = {"kimodo": (
    ("https://codeload.github.com/nv-tlabs/kimodo/tar.gz/e1c219c99b4b94ba48be1fb6a1cbc64ecee4c954", 47578224,
     "fa572c9f41404bb64c53e942f9d3810081f8b6de4e79afea0f428dacfd15fb24",
     "kimodo-e1c219c99b4b94ba48be1fb6a1cbc64ecee4c954/kimodo/"),
    ("https://files.pythonhosted.org/packages/3e/38/7859ff46355f76f8d19459005ca000b6e7012f2f1ca597746cbcd1fbfe5e/"
     "antlr4-python3-runtime-4.9.3.tar.gz", 117034,
     "f224469b4168294902bb1efa80a8bf7855f24c99aef99cbefc1bcd3cce77881b", "antlr4-python3-runtime-4.9.3/src/antlr4/"),
)}
INDEXES = {"kimodo": ("https://pypi.org/simple", "https://download.pytorch.org/whl/cu126"),
           "motionbricks": ("https://pypi.org/simple",),
           "video_capture": ("https://pypi.org/simple",)}
PIP_SOCKET_TIMEOUT_S = 60   # Per connection: a stalled one is retried (5 times), never the whole install timed out.
VERIFY = {
    "kimodo": ("torch", "kimodo", "transformers"),
    "motionbricks": ("onnxruntime", "numpy"),
    "video_capture": ("mediapipe", "mediapipe.tasks.python.vision", "ai_edge_litert.interpreter", "cv2"),
}
_engines = {}


class RuntimeError_(Exception):
    def __init__(self, code, detail=""):
        super().__init__("%s: %s" % (code, detail) if detail else code)
        self.code, self.detail = code, detail


def folder(base, engine):
    return Path(base) / "runtime" / ("%s-py312-%s" % (engine, PYTHON_RELEASE))


def python(base, engine, platform=sys.platform):
    root = folder(base, engine) / "python"
    return root / "python.exe" if platform == "win32" else root / "bin" / "python3"


def lock_file(engine, platform=sys.platform):
    """The engine's lock for this platform (``uv pip compile --generate-hashes`` for Python 3.12 on it; the input is
    documented in ai_motion.rst, "The runtime")."""
    return Path(__file__).resolve().parent / ("motion_runtime_%s-%s.lock" % (engine, platform))


def installed(base, engine):
    if engine == "kimodo_ggml":
        from . import motion_ggml
        return motion_ggml.ggml_installed(base)
    marker = folder(base, engine) / "installed.txt"
    try:
        return python(base, engine).exists() and marker.read_text(encoding="utf-8").strip() == _lock_digest(engine)
    except OSError:
        return False


def _lock_digest(engine):
    import hashlib
    return hashlib.sha256(lock_file(engine).read_bytes()).hexdigest()


def _lock_entries(lock):
    """The number of packages a lock pins (one ``name==version`` requirement per entry)."""
    return sum(1 for line in Path(lock).read_text(encoding="utf-8").splitlines()
               if line and not line.startswith((" ", "#", "-")) and "==" in line)


def run_cancellable(argv, env, cancel=None, tick=None, poll_s=0.5, on_line=None):
    """Run a child to its end, killed when ``cancel`` is set (``RuntimeError_("cancelled")``); ``tick()`` is called
    while it runs, ``on_line(line)`` for each line it prints. Returns (exit code, the last output lines)."""
    import threading
    from collections import deque
    tail = deque(maxlen=40)
    process = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=env,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    _children.add(process)   # Ended with Angelo too (``_end_children``): a quit never leaves pip downloading.
    def read():
        for line in process.stdout:
            tail.append(line.rstrip()[:300])
            if on_line is not None:
                on_line(line)
    reader = threading.Thread(target=read, daemon=True, name="angelo-motion-pip")
    reader.start()
    while process.poll() is None:
        if cancel is not None and cancel.is_set():
            process.kill()
            process.wait()
            raise RuntimeError_("cancelled")
        if tick is not None:
            tick()
        time.sleep(poll_s)
    reader.join(timeout=5)
    _children.discard(process)
    return process.returncode, list(tail)


_children = set()
_PROGRESS = re.compile(r"^Progress (\d+) of (\d+)$")


def _pip_version(exe, env, run):
    """(major, minor) of the runtime's pip, (0, 0) when it can't say."""
    try:
        code, tail = run([str(exe), "-I", "-s", "-m", "pip", "--version"], env, None, None)
        match = re.search(r"pip (\d+)\.(\d+)", " ".join(tail)) if code == 0 else None
    except (OSError, TypeError):
        match = None
    return (int(match.group(1)), int(match.group(2))) if match else (0, 0)


def _end_children():
    """At exit (no ``bpy`` here): kill the runtime installer's children still running."""
    for process in list(_children):
        try:
            if process.poll() is None:
                process.kill()
        except OSError:
            pass


import atexit  # noqa: E402
atexit.register(_end_children)


def _pip_cert(target, env):
    """The organization's extra trusted roots (managed policy ``ExtraCACertificates``) for pip too: a bundle of
    certifi's roots and theirs, unless the person gave pip a bundle of their own (``PIP_CERT``). Roots that are set
    but can't be read stop the setup with ``ca_bundle`` (the card says what to check), never a quiet install without
    them that the organization's network then refuses (2.2.0 v6 review r3)."""
    from . import managed_policy
    policy = managed_policy.current()
    extra = policy.extra_ca_certificates
    if any(k.upper() in ("PIP_CERT", "REQUESTS_CA_BUNDLE") for k in env):
        return   # The person's own bundle stands.
    if "ExtraCACertificates" in tuple(policy.problems) + tuple(getattr(policy, "file_problems", ())):
        # Set, but the policy's parser found no readable file there (it keeps only a usable value).
        raise RuntimeError_("ca_bundle", "ExtraCACertificates")
    if not extra:
        return
    try:
        import certifi
        roots = Path(certifi.where()).read_text(encoding="utf-8")
        mine = Path(extra).read_text(encoding="utf-8")
    except (ImportError, OSError, UnicodeDecodeError) as error:
        raise RuntimeError_("ca_bundle", type(error).__name__) from None
    bundle = Path(target) / "ca-bundle.pem"
    bundle.write_text(roots.rstrip() + "\n" + mine.strip() + "\n", encoding="utf-8")
    env["PIP_CERT"] = str(bundle)


def remove(base, engine, stop=True):
    """Remove the engine's runtime folder (its worker stopped first, unless the caller did: ``stop`` False off the
    main thread). Returns bytes freed."""
    if stop:
        stop_all()
    if engine == "kimodo_ggml":
        from . import motion_ggml
        return motion_ggml.remove_ggml(base)
    root = folder(base, engine)
    freed = sum(f.stat().st_size for f in root.rglob("*") if f.is_file()) if root.exists() else 0
    shutil.rmtree(owned_paths.require_writable(root), ignore_errors=True)
    return freed if not root.exists() else 0


def install(base, engine, progress=None, cancel=None, platform=sys.platform, run=run_cancellable):
    """Install the engine's runtime (idempotent); raises RuntimeError_. ``progress(phase, done=0, total=0)`` names
    each step (``packages``: wheels fetched of the lock's total)."""
    if not lock_file(engine, platform).exists():
        raise RuntimeError_("no_lock", "%s on %s" % (engine, platform))
    url, size, sha256 = PYTHON[platform]
    target = folder(base, engine)
    owned_paths.require_writable(Path(base))
    target.mkdir(parents=True, exist_ok=True)
    archive = target / "python.tar.gz"
    if progress:
        progress("python")
    update_download.fetch(update_download.Expected(url, sha256, size), archive, cancel=cancel)
    if not python(base, engine, platform).exists():
        with tarfile.open(archive, "r:gz") as tar:
            tar.extractall(target, filter="data")   # No links out, no absolute paths, no device files.
    exe = python(base, engine, platform)
    if not owned_paths.vouch_program(exe):
        raise RuntimeError_("not_runnable", "the runtime's Python can't be started")
    wheels = target / "wheels"   # Kept until installed: a retry fetches only the wheels still missing (break-it S6).
    wheels.mkdir(exist_ok=True)
    lock = lock_file(engine, platform)
    total = _lock_entries(lock)
    count = lambda: sum(1 for f in wheels.iterdir() if f.suffix == ".whl")   # noqa: E731
    if progress:
        progress("packages", count(), total)
    file_bytes = [0, 0]   # The wheel downloading now: (bytes in, its size), from pip's raw progress lines.

    def heard(line):
        match = _PROGRESS.match(line.strip())
        if match:
            file_bytes[:] = [int(match.group(1)), int(match.group(2))]
    indexes = INDEXES[engine]
    common = ["--disable-pip-version-check", "--no-input", "--require-hashes", "--only-binary", ":all:", "--no-deps",
              "--timeout", str(PIP_SOCKET_TIMEOUT_S), "--retries", "5"]
    fetch = [str(exe), "-I", "-s", "-m", "pip", "download", *common, "--dest", str(wheels), "--index-url", indexes[0]]
    for extra in indexes[1:]:
        fetch += ["--extra-index-url", extra]
    env = motion_engine.child_environment()
    env.update(PYTHONNOUSERSITE="1", PIP_NO_CACHE_DIR="1", PIP_CONFIG_FILE=os.devnull)
    _pip_cert(target, env)
    if _pip_version(exe, env, run) >= (24, 1):   # Raw byte progress: a 2.5 GB wheel doesn't look stalled.
        fetch += ["--progress-bar", "raw"]
    code, tail = run(fetch + ["-r", str(lock)], env, cancel,
                     (lambda: progress("packages", count(), total, *file_bytes)) if progress else None,
                     **({"on_line": heard} if run is run_cancellable else {}))
    if code != 0:
        raise RuntimeError_("packages_failed", " | ".join(tail[-3:])[:300])
    if progress:
        progress("unpacking", total, total)
    code, tail = run([str(exe), "-I", "-s", "-m", "pip", "install", *common, "--no-index", "--find-links",
                      str(wheels), "-r", str(lock)], env, cancel, None)
    if code != 0:
        raise RuntimeError_("packages_failed", " | ".join(tail[-3:])[:300])
    if SOURCES.get(engine):
        if progress:
            progress("kimodo")
        for source in SOURCES[engine]:
            _unpack_package(target, source, cancel, platform)
    if progress:
        progress("verifying")
    code, tail = run([str(exe), "-I", "-s", "-c", "import " + ", ".join(VERIFY[engine])], env, cancel, None)
    if code != 0:   # Installed means it imports: a half-written site-packages never reads as ready (break-it S5).
        raise RuntimeError_("verify_failed", " | ".join(tail[-3:])[:300])
    (target / "installed.txt").write_text(_lock_digest(engine), encoding="utf-8")
    archive.unlink(missing_ok=True)
    shutil.rmtree(wheels, ignore_errors=True)


def site_packages(target, platform=sys.platform):
    root = Path(target) / "python"
    return root / "Lib" / "site-packages" if platform == "win32" else root / "lib" / "python3.12" / "site-packages"


def _unpack_package(target, source, cancel, platform):
    """Unpack the package folder ``source[3]`` of a pinned source archive into the runtime's site-packages."""
    url, size, sha256, prefix = source
    archive = Path(target) / "package.tar.gz"
    update_download.fetch(update_download.Expected(url, sha256, size), archive, cancel=cancel)
    destination = site_packages(target, platform)
    strip = prefix.rsplit("/", 2)[0] + "/"   # Keep the package's own folder name.
    with tarfile.open(archive, "r:gz") as tar:
        members = []
        for member in tar.getmembers():
            if not member.name.startswith(prefix) or not (member.isfile() or member.isdir()):
                continue
            member.name = member.name[len(strip):]
            members.append(member)
        tar.extractall(owned_paths.require_writable(destination), members=members, filter="data")
    archive.unlink(missing_ok=True)


def environment(base, engine, encoder_on="cpu", gpu_index=-1, environ=None):
    """The worker's environment: the installed models as an offline Hugging Face cache (motion_engine adds the
    offline switches). Kimodo runs on the GPU the capability check chose (``gpu_index``, nvidia-smi's PCI bus order,
    so CUDA counts the same way), unless the person chose devices themselves (their ``CUDA_VISIBLE_DEVICES`` is kept)."""
    env = {"HF_HUB_CACHE": str(motion_install.models_dir(base)), "HF_HOME": str(Path(base) / "hf-home")}
    if engine == "kimodo":
        env.update(TEXT_ENCODER_MODE="local", TEXT_ENCODER_DEVICE="cuda" if encoder_on == "gpu" else "cpu")
        chosen = any(k.upper() == "CUDA_VISIBLE_DEVICES" for k in (os.environ if environ is None else environ))
        if gpu_index >= 0 and not chosen:
            env.update(CUDA_DEVICE_ORDER="PCI_BUS_ID", CUDA_VISIBLE_DEVICES=str(gpu_index))
    if engine == "kimodo_ggml":
        from . import motion_ggml
        src_env = os.environ if environ is None else environ
        raw_chunk = src_env.get("KIMODO_TEXT_LAYER_CHUNK", "")
        try:
            chunk = max(1, min(32, int(raw_chunk))) if str(raw_chunk).strip() else motion_ggml.GGML_DEFAULT_CHUNK
        except ValueError:
            chunk = motion_ggml.GGML_DEFAULT_CHUNK
        env.update(
            ANGELO_KIMODO_GGML_DIR=str(motion_ggml.ggml_root(base)),
            GGML_BACKEND=encoder_on if encoder_on in ("metal", "vulkan", "cpu") else "cpu",
            KIMODO_TEXT_LAYER_CHUNK=str(chunk),
        )
    if engine == "motionbricks":   # The pack's one graph, on the CPU (motion_capability).
        from . import motion_models
        graph = next(f for m, f in motion_models.pack_files(engine) if f.path.endswith(".onnx"))
        model = next(m for m, f in motion_models.pack_files(engine) if f is graph)
        env.update(ANGELO_MOTIONBRICKS_ONNX=str(motion_models.hf_cache_path(motion_install.models_dir(base), model,
                                                                           graph)),
                   ANGELO_MOTIONBRICKS_DEVICE="cpu")
    if engine == "video_capture":
        from . import motion_models
        mdir = motion_install.models_dir(base)
        for mod, mf in motion_models.pack_files("video_capture"):
            p = str(motion_models.hf_cache_path(mdir, mod, mf))
            sha = str(mf.sha256 or "")
            if mf.path.endswith("pose_landmarker_heavy.task"):
                env["ANGELO_VIDEO_POSE_MODEL"] = p
                env["ANGELO_VIDEO_POSE_SHA256"] = sha
            elif mf.path.endswith("hand_landmarker.task"):
                env["ANGELO_VIDEO_HAND_MODEL"] = p
                env["ANGELO_VIDEO_HAND_SHA256"] = sha
            elif mf.path.endswith("face_landmarker.task"):
                env["ANGELO_VIDEO_FACE_MODEL"] = p
                env["ANGELO_VIDEO_FACE_SHA256"] = sha
            elif mf.path.endswith("glr_head_small/model.tflite"):
                env["ANGELO_VIDEO_GLR_MODEL"] = p
                env["ANGELO_VIDEO_GLR_MODEL_SHA256"] = sha
            elif mf.path.endswith("glr_head_small/metadata.json"):
                env["ANGELO_VIDEO_GLR_META"] = p
                env["ANGELO_VIDEO_GLR_META_SHA256"] = sha
            elif mf.path.endswith("gnm_openxr_head.npz"):
                env["ANGELO_VIDEO_GNM_HEAD"] = p
                env["ANGELO_VIDEO_GNM_HEAD_SHA256"] = sha
        env["ANGELO_ADDONS_ROOT"] = str(Path(__file__).resolve().parent.parent)
    return env


def engine(base, engine_name, encoder_on="cpu", gpu_index=-1):
    """The process-wide worker for ``engine_name`` (started on its first request)."""
    key = (str(base), engine_name, encoder_on, gpu_index)
    found = _engines.get(key)
    if found is None:
        if engine_name == "kimodo_ggml":
            from . import motion_ggml
            if not sys.executable or not Path(sys.executable).is_file():
                raise RuntimeError_("not_runnable", "Python interpreter is unavailable for GGML worker")
            bundle = motion_ggml.inspect_ggml_bundle(motion_ggml.ggml_root(base), verify_hashes=False)
            if not bundle.ok or not bundle.binary or not owned_paths.vouch_program(Path(bundle.binary)):
                raise RuntimeError_("not_runnable", "the GGML motion engine binary is missing or not runnable")
            exe = Path(sys.executable)
        else:
            exe = python(base, engine_name)
            if not owned_paths.vouch_program(exe):
                raise RuntimeError_("not_runnable", "the runtime's Python can't be started")
        found = _engines[key] = motion_engine.Engine(engine_name, exe, environment(base, engine_name, encoder_on,
                                                                                         gpu_index))
    return found


def stop_all():
    """End every worker (quit, models removed)."""
    for found in list(_engines.values()):
        found.stop()
    _engines.clear()
