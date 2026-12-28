# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Personal AI connection specs (coding agents and media generation).

Split from ``provider_registry`` (500-line module cap), which builds ``SPECS``
from ``BASE_SPECS`` plus the derived team routes. Metadata checked against
primary documentation on 2026-10-06 and updated per model/plan citation below.
"""

from . import (alibaba_models, byteplus_models, fal_3d, fal_image, fal_models, gemini_subscription,
               higgsfield_models, kling_models, magnific_models, scenario_models)
from .ui_text import n_

CODING = "CODING"
GENAI = "GENAI"
# Kimi Code membership context limits (kimi.com/code/docs/en/kimi-code/models.html, /membership.html, checked
# 2026-12-04): Plus and Moderato are capped at 262,144 tokens; Pro / Max / Ultra / Allegretto / Allegro / Vivace
# unlock 1,048,576 tokens. Unknown tiers default to 262,144 so Plus/Moderato sessions never overshoot their limit.
KIMI_CODE_DEFAULT_WINDOW = 262144
KIMI_CODE_PRO_WINDOW = 1048576


def _model(identity, name, *, efforts=(), images=False, fast=None, context=0, default=False, kind=None):
    # No default effort here: ``chat_settings.default_effort`` decides it for every model, from ``efforts``.
    model = {"id": identity, "name": name, "description": "", "efforts": list(efforts),
             "images": images, "fast_tier": fast,
             "context_window": context, "default": default, "runtime_default_alias": False}
    if kind:   # A model of another kind than its connection's (fal: video, and TRELLIS 3D).
        model["kind"] = kind
    return model


BASE_SPECS = {
    "opencode": {"group": CODING, "provider": "OPENCODE", "method": "LOCAL", "runtime": "opencode",
                 "name": "OpenCode", "connect_only": True, "person_turns_only": True,
                 "docs": "https://opencode.ai/docs/cli/acp/"},
    "deepseek_harness": {"group": CODING, "provider": "DEEPSEEK", "method": "LOCAL", "runtime": "deepseek_harness",
                         "name": "DeepSeek Harness", "connect_only": True, "person_turns_only": True,
                         "docs": "https://github.com/deepseek-ai/deepseek-harness"},
    "qwen_code": {"group": CODING, "provider": "QWEN", "method": "LOCAL", "runtime": "qwen_code",
                  "name": "Qwen Code", "connect_only": True, "person_turns_only": True,
                  "docs": "https://github.com/QwenLM/qwen-code"},
    "minimax_code": {"group": CODING, "provider": "MINIMAX", "method": "LOCAL", "runtime": "minimax_code",
                     "name": "MiniMax Code", "connect_only": True, "person_turns_only": True,
                     "docs": "https://github.com/MiniMax-AI/minimax-code"},
    "kimi_code": {"group": CODING, "provider": "KIMI", "method": "LOCAL", "runtime": "kimi_code",
                  "name": "Kimi Code", "connect_only": True, "person_turns_only": True,
                  "docs": "https://github.com/MoonshotAI/kimi-code"},
    "codex_subscription": {"group": CODING, "provider": "OPENAI", "method": "SUBSCRIPTION", "runtime": "codex", "name": "ChatGPT"},
    "codex_api": {"group": CODING, "provider": "OPENAI", "method": "API_KEY", "runtime": "codex", "name": "OpenAI API"},
    "claude_subscription": {"group": CODING, "provider": "ANTHROPIC", "method": "SUBSCRIPTION", "runtime": "claude", "name": "Claude"},
    "claude_api": {"group": CODING, "provider": "ANTHROPIC", "method": "API_KEY", "runtime": "claude", "name": "Anthropic API"},
    # Grok 4.7 and 4.6 (docs.grok.com/developers/grok-4-7, docs.grok.com/developers/pricing,
    # docs.grok.com/developers/model-capabilities/text/reasoning, checked 2026-12-04): 500K context, text + image,
    # reasoning low/medium/high/xhigh (none -> HTTP 400). Grok 4.7 is default; 4.6 remains selectable.
    "grok_api": {"group": CODING, "provider": "XAI", "method": "API_KEY", "runtime": "codex", "name": "Grok API",
                 "base_url": "https://api.x.ai/v1", "probe": "/models", "env_key": "ANGELO_XAI_API_KEY",
                 "docs": "https://docs.grok.com/developers/grok-4-7", "web_search": True,
                 "models": [_model("grok-4.7", "Grok 4.7", efforts=("low", "medium", "high", "xhigh"),
                                   images=True, context=500000, default=True),
                            _model("grok-4.6", "Grok 4.6", efforts=("low", "medium", "high", "xhigh"),
                                   images=True, context=500000)]},
    "minimax_api": {"group": CODING, "provider": "MINIMAX", "method": "API_KEY", "runtime": "codex", "name": "MiniMax API",
                    "base_url": "https://api.minimax.io/v1", "probe": "/models", "env_key": "ANGELO_MINIMAX_API_KEY",
                    "forbidden_key_prefixes": ("sk-cp-",),
                    "docs": "https://platform.minimax.io/docs/api-reference/responses-create",
                    # M4 (2026-12-03): always-on adaptive thinking (none -> HTTP 400); sole selectable MiniMax model
                    # (saved MiniMax-M3 choices migrate transparently to MiniMax-M4).
                    # Do not advertise Fast until Codex's tier mapping is verified.
                    "models": [_model("MiniMax-M4", "MiniMax M4", efforts=("low", "medium", "high", "xhigh", "max"),
                                      images=True, context=1000000, default=True)]},
    # MiniMax M Plan flat-rate subscription (platform.minimax.io/docs/m-plan/codex, /intro, /faq, /usage-rules,
    # terms: platform.minimax.io/protocol/terms-of-service, checked 2026-12-04): same Responses endpoint
    # https://api.minimax.io/v1, MiniMax-M4 only, separate subscription key (sk-cp-… from Plan Details, distinct from
    # pay-as-you-go sk-api-… keys). Plan entitlement is verified via key prefix (sk-cp-) and non-billable GET
    # /v1/token_plan/remains before marking the connection ready or labelling usage as included.
    # Listed after minimax_api so minimax_api stays first for registry_model("MiniMax-M4").
    "minimax_plan": {"group": CODING, "provider": "MINIMAX", "method": "SUBSCRIPTION", "key_auth": True,
                     "runtime": "codex", "name": "MiniMax M Plan",
                     "base_url": "https://api.minimax.io/v1", "probe": "/models",
                     "plan_probe": "/token_plan/remains", "key_prefix": "sk-cp-",
                     "env_key": "ANGELO_MINIMAX_PLAN_KEY",
                     "key_url": "https://platform.minimax.io/console/plan",
                     "docs": "https://platform.minimax.io/docs/m-plan/codex",
                     "plan_terms": {"note": n_("Uses your M Plan subscription quota; for personal interactive use"),
                                    "url": "https://platform.minimax.io/protocol/terms-of-service"},
                     "models": [_model("MiniMax-M4", "MiniMax M4", efforts=("low", "medium", "high", "xhigh", "max"),
                                       images=True, context=1000000, default=True)]},
    # Kimi K3.1 Pro and K3 (platform.kimi.ai/docs/guide/kimi-k3-1-pro-quickstart, platform.kimi.ai/docs/pricing/chat,
    # checked 2026-12-04): 1,048,576 context, text + image, reasoning low/high/max (always-on; thinking cannot be
    # disabled). Kimi K3.1 (kimi-k3.1-pro) is default; Kimi K3 remains selectable (-highspeed is intentionally omitted).
    "kimi_api": {"group": CODING, "provider": "KIMI", "method": "API_KEY", "runtime": "codex", "name": "Kimi API",
                 "base_url": "https://api.moonshot.ai/v1", "probe": "/models", "env_key": "ANGELO_KIMI_API_KEY",
                 "docs": "https://platform.kimi.ai/docs/guide/kimi-k3-1-pro-quickstart", "web_search": True,
                 "models": [_model("kimi-k3.1-pro", "Kimi K3.1", efforts=("low", "high", "max"),
                                   images=True, context=1048576, default=True),
                            _model("kimi-k3", "Kimi K3", efforts=("low", "high", "max"),
                                   images=True, context=1048576)]},
    # Kimi Code flat-rate subscription (kimi.com/code/docs/en/third-party-tools/codex, /kimi-code/models.html,
    # /kimi-code/membership.html, checked 2026-12-04): natively serves OpenAI Responses API at
    # https://api.kimi.ai/coding/v1 (overseas; mainland China uses api.kimi.com/coding/v1) with web_search="live",
    # Bearer env_key auth, and model IDs k3.1-pro (default) and k3 (-highspeed omitted). Base context defaults to
    # 262,144 (Plus / Moderato / unknown tier); verified Pro / Allegretto+ tiers widen to 1,048,576 via /usages.
    "kimi_code_plan": {"group": CODING, "provider": "KIMI", "method": "SUBSCRIPTION", "key_auth": True,
                       "runtime": "codex", "name": "Kimi Code",
                       "base_url": "https://api.kimi.ai/coding/v1", "probe": "/models", "usage_probe": "/usages",
                       "env_key": "ANGELO_KIMI_CODE_KEY",
                       "key_url": "https://www.kimi.ai/code/console",
                       "docs": "https://www.kimi.com/code/docs/en/third-party-tools/codex", "web_search": True,
                       "plan_terms": {"note": n_("Uses your Kimi Code subscription quota (overseas api.kimi.ai accounts only); for personal interactive use"),
                                      "url": "https://www.kimi.com/code/docs/en/kimi-code/membership.html"},
                       "models": [_model("k3.1-pro", "Kimi K3.1", efforts=("low", "high", "max"),
                                         images=True, context=KIMI_CODE_DEFAULT_WINDOW, default=True),
                                  _model("k3", "Kimi K3", efforts=("low", "high", "max"),
                                         images=True, context=KIMI_CODE_DEFAULT_WINDOW)]},
    # DeepSeek API (api-docs.deepseek.com/api/create-response and /quick_start/pricing, checked 2026-12-10):
    # OpenAI Responses API at https://api.deepseek.com/v1, 1,048,576 context, reasoning none/low/high/max (default
    # high). DeepSeek Flash (DeepSeek-V4.1-Flash-1017) supports native image inputs and is the connection default so
    # viewport renders work out of the box; DeepSeek V4 Pro (DeepSeek-V4-Pro-0813) is text-only (images=False).
    # Legacy aliases deepseek-chat and deepseek-reasoner were retired 2026-07-24 and are not admitted.
    "deepseek_api": {"group": CODING, "provider": "DEEPSEEK", "method": "API_KEY", "runtime": "codex",
                     "name": "DeepSeek API", "base_url": "https://api.deepseek.com/v1", "probe": "/models",
                     "env_key": "ANGELO_DEEPSEEK_API_KEY",
                     "key_url": "https://platform.deepseek.com/api_keys",
                     "docs": "https://api-docs.deepseek.com/api/create-response",
                     "models": [_model("deepseek-flash", "DeepSeek Flash", efforts=("none", "low", "high", "max"),
                                       images=True, context=1048576, default=True),
                                _model("deepseek-v4-pro", "DeepSeek V4 Pro", efforts=("none", "low", "high", "max"),
                                       images=False, context=1048576)]},
    # Qwen API / Alibaba Cloud Model Studio international (Singapore) endpoint
    # (alibabacloud.com/help/en/model-studio/models, checked 2026-12-10): OpenAI Responses API at
    # https://dashscope-intl.aliyuncs.com/compatible-mode/v1, 1,000,000 context, native text + image inputs,
    # reasoning low/high/xhigh (default high; "none" is omitted because Qwen4 disables thinking via "off" /
    # enable_thinking=false rather than OpenAI's "none"). Qwen4 Max is default; Apache-2.0 Qwen4 35B A3B is selectable.
    "qwen_api": {"group": CODING, "provider": "QWEN", "method": "API_KEY", "runtime": "codex",
                 "name": "Qwen API", "base_url": "https://dashscope-intl.aliyuncs.com/compatible-mode/v1",
                 "probe": "/models", "env_key": "ANGELO_QWEN_API_KEY",
                 "key_url": "https://modelstudio.console.alibabacloud.com/?tab=api-keys",
                 "docs": "https://www.alibabacloud.com/help/en/model-studio/models",
                 "endpoint_note": n_("Uses the Alibaba Cloud Model Studio international (Singapore) endpoint "
                                     "(dashscope-intl.aliyuncs.com); mainland China (aliyun.com) keys won't work here."),
                 "models": [_model("qwen4-max", "Qwen4 Max", efforts=("low", "high", "xhigh"),
                                   images=True, context=1000000, default=True),
                            _model("qwen4-35b-a3b", "Qwen4 35B A3B", efforts=("low", "high", "xhigh"),
                                   images=True, context=1000000)]},
    # Gemini 4 Carbon and Gemini 4 Neon through the agent runtime's native Gemini wire (doc/angelo/ai_providers.rst,
    # "Gemini 4 Carbon", "Gemini 4 Neon"): they are the Gemini coding models Angelo offers (maintainer 2026-11-23; Argon stays
    # out). Carbon stays the connection's default, at medium (chat_settings.DEFAULT_EFFORT_EXCEPTIONS); Neon runs at
    # the common default, high. Listed only when the pinned runtime declares the wire (``runtime_wire``,
    # ``available``) and run only by that runtime, never the person's own Codex (``runtime_launch.codex_command``).
    # Facts read 2026-11-12: aistudio.google.com/docs/whats-new-gemini-4-carbon (1,048,576-token window shared by
    # input, thinking and output; thinking low, medium or high, not off; images in). Read 2026-11-23:
    # aistudio.google.com/docs/whats-new-gemini-4-neon (the same Gemini 4 API, no request schema changes; the same
    # shared 1,048,576-token window; thinking low, medium, high (its default) or xhigh, not minimal; images in) and
    # aistudio.google.com/docs/models. Neon's xhigh is wired in the bundled Codex 0.180.0 runtime's Gemini wire
    # (codex-api gemini/request.rs thinking_level maps XHigh+ to "xhigh" for gemini-4-neon / gemini-4-hydrogen
    # and clamps to "high" on gemini-4-carbon).
    "gemini_api": {"group": CODING, "provider": "GOOGLE", "method": "API_KEY", "runtime": "codex", "name": "Gemini API",
                   "base_url": "https://generativelanguage.googleapis.com/v1beta", "probe": "/models?pageSize=1000",
                   "auth_header": "x-goog-api-key", "env_key": "ANGELO_GEMINI_API_KEY", "wire_api": "gemini",
                   "key_family": "google_ai_studio",
                   # The wire's stream rules (a silent stream's limit and re-send) are STREAM_SETTINGS["gemini"].
                   "key_url": "https://aistudio.google.com/app/api-keys",
                   "docs": "https://aistudio.google.com/docs/whats-new-gemini-4-carbon",
                   "models": [_model("gemini-4-carbon", "Gemini 4 Carbon", efforts=("low", "medium", "high"),
                                     images=True, context=1048576, default=True),
                              _model("gemini-4-neon", "Gemini 4 Neon", efforts=("low", "medium", "high", "xhigh"),
                                     images=True, context=1048576)]},
    # Gemini through the person's own Google plan, run by Google's official Antigravity CLI over ACP
    # (doc/angelo/ai_providers.rst, "Gemini subscription"): individuals only (gemini_subscription.eligibility), the
    # feed's switch can turn it off without a release, Carbon and Neon are offered (Neon unlocks xhigh directly over
    # ACP without Codex's Gemini wire), and it is connected only from its own Connect Gemini row ("connect_only": never
    # the New connection form's generic subscription path). Listed after gemini_api, whose entry stays the first for
    # Carbon's registry lookups (registry_model, registry_wire).
    "gemini_subscription": {"group": CODING, "provider": "GOOGLE", "method": "SUBSCRIPTION", "runtime": "antigravity",
                            "name": gemini_subscription.NAME, "remote_switch": gemini_subscription.MODE,
                            "connect_only": True, "person_turns_only": True,
                            "docs": "https://antigravity.google/docs/ide/extensions/acp",
                            "plan_terms": {"note": gemini_subscription.INDIVIDUAL_ONLY, "url": gemini_subscription.TERMS},
                            "models": [_model("gemini-4-carbon", "Gemini 4 Carbon", efforts=("low", "medium", "high"),
                                              images=True, context=1048576, default=True),
                                       _model("gemini-4-neon", "Gemini 4 Neon", efforts=("low", "medium", "high", "xhigh"),
                                              images=True, context=1048576)]},
    "openai_images_api": {"group": GENAI, "provider": "OPENAI", "method": "API_KEY", "runtime": None, "name": "OpenAI Images",
                          "base_url": "https://api.openai.com/v1", "probe": "/models", "kind": "IMAGE",
                          "docs": "https://developers.openai.com/api/docs/guides/image-generation",
                          "models": [_model("gpt-image-2.5-flare", "GPT Image 2.5 Flare", default=True),
                                     _model("gpt-image-2.5-sunburst", "GPT Image 2.5 Sunburst")]},
    "gemini_images_api": {"group": GENAI, "provider": "GOOGLE", "method": "API_KEY", "runtime": None, "name": "Gemini Images",
                          "base_url": "https://generativelanguage.googleapis.com/v1beta", "probe": "/models?pageSize=1000",
                          "auth_header": "x-goog-api-key", "kind": "IMAGE", "key_family": "google_ai_studio",
                          "docs": "https://ai.google.dev/gemini-api/docs/image-generation",
                          # Google recommends 2.1 for new projects. A key whose
                          # catalog doesn't list it keeps 2 as its default.
                          "models": [_model("gemini-nano-banana-2.1", "Nano Banana 2.1", default=True),
                                     _model("gemini-3.1-flash-image", "Nano Banana 2"),
                                     _model("gemini-3-pro-image", "Nano Banana Pro")]},
    "seedream_api": {"group": GENAI, "provider": "BYTEPLUS", "method": "API_KEY", "runtime": None, "name": "BytePlus ModelArk",
                     "base_url": "https://ark.ap-southeast.bytepluses.com/api/v3", "probe": None, "kind": "IMAGE",
                     "docs": "https://docs.byteplus.com/en/docs/modelark/seedream-5-0-pro",
                     # Seedream images and Seedance video on the same ModelArk key, defaults first.
                     "models": [_model("dola-seedream-5-5-261028", "Seedream 5.5", default=True),
                                _model("dola-seedream-5-0-pro-260628", "Seedream 5.0 Pro"),
                                _model("dola-seedream-5-0-flash-260915", "Seedream 5.0 Flash")]
                     + sorted((_model(identity, entry["name"], kind="VIDEO", default=identity == byteplus_models.DEFAULT_MODEL)
                               for identity, entry in byteplus_models.MODELS.items()), key=lambda m: not m["default"])},
    "tripo_api": {"group": GENAI, "provider": "TRIPO", "method": "API_KEY", "runtime": None, "name": "Tripo 3D",
                  "base_url": "https://openapi.tripo3d.ai/v3", "probe": "/account/balance", "kind": "3D",
                  "docs": "https://developers.tripo3d.ai/en/docs/changelog",
                  "models": [_model("P2-20260801", "Tripo P2", default=True),
                             _model("v3.1-20260211", "Tripo 3.1")]},
    "meshy_api": {"group": GENAI, "provider": "MESHY", "method": "API_KEY", "runtime": None, "name": "Meshy 3D",
                  "base_url": "https://api.meshy.ai", "probe": "/openapi/v1/balance", "kind": "3D",
                  "docs": "https://docs.meshy.ai/en/api/changelog",
                  "models": [_model("meshy-7.1", "Meshy 7.1", default=True),
                             _model("meshy-t3-preview", "Meshy T3 Preview"),
                             _model("meshy-7", "Meshy 7")]},
    # fal: one queue API for video (fal_models), 3D (fal_3d) and image (fal_image). Its key is sent as
    # "Authorization: Key <key>" (auth_scheme). The free check reads one entry of fal's model list on api.fal.ai
    # (an absolute probe URL: the queue host has no such endpoint); it proves the key, not model access. Inputs
    # are uploaded through fal's storage API on rest.fal.ai (service_hosts admits it for the key).
    "fal_api": {"group": GENAI, "provider": "FAL", "method": "API_KEY", "runtime": None, "name": "fal Video",
                "base_url": "https://queue.fal.run", "probe": "https://api.fal.ai/v1/models?limit=1",
                "auth_scheme": "Key", "kind": "VIDEO", "service_hosts": ("queue.fal.run", "rest.fal.ai"),
                "storage_url": "https://rest.fal.ai", "key_url": "https://fal.ai/dashboard/keys",
                "docs": "https://fal.ai/docs/api-reference/inference-api/index",
                # The default first: Media Studio selects a connection's first ready model of a kind.
                "models": sorted((_model(identity, entry["name"], default=identity == fal_models.DEFAULT_MODEL)
                                  for identity, entry in fal_models.MODELS.items()), key=lambda m: not m["default"])
                + [_model(identity, entry["name"], kind="3D") for identity, entry in fal_3d.MODELS.items()]
                + [_model(identity, entry["name"], kind="IMAGE") for identity, entry in fal_image.MODELS.items()]},
    # Alibaba Cloud Model Studio: HappyWan video on a workspace-specific regional domain
    # (https://{WorkspaceId}.{region}.maas.aliyuncs.com/api/v1; alibaba_models, alibaba_video).
    "model_studio_api": {"group": GENAI, "provider": "ALIBABA", "method": "API_KEY", "runtime": None,
                         "name": "Alibaba Model Studio",
                         "base_url": "https://ap-southeast-1.maas.aliyuncs.com/api/v1", "probe": None,
                         "kind": "VIDEO", "workspace_host": True,
                         "key_url": "https://modelstudio.console.alibabacloud.com/?tab=globalset#/efm/api_key",
                         "docs": "https://www.alibabacloud.com/help/en/model-studio/happywan-video-generation-api-reference",
                         "models": sorted((_model(identity, entry["name"], default=identity == alibaba_models.DEFAULT_MODEL)
                                           for identity, entry in alibaba_models.MODELS.items()),
                                          key=lambda m: not m["default"])},
    # Higgsfield: HappyWan, Genjutsu Motion Transfer, DoP Turbo video and Soul 2 / Soul Cinema images
    # (https://api.higgsfield.ai; Authorization: Key {KEY_ID}:{KEY_SECRET}; higgsfield_models, higgsfield_media).
    "higgsfield_api": {"group": GENAI, "provider": "HIGGSFIELD", "method": "API_KEY", "runtime": None,
                       "name": "Higgsfield", "base_url": higgsfield_models.BASE_URL, "probe": None,
                       "auth_scheme": "Key", "kind": "VIDEO",
                       "key_url": "https://cloud.higgsfield.ai/api-keys",
                       "docs": "https://docs.higgsfield.ai/",
                       "models": sorted((_model(identity, entry["name"], default=identity == higgsfield_models.DEFAULT_VIDEO_MODEL)
                                         for identity, entry in higgsfield_models.VIDEO_MODELS.items()),
                                        key=lambda m: not m["default"])
                       + sorted((_model(identity, entry["name"], kind="IMAGE", default=identity == higgsfield_models.DEFAULT_IMAGE_MODEL)
                                 for identity, entry in higgsfield_models.IMAGE_MODELS.items()),
                                key=lambda m: not m["default"])},
    # Scenario: Studio-trained LoRAs and multi-LoRA composition (https://api.cloud.scenario.com/v1; Basic auth).
    "scenario_api": {"group": GENAI, "provider": "SCENARIO", "method": "API_KEY", "runtime": None,
                     "name": "Scenario", "base_url": scenario_models.BASE_URL, "probe": None,
                     "auth_scheme": "Basic", "kind": "IMAGE",
                     "key_url": "https://app.scenario.com/settings/api",
                     "docs": "https://docs.scenario.com/",
                     "models": [_model(identity, entry["name"], default=identity == scenario_models.DEFAULT_MODEL)
                                for identity, entry in scenario_models.MODELS.items()]},
    # Magnific (Freepik API): Creative/Precision Upscalers, Relight and Style Transfer (x-freepik-api-key).
    "magnific_api": {"group": GENAI, "provider": "MAGNIFIC", "method": "API_KEY", "runtime": None,
                     "name": "Magnific", "base_url": magnific_models.BASE_URL, "probe": None,
                     "auth_header": magnific_models.AUTH_HEADER, "kind": "IMAGE",
                     "key_url": "https://www.freepik.com/developers/dashboard/api-key",
                     "docs": "https://docs.freepik.com/api-reference/image-upscaler/post-image-upscaler",
                     "models": sorted((_model(identity, entry["name"], default=identity == magnific_models.DEFAULT_MODEL)
                                       for identity, entry in magnific_models.MODELS.items()),
                                      key=lambda m: not m["default"])},
    # Kling AI direct API: Kling 4.5 Preview on the global Singapore endpoint (https://api-singapore.klingai.com;
    # Authorization: Bearer <API_KEY>; kling_models, kling_video). Legacy AK/SK JWT auth is not used here.
    "kling_api": {"group": GENAI, "provider": "KLING", "method": "API_KEY", "runtime": None,
                  "name": "Kling AI", "base_url": kling_models.BASE_URL, "probe": None, "kind": "VIDEO",
                  "key_url": "https://kling.ai/dev/api-key",
                  "docs": "https://kling.ai/document-api/api/video/4-5-preview/text-to-video",
                  "endpoint_note": n_("Uses the Kling AI global (Singapore) API endpoint (api-singapore.klingai.com) "
                                      "with a Kling API key (not legacy AK/SK)."),
                  "models": sorted((_model(identity, entry["name"], default=identity == kling_models.DEFAULT_MODEL)
                                    for identity, entry in kling_models.MODELS.items()),
                                   key=lambda m: not m["default"])},
}

# Legacy Preferences EnumProperty items (``ui.PROVIDERS``), kept here so ``ui.py`` stays under its size pin.
LEGACY_PROVIDERS = [
    ("codex_subscription", n_("ChatGPT / Codex subscription"), n_("Use the official Codex runtime and native ChatGPT login")),
    ("codex_api", n_("OpenAI API key"), n_("Usage is billed to your OpenAI API account")),
    ("claude_subscription", n_("Claude subscription"), n_("Sign in through the unmodified Claude Code binary")),
    ("claude_api", n_("Claude API key"), n_("Usage is billed to your Claude API account")),
    ("grok_api", n_("Grok API key"), n_("Grok through the Codex runtime, billed to your xAI account")),
    ("minimax_api", n_("MiniMax API key"), n_("MiniMax M4 through the Codex runtime")),
    ("kimi_api", n_("Kimi API key"), n_("Kimi K3.1 and K3 through the Codex runtime")),
    ("deepseek_api", n_("DeepSeek API key"), n_("DeepSeek Flash and V4 Pro through the Codex runtime")),
    ("qwen_api", n_("Qwen API key"), n_("Qwen4 Max and Qwen4 35B A3B via Alibaba Cloud Model Studio international (Singapore) endpoint")),
]
