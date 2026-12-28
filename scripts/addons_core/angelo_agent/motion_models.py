# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The motion models Angelo can download, pinned file by file (doc/angelo/ai_motion.rst, "Models and licences").

Nothing here ships a weight: every file is fetched on the person's request from Angelo's mirror (``MIRROR``, the
``angelo-downloads`` bucket's ``models/`` prefix: exact copies of the upstream files at the revision named) after they
accept each licence on the card. Every file's size and SHA-256 are pinned here, in the app, so neither the mirror nor
the network can swap one; a file without a pinned digest makes its model not installable (``installable``), which is
how a model that hasn't been mirrored yet stays off the card.

Installed files are laid out as a Hugging Face cache (``hf_cache_path``) so the motion worker loads them with the
upstream code unchanged and offline (``HF_HUB_OFFLINE=1``): the worker never reaches the network.

Never offered: Kimodo-SMPLX-RP (NVIDIA's internal research licence forbids production use and distribution), the
SEED and G1 checkpoints (not needed for humanoid characters), and MotionBricks' sample clips (evaluation-only licence).

Pure data and functions; no Blender.
"""

from dataclasses import dataclass, field
from pathlib import PurePosixPath

try:
    from .ui_text import n_
except ImportError:   # Loaded on its own by scripts/angelo/publish_models.py (no add-on package): marks only.
    def n_(text):
        return text

MIRROR = "https://downloads.angelo.studio/models"


@dataclass(frozen=True)
class Licence:
    id: str
    title: str
    url: str
    notice: str = ""         # Text that must travel with the files (the "Notice" file).
    attribution: str = ""    # Text that must be shown where the person sees the feature.
    summary: str = ""        # One plain sentence for the card (translated at display time).


LICENCES = {
    "nvidia-open-model-license": Licence(
        "nvidia-open-model-license", "NVIDIA Open Model License",
        "https://www.nvidia.com/en-us/agreements/enterprise-software/nvidia-open-model-license/",
        notice="Licensed by NVIDIA Corporation under the NVIDIA Open Model License",
        summary=n_("Commercial use allowed; NVIDIA claims no ownership of what you make with it. Use must follow "
                   "NVIDIA's Trustworthy AI terms.")),
    "nvidia-open-model-agreement": Licence(
        "nvidia-open-model-agreement", "NVIDIA Open Model Agreement",
        "https://www.nvidia.com/en-us/agreements/enterprise-software/nvidia-open-model-agreement/",
        notice="Licensed by NVIDIA Corporation under the NVIDIA Open Model Agreement.",
        summary=n_("Commercial use allowed; NVIDIA claims no ownership of what you make with it.")),
    "llama3": Licence(
        "llama3", "Meta Llama 3 Community License",
        "https://www.llama.com/llama3/license/",
        notice="Meta Llama 3 is licensed under the Meta Llama 3 Community License, Copyright © Meta Platforms, "
               "Inc. All Rights Reserved.",
        attribution="Built with Meta Llama 3",
        summary=n_("Commercial use allowed under Meta's Acceptable Use Policy (services with more than 700 million "
                   "monthly users need Meta's own licence).")),
    "mit": Licence("mit", "MIT License", "https://opensource.org/license/mit",
                   summary=n_("Free to use, including commercially.")),
    "apache-2.0": Licence(
        "apache-2.0", "Apache License 2.0", "https://www.apache.org/licenses/LICENSE-2.0",
        notice="Licensed under the Apache License, Version 2.0.",
        summary=n_("Free to use, including commercially, with attribution.")),
}


@dataclass(frozen=True)
class File:
    path: str                 # Upstream path inside the repository, POSIX.
    size: int | None
    sha256: str | None


@dataclass(frozen=True)
class Model:
    id: str                   # Also the mirror folder: MIRROR/<id>/<revision[:12]>/<path>.
    title: str
    repo: str                 # Upstream repository (Hugging Face id, or GitHub owner/name for kind "github").
    revision: str             # Full upstream commit.
    licence: str
    files: tuple
    kind: str = "huggingface"
    purpose: str = ""
    root: str = ""            # The files' folder inside a GitHub repository (kind "github").

    @property
    def size(self):
        return sum(f.size or 0 for f in self.files)

    def url(self, file):
        return "%s/%s/%s/%s" % (MIRROR, self.id, self.revision[:12], file.path)


def _f(path, size, sha256):
    return File(path, size, sha256)


_KIMODO_STATS = [("stats/motion/%s/%s.npy" % (part, stat), size, digest) for part, stat, size, digest in (
    ("body", "mean", 3040, "d42f35f8bb7ef52fdec66ae29c5cf590bd038f4f1aabd2d560d1d0f78663ed6f"),
    ("body", "std", 3040, "965bbad497726ef4e6c46b519827e2cbcb29f974214b25718d20a725b82279ed"),
    ("global_root", "mean", 168, "6c110980f9a0386e57a8c186f8eac7f55dc05bade92f44c4b391450ada598da1"),
    ("global_root", "std", 168, "fb15aeed7143f5f0754611f0acf5fa5f55d1f6492a49c23e490fc62f7bf11fb0"),
    ("local_root", "mean", 160, "4c36e8e33d6d51e6c8206ac796a52b7b3a4da7f0dc49ebdbb4f130178e3e9d31"),
    ("local_root", "std", 160, "5f57b41f51ced7832cffa81702f6e04d8694e16475c184baec6c8be0e98c8dba"))]

MODELS = {m.id: m for m in (
    Model("kimodo-soma-rp-v1.2", "Kimodo (SOMA, Rigplay) v1.2", "nvidia/Kimodo-SOMA-RP-v1.2",
          "0e3c89024d896064b6851201373f7834784a386b", "nvidia-open-model-license", tuple([
              _f("config.yaml", 675, "82f1e9f44d0df517d8ebde03d2e9396fd0bf372360714757901c1d97a2626599"),
              _f("model.safetensors", 1133177724, "fdcef624140a12c0a4840192ce0b75cafb4e73228a893da3864b4a990d3e919e"),
              _f("LICENSE", 10229, "11ccdcb47db87ac30b63765b5e5154403026c4fbb52c19919d99d912ec454e19"),
              _f("NOTICE", 288, "17845536936b49395b3a493339eec99d4154faa716f3f68ee2c2c761280756e8"),
          ] + [_f(*s) for s in _KIMODO_STATS]), purpose="motion"),
    Model("meta-llama-3-8b-instruct", "Meta Llama 3 8B Instruct", "meta-llama/Meta-Llama-3-8B-Instruct",
          "8afb486c1db24fe5011ec46dfbe5b5dccdb575c2", "llama3", (
              # Gated upstream: pinned from the approved account's download that made the mirror copy (2026-11-27).
              _f("config.json", 654, "61f3de03a16ca8046b05dc777bce72717022bc8522152eee61a69072272ef54b"),
              _f("generation_config.json", 187, "d1af74d8ba49428ab2faa65f7948165cc6bf52b740e57e840f8af772587c894c"),
              _f("model.safetensors.index.json", 23950,
                 "146776fce3f6db1103aa6f249e65ee5544c5923ce6f971b092eee79aa6e5d37b"),
              _f("model-00001-of-00004.safetensors", 4976698672,
                 "d8cf9c4d0dd972e1a2131bfe656235ee98221679711a3beef6d46dadf0f20b5c"),
              _f("model-00002-of-00004.safetensors", 4999802720,
                 "8d4782b4a69ef03845159ce1a15e272aadaaf134dc138d68f616098e8531729c"),
              _f("model-00003-of-00004.safetensors", 4915916176,
                 "3acdd690e65c24f42a24581b8467af98bd3ca357444580f8012aacd2bd607921"),
              _f("model-00004-of-00004.safetensors", 1168138808,
                 "67e9ad31c8c32abf3a55ee7fc7217b3ecb35fd3c74d98a5bd233e0e4d6964f46"),
              _f("special_tokens_map.json", 73, "462d91939dbc37178aa5a3eae7068d1990ccc92e09f288cc71f42cdf139d69cc"),
              _f("tokenizer.json", 9085698, "e134af98b985517b4f068e3755ae90d4e9cd2d45d328325dc503f1c6b2d06cc7"),
              _f("tokenizer_config.json", 50977, "da0e3a7cce6e4d787e85eb1c24d548420e0d7fe2c7a214e192795c46e40d75bb"),
              _f("LICENSE", 7801, "475211637354ce4c14b9c3dacccbefbaba735fe1b0db97d6c4fd11cd1356819f"),
              _f("USE_POLICY.md", 4696, "003513f595a20b7d63c609dfe80879531acb9caef6376fcc109bf0827471f3d1"),
              _f("NOTICE", 332, "395df259cd9e455c887cd45e46879c30313721e642714156e802a725a3ec9037"),
          ), purpose="text"),
    Model("llm2vec-llama-3-8b-instruct-mntp", "LLM2Vec adapter (bidirectional)",
          "McGill-NLP/LLM2Vec-Meta-Llama-3-8B-Instruct-mntp", "31474e395ada192e8ed1586db6be79fb3b70c9c0", "mit", (
              _f("adapter_config.json", 794, "1d3bbf14142865885ea8d0dbc1fb261adf4f5d14ddbdc939efb47c4913037813"),
              _f("adapter_model.safetensors", 167829552,
                 "de9c8736618a13173c6a1623cdef1b75e86c69317f1073ae82cd516ac36a632d"),
              _f("config.json", 781, "416c570276487324e49dca7c3d79e212b948d9cb2282fa734b1fa8014de041d1"),
              _f("special_tokens_map.json", 335, "849070cae53bd45439e64ce5b1ddd650a66081b1bd47895c5a58939a05055579"),
              _f("tokenizer.json", 9085671, "52b583ee1699c6ca4468f70885bd5f96dd1f7517292362a67581038afc04f4d8"),
              _f("tokenizer_config.json", 51042, "0655c52e874137e4a455228155d982c4ea18419f461a10ceb57054995fec4223"),
              _f("LICENSE", 1067, "e69268828e67ffd1d3393a2d3530f97df6deaa0b961039fc971abea28cec8715"),   # MIT, with
          ), purpose="text"),                                                                      # its notice.
    Model("llm2vec-llama-3-8b-instruct-mntp-supervised", "LLM2Vec adapter (sentence embeddings)",
          "McGill-NLP/LLM2Vec-Meta-Llama-3-8B-Instruct-mntp-supervised", "baa8ebf04a1c2500e61288e7dad65e8ae42601a7",
          "mit", (
              _f("adapter_config.json", 794, "2a1265e4a7829c16dad38a5175ec8ac41ea1e851654da5044ace2437615a58ba"),
              _f("adapter_model.safetensors", 167829552,
                 "53f8f94ebdf396667ba99dd96e78203edae27bbcdbd1cf5f12b611e1d916b225"),
              _f("LICENSE", 1067, "e69268828e67ffd1d3393a2d3530f97df6deaa0b961039fc971abea28cec8715"),
          ), purpose="text"),
    Model("motionbricks-soma-rp-v1", "MotionBricks (SOMA, Rigplay) v1", "NVlabs/motionbricks",
          "54fc563aeaaf819a753d72cc9fdc6713989cdd43", "nvidia-open-model-agreement", (
              _f("soma/mmm_v6_soma_fp32.onnx", 757864273,
                 "856419dc72aeb14e591eebf4dd0ea05734a2506ddb00bcd39dd6dac2ad60f4fb"),
              _f("soma/soma_n1.json", 2061, "ed41ab5bf481383fa46bdf0322b0c1b96426973e5038b731bc31276121051aaa"),
              _f("LICENSE.md", 547, "76c05aa5f17327631284b865bf71d4b61d8aadd6737b6cc24c33752641f2ee71"),
              # The NVIDIA Open Model Agreement in full (section 3(a): recipients get a copy) and its notice, from
              # the mirror folder (publish_models.py); upstream's LICENSE.md only points to it.
              _f("LICENSE", 7907, "ee448d1b437b5e6c25bdc57cb7772a35c512903ee72b670813ff136408be4b1d"),
              _f("NOTICE", 288, "77681bb50a736f59bb000456362512a5ca329c374d367e29291a217b264230f2"),
          ), kind="github", purpose="inbetween", root="motionbricks/assets/onnx"),
    Model("gnm-v4-openxr-head", "Google GNM v4.0 OpenXR Head", "google/gnm-v4",
          "8d61589a34a9d2edbaf29a36bf280421f3aab632", "apache-2.0", (
              _f("v4_0/gnm_openxr_head.npz", 33613623,
                 "92b12b276fa9612c529ff58ff68847691ba31ec3551f498f8f7e32a5dc544229"),
              # Full Apache-2.0 text from mirror folder (Apache-2.0 section 4(a): recipients get a copy).
              _f("LICENSE", 11357, "c71d239df91726fc519c6eb72d318ec65820627232b2f796219e87dcf35d0ab4"),
          ), purpose="head"),
    Model("gnm-v4-body", "Google GNM v4.0 Full Body", "google/gnm-v4",
          "8d61589a34a9d2edbaf29a36bf280421f3aab632", "apache-2.0", (
              _f("v4_0/gnm_body.npz", 78725750,
                 "262c7a3ff1a3b28926b3b251324a58c465eace7a8d1950c9da28f41db3556353"),
              _f("LICENSE", 11357, "c71d239df91726fc519c6eb72d318ec65820627232b2f796219e87dcf35d0ab4"),
          ), purpose="body"),
    Model("glr-v4-small", "Google GLR v4.0 Head Small (729-pt Face + Tongue)", "google/glr-v4",
          "e7139c988ea7c1c6f0fc481fc0a5d7198f0f217a", "apache-2.0", (
              _f("v4_0/tflite/glr_head_small/model.tflite", 33359088,
                 "3bc19356b095dd4973e9781c771eb0838787f7dc5c3e1544b56c7670d01cb174"),
              _f("v4_0/tflite/glr_head_small/metadata.json", 74506,
                 "6e3426d4e9d84eeef0fc6fd29b00ed01ce7ea57d7da85e729a00c16bf41102b2"),
              _f("LICENSE", 11357, "c71d239df91726fc519c6eb72d318ec65820627232b2f796219e87dcf35d0ab4"),
          ), purpose="face_capture"),
    Model("mediapipe-tasks-vision", "Google MediaPipe Tasks Vision (Pose, Hand, Face)", "mediapipe-models",
          "4b8f19c4d2e8a7f0139b56c2e4d8a10f9c73e2b1", "apache-2.0", (
              _f("pose_landmarker/pose_landmarker_heavy/float16/latest/pose_landmarker_heavy.task", 30664242,
                 "64437af838a65d18e5ba7a0d39b465540069bc8aae8308de3e318aad31fcbc7b"),
              _f("hand_landmarker/hand_landmarker/float16/latest/hand_landmarker.task", 7819105,
                 "fbc2a30080c3c557093b5ddfc334698132eb341044ccee322ccf8bcf3607cde1"),
              _f("face_landmarker/face_landmarker/float16/latest/face_landmarker.task", 3758596,
                 "64184e229b263107bc2b804c6625db1341ff2bb731874b0bcc2fe6544e0bc9ff"),
              _f("LICENSE", 11357, "c71d239df91726fc519c6eb72d318ec65820627232b2f796219e87dcf35d0ab4"),
          ), kind="gcs", purpose="video_capture"),
)}


@dataclass(frozen=True)
class Pack:
    """What one feature needs, downloaded together."""
    id: str
    models: tuple
    files_for: dict = field(default_factory=dict)   # model id -> paths to fetch when not every file is needed.


PACKS = {
    "kimodo": Pack("kimodo", ("kimodo-soma-rp-v1.2", "meta-llama-3-8b-instruct", "llm2vec-llama-3-8b-instruct-mntp",
                              "llm2vec-llama-3-8b-instruct-mntp-supervised")),
    # ONNX Runtime on the CPU, every platform: the FP32 graph (40-55 ms per in-between on a cloud vCPU, measured
    # 2026-11-27; NVIDIA's mixed FP16 graph is for TensorRT and isn't downloaded).
    "motionbricks": Pack("motionbricks", ("motionbricks-soma-rp-v1",),
                         {"motionbricks-soma-rp-v1": ("soma/mmm_v6_soma_fp32.onnx", "soma/soma_n1.json",
                                                      "LICENSE.md", "LICENSE", "NOTICE")}),
    "gnm_head": Pack("gnm_head", ("gnm-v4-openxr-head",)),
    "gnm_body": Pack("gnm_body", ("gnm-v4-body", "gnm-v4-openxr-head")),
    "video_capture": Pack("video_capture", ("mediapipe-tasks-vision", "glr-v4-small", "gnm-v4-openxr-head")),
}


def pack_files(pack_id):
    """[(model, file)] the pack downloads, in order."""
    pack = PACKS[pack_id]
    out = []
    for model_id in pack.models:
        model = MODELS[model_id]
        wanted = pack.files_for.get(model_id)
        out += [(model, f) for f in model.files if wanted is None or f.path in wanted]
    return out


def pack_size(pack_id):
    return sum(f.size or 0 for _, f in pack_files(pack_id))


def pack_licences(pack_id):
    """The licences a person accepts before the pack downloads, in first-use order, each once."""
    seen = []
    for model_id in PACKS[pack_id].models:
        licence = MODELS[model_id].licence
        if licence not in seen:
            seen.append(licence)
    return [LICENCES[i] for i in seen]


def installable(pack_id):
    """True when every file of the pack has a pinned size and digest (a model not mirrored yet is not offered)."""
    return all(f.size is not None and f.sha256 and len(f.sha256) == 64 for _, f in pack_files(pack_id))


def hf_cache_path(root, model, file):
    """Where ``file`` goes under the cache root ``root`` (a pathlib.Path): Hugging Face's own layout, so upstream
    loaders find it offline. GitHub models go under ``github/<owner>/<name>/<revision>``."""
    rel = PurePosixPath(file.path)
    if rel.is_absolute() or ".." in rel.parts or not rel.parts:
        raise ValueError("bad path in the catalogue: %r" % file.path)
    if model.kind == "github":
        return root.joinpath("github", *model.repo.split("/"), model.revision, *rel.parts)
    if model.kind == "gcs":
        return root.joinpath("gcs", *model.repo.split("/"), model.revision, *rel.parts)
    folder = "models--" + model.repo.replace("/", "--")
    return root.joinpath(folder, "snapshots", model.revision, *rel.parts)


def hf_ref_path(root, model):
    """``refs/main`` of a cached Hugging Face model: holds the revision, so ``snapshot_download`` resolves offline."""
    return root.joinpath("models--" + model.repo.replace("/", "--"), "refs", "main")
