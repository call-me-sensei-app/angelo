# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Codex launch spec, production lockdown flags, and dynamic tool schemas for headless Angelo (NO_NUMPY_OK)."""

import json
import os
from pathlib import Path
import shutil
import sys

from . import agent_runtime

DEFAULT_AGENT_IDLE_SECONDS = 300.0
DEFAULT_SESSION_IDLE_SECONDS = 900.0
DEFAULT_MAX_SESSIONS = 8
DEFAULT_TURN_TIMEOUT = 240.0
MAX_PROMPT_CHARS = 65536
MAX_HISTORY_TURNS = 64

# All Codex approval methods are explicitly declined (defense-in-depth alongside tool lockdown).
DECLINE_METHODS = frozenset({
    "item/commandExecution/requestApproval",
    "item/fileChange/requestApproval",
    "item/permissions/requestApproval",
})

# Production lockdown overrides matching ``runtime_launch.py`` (plus web_search disabled for headless).
HEADLESS_CODEX_LOCKDOWN = {
    "sandbox_mode": '"read-only"',
    "approval_policy": '"on-request"',
    "web_search": '"disabled"',
    "features.shell_tool": "false",
    "features.code_mode": "false",
    "features.code_mode_only": "false",
    "features.sleep_tool": "false",
    "features.tool_suggest": "false",
    "features.remote_plugin": "false",
    "features.multi_agent": "false",
    "features.multi_agent_v2": "false",
    "features.goals": "false",
    "features.view_image": "false",
    "features.shell_snapshot": "false",
    "notify": "[]",
    "otel.exporter": '"none"',
    "otel.trace_exporter": '"none"',
    "otel.metrics_exporter": '"none"',
    "otel.log_user_prompt": "false",
    "otel.log_agent_responses": "false",
    "otel.log_guardian_assessments": "false",
    "features.memories": "false",
    "memories.generate_memories": "false",
    "memories.use_memories": "false",
    "history.persistence": '"none"',
    "approvals_reviewer": '"user"',
    "project_root_markers": "[]",
    "project_doc_max_bytes": "0",
    "features.apps": "false",
    "features.plugins": "false",
    "features.hooks": "false",
    "features.browser_use": "false",
    "features.computer_use": "false",
    "features.in_app_browser": "false",
    "features.image_generation": "false",
    "features.skill_search": "false",
    "features.skill_mcp_dependency_install": "false",
    "features.skip_host_skill_discovery": "true",
    "skills.include_instructions": "false",
    "include_permissions_instructions": "false",
    "include_apps_instructions": "false",
    "include_collaboration_mode_instructions": "false",
    "include_environment_context_time": "false",
    "agents.enabled": "false",
    "features.instant_interrupt": "false",
}

HEADLESS_SYSTEM_INSTRUCTIONS = (
    "You are Angelo, a 3D scene director running in headless Blender 5.3 with a live Three.js browser preview.\n"
    "Rules:\n"
    "- Use the provided Angelo 3D tools to inspect, build, light, rig, simulate, render, and export scenes.\n"
    "- Never attempt shell commands, file writes outside Angelo tools, or unreviewed Python execution.\n"
    "- Before editing existing objects, inspect handles and revisions with angelo_scene_search / angelo_scene_object "
    "and pass matching read_set/write_set entries to angelo_scene_program (mode='APPLY').\n"
    "- For blockout scenes and video guides, assemble clean 3D blockout geometry + camera + lighting using "
    "angelo_scene_program, then optionally render 5-pass video guides (clay, color ID, depth, normal, edge) "
    "using angelo_blockout_video.\n"
    "- Verify your scene after major edits with angelo_inspect_scene (and angelo_view when available).\n"
    "- Keep final replies concise with exact object names, camera setup, and exported paths."
)


def _canonical_tool_entry(name):
    """Pull a canonical tool schema directly from ``tool_specs.TOOLS`` / ``view_spec.VIEW_TOOLS``."""
    try:
        from . import tool_specs
        for item in tool_specs.TOOLS:
            if item.get("name") == name:
                return {
                    "name": item["name"],
                    "description": str(item.get("description") or ""),
                    "inputSchema": dict(item.get("inputSchema") or {"type": "object", "properties": {}}),
                }
    except Exception:  # noqa: BLE001
        pass
    if name == "angelo_view":
        try:
            from . import view_spec
            item = view_spec.VIEW_TOOLS[0]
            return {
                "name": item["name"],
                "description": str(item.get("description") or ""),
                "inputSchema": dict(item["inputSchema"]),
            }
        except Exception:  # noqa: BLE001
            pass
    return None


def headless_dynamic_tools(*, include_view=True):
    """Dynamic tool declarations exposed to Codex ``thread/start`` for headless 3D sessions."""
    tools = []
    for canonical in ("angelo_inspect_scene", "angelo_scene_search", "angelo_scene_object"):
        entry = _canonical_tool_entry(canonical)
        if entry is not None:
            tools.append(entry)
    if not any(t["name"] == "angelo_inspect_scene" for t in tools):
        tools.append({
            "name": "angelo_inspect_scene",
            "description": "Inspect the active headless Blender scene (objects, transforms, cameras, materials).",
            "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        })

    handle_rev = {
        "type": "object",
        "properties": {
            "handle": {"type": "string", "minLength": 1, "maxLength": 160},
            "revision": {"type": "string", "minLength": 1, "maxLength": 128},
        },
        "required": ["handle", "revision"],
        "additionalProperties": False,
    }
    tools.append({
        "name": "angelo_scene_program",
        "description": (
            "Execute a validated native Angelo scene program (mode='APPLY') to create or edit meshes, "
            "blockout architecture/props, PBR materials, lights, cameras, modifiers, armatures, and animations. "
            "Pass read_set/write_set from angelo_scene_search or angelo_scene_object when modifying existing objects."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "mode": {"type": "string", "enum": ["APPLY"], "default": "APPLY"},
                "read_set": {"type": "array", "items": handle_rev, "maxItems": 64},
                "write_set": {"type": "array", "items": handle_rev, "maxItems": 64},
                "operations": {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": 32,
                    "items": {
                        "type": "object",
                        "properties": {
                            "kind": {
                                "type": "string",
                                "minLength": 1,
                                "maxLength": 64,
                                "description": (
                                    "Canonical Angelo action kind (e.g. create_primitive, create_object, "
                                    "transform, material_principled, material_assign, camera_create, "
                                    "light_create, modifier_add, action_catalog_search)."
                                ),
                            },
                            "target": {
                                "oneOf": [
                                    {"type": "string", "minLength": 1, "maxLength": 160},
                                    {"type": "null"},
                                ],
                                "description": (
                                    "Document handle from read_set/write_set, $alias created earlier in this "
                                    "program, scene handle for scene-scoped ops, or null for create_* ops."
                                ),
                            },
                            "parameters": {
                                "type": "object",
                                "description": (
                                    "Typed parameters matching the canonical action schema "
                                    "(discover any action schema via action_catalog_search)."
                                ),
                            },
                        },
                        "required": ["kind", "parameters"],
                        "additionalProperties": False,
                    },
                    "description": (
                        "Ordered list of canonical native Angelo scene operations "
                        "(e.g. create_primitive, create_object, transform, material_principled, "
                        "material_assign, camera_create, light_create, modifier_add, action_catalog_search)."
                    ),
                },
                "post": {"type": "object"},
                "rollback": {"type": "boolean"},
            },
            "required": ["operations"],
            "additionalProperties": False,
        },
    })

    if include_view:
        view_entry = _canonical_tool_entry("angelo_view")
        if view_entry is not None:
            tools.append(view_entry)

    tools.extend([
        {
            "name": "angelo_blockout_video",
            "description": "Render synchronized multi-pass blockout video guides (COLOR, CLAY, COLOR_ID, CEL, DEPTH, CAMERA_NORMAL, EDGE) with Frame Store caching.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "preset": {"type": "string", "enum": ["VIDEO_GEN_5PASS", "VIDEO_GEN_4PASS", "COLOR_CLAY_CEL", "ANIME_LINE_CONTROL", "CLAY_AND_DEPTH", "CUSTOM"]},
                    "passes": {
                        "type": "array",
                        "items": {
                            "type": "string",
                            "enum": ["COLOR", "CLAY", "COLOR_ID", "CEL", "DEPTH", "CAMERA_NORMAL", "EDGE"],
                        },
                    },
                    "frame_start": {"type": "integer"},
                    "frame_end": {"type": "integer"},
                    "fps": {"type": "integer"},
                    "width": {"type": "integer"},
                    "height": {"type": "integer"},
                    "cycles_samples": {"type": "integer"},
                    "export_mp4": {"type": "boolean", "default": True},
                    "use_frame_store": {"type": "boolean", "default": True},
                },
                "additionalProperties": True,
            },
        },
        {
            "name": "angelo_cloth_sim",
            "description": "Run native XPBD/DAT cloth or soft-body simulation on a mesh in the active scene.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "target_name": {"type": "string"},
                    "collider_names": {"type": "array", "items": {"type": "string"}},
                    "fabric_preset": {"type": "string"},
                    "frames": {"type": "integer"},
                    "substeps": {"type": "integer"},
                    "iterations": {"type": "integer"},
                },
                "additionalProperties": True,
            },
        },
        {
            "name": "angelo_mesh_to_hair",
            "description": "Convert a hair mesh object in the active scene into 3D Hair Curves or Hair Cards.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "target_name": {"type": "string"},
                    "output_mode": {"type": "string", "enum": ["HAIR_CURVES", "HAIR_CARDS"]},
                    "export_format": {"type": "string"},
                },
                "additionalProperties": True,
            },
        },
        {
            "name": "angelo_engine_check",
            "description": (
                "Run game-engine preflight checks (ROBLOX, GODOT, UNITY, UNREAL) on the active scene before export."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "target": {"type": "string", "enum": ["ROBLOX", "GODOT", "UNITY", "UNREAL"]},
                    "format": {"type": "string", "enum": ["AUTO", "GLB", "FBX"], "default": "AUTO"},
                    "selection_only": {"type": "boolean", "default": False},
                },
                "required": ["target"],
                "additionalProperties": False,
            },
        },
        {
            "name": "angelo_export_scene",
            "description": (
                "Export the current scene to GLB, GLTF, FBX, USD/USDC/USDA/USDZ, OBJ, ABC, STL, PLY, 3MF, DAE, DXF, "
                "X3D, PMX, VRM, VRM0, VRMA, STEP, IGES, 3DM, or BLEND inside the session workspace, with optional game-engine target "
                "preset + preflight + read-back verification (ROBLOX, GODOT, UNITY, UNREAL)."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "target": {"type": "string", "enum": ["ROBLOX", "GODOT", "UNITY", "UNREAL"]},
                    "export_format": {"type": "string", "enum": [
                        "AUTO", "GLB", "GLTF", "FBX", "USD", "USDC", "USDA", "USDZ", "OBJ", "ABC",
                        "STL", "PLY", "3MF", "DAE", "DXF", "X3D", "PMX", "VRM", "VRM0", "VRMA", "STEP", "IGES", "3DM", "BLEND",
                    ]},
                    "output_path": {"type": "string"},
                    "selection_only": {"type": "boolean", "default": False},
                },
                "additionalProperties": False,
            },
        },
    ])
    return tools


def find_codex_binary(explicit=None, *, binary_hint=None, environ=None):
    """Locate the bundled Angelo Codex runtime (honouring ``ANGELO_AGENT_RUNTIME=off``) or fallback CLI."""
    env = os.environ if environ is None else environ
    if explicit:
        p = Path(str(explicit)).expanduser()
        if p.is_file():
            return str(p.resolve())
        raise FileNotFoundError(f"Configured Codex binary not found: {explicit}")
    if str(env.get("ANGELO_AGENT_RUNTIME") or "").strip().lower() != "off":
        bundled = agent_runtime.executable()
        if bundled and Path(bundled).is_file():
            return str(Path(bundled).resolve())
    for env_key in ("ANGELO_SERVER_CODEX_BIN", "ANGELO_CODEX_BIN"):
        raw = str(env.get(env_key) or "").strip()
        if raw and Path(raw).expanduser().is_file():
            return str(Path(raw).expanduser().resolve())
    if str(env.get("ANGELO_AGENT_RUNTIME") or "").strip().lower() != "off":
        exe_name = "codex.exe" if sys.platform == "win32" else "codex"
        here = Path(__file__).resolve()
        roots = [Path("/opt/angelo")] + list(here.parents[:6])
        if binary_hint:
            hint_p = Path(str(binary_hint)).resolve()
            roots = list(hint_p.parents[:4]) + roots
        for root in roots:
            for rel in (
                Path("agent-runtime") / exe_name,
                Path("Helpers") / exe_name,
                Path("Contents") / "Helpers" / exe_name,
            ):
                cand = root / rel
                if cand.is_file():
                    return str(cand.resolve())
    if str(env.get("ANGELO_DISABLE_LOCAL_CLI") or "").strip() != "1":
        on_path = shutil.which("codex")
        if on_path:
            return on_path
    return None


def resolve_provider(provider, environ):
    """Resolve ``auto`` into concrete provider name: ``openai``, ``gemini``, ``custom``, or ``local``."""
    env = os.environ if environ is None else environ
    prov = (provider or env.get("ANGELO_AGENT_PROVIDER") or "auto").strip().lower()
    if prov == "auto":
        if env.get("OPENAI_API_KEY"):
            return "openai"
        if env.get("GEMINI_API_KEY") or env.get("ANGELO_GEMINI_API_KEY") or env.get("GOOGLE_API_KEY"):
            return "gemini"
        if env.get("ANGELO_AGENT_BASE_URL"):
            return "custom"
        return "local"
    return prov


def build_codex_app_server_launch(codex_binary, *, provider="auto", model="", base_url="",
                                  codex_home=None, environ=None, gateway_proxy=None):
    """Build hardened ``codex app-server`` command, environment, and post-init auth spec.

    Matches Angelo's production ``runtime_launch.py`` lockdown (shell/code_mode/apps/plugins/
    hooks/memories/notify/OTEL/web_search all disabled; ``approval_policy="on-request"``).
    When ``gateway_proxy`` is provided, routes Codex through the slot-isolated loopback proxy
    so no static org LLM API keys need to exist in container environment variables.
    """
    env = dict(os.environ if environ is None else environ)
    prov = resolve_provider(provider, env)
    bundled = agent_runtime.is_agent_runtime(str(codex_binary))

    cmd = [str(codex_binary), "app-server", "--listen", "stdio://"]
    if bundled:
        agent_runtime.require_user_config_ignored()
        cmd.insert(2, agent_runtime.IGNORE_USER_CONFIG)

    overrides = dict(HEADLESS_CODEX_LOCKDOWN)
    if bundled:
        overrides["tools.experimental_request_user_input.enabled"] = "false"
    else:
        overrides["tools.view_image"] = "false"

    child_env = {
        "PATH": env.get("PATH", ""),
        "HOME": env.get("HOME", ""),
        "LANG": env.get("LANG", "C.UTF-8"),
        "LC_ALL": env.get("LC_ALL", "C.UTF-8"),
        "SSL_CERT_FILE": env.get("SSL_CERT_FILE", ""),
        "SSL_CERT_DIR": env.get("SSL_CERT_DIR", ""),
        "HTTPS_PROXY": env.get("HTTPS_PROXY", ""),
        "HTTP_PROXY": env.get("HTTP_PROXY", ""),
        "NO_PROXY": env.get("NO_PROXY", ""),
    }
    child_env = {k: v for k, v in child_env.items() if v}

    # Only isolate CODEX_HOME for non-local providers; local desktop ChatGPT logins reuse ~/.codex.
    if (gateway_proxy is not None or prov != "local") and codex_home:
        child_env["CODEX_HOME"] = str(codex_home)
        Path(codex_home).mkdir(parents=True, exist_ok=True)
    elif env.get("CODEX_HOME"):
        child_env["CODEX_HOME"] = env["CODEX_HOME"]

    eff_model = str(model or env.get("ANGELO_AGENT_MODEL") or "").strip()
    api_key_login = ""
    model_provider = None

    if gateway_proxy is not None:
        gateway_proxy.ensure_started()
        child_env["ANGELO_AGENT_API_KEY"] = gateway_proxy.proxy_secret
        no_proxy = child_env.get("NO_PROXY", "")
        if "127.0.0.1" not in no_proxy:
            child_env["NO_PROXY"] = f"{no_proxy},127.0.0.1,localhost".lstrip(",")
        wire_api = "gemini" if prov == "gemini" else "responses"
        overrides.update(gateway_proxy.provider_overrides(wire_api=wire_api))
        model_provider = gateway_proxy.slot_provider_name(0)
        overrides["model_provider"] = json.dumps(model_provider)
        prov = "gateway"
    elif prov == "openai":
        api_key_login = str(env.get("OPENAI_API_KEY") or env.get("ANGELO_AGENT_API_KEY") or "").strip()
        if not api_key_login:
            raise ValueError("OPENAI_API_KEY (or ANGELO_AGENT_API_KEY) is required when provider='openai'")
        overrides["model_provider"] = '"openai"'
        model_provider = "openai"
    elif prov == "gemini":
        key = str(
            env.get("GEMINI_API_KEY")
            or env.get("ANGELO_GEMINI_API_KEY")
            or env.get("GOOGLE_API_KEY")
            or env.get("ANGELO_AGENT_API_KEY")
            or ""
        ).strip()
        if not key:
            raise ValueError(
                "GEMINI_API_KEY (or ANGELO_GEMINI_API_KEY / GOOGLE_API_KEY / ANGELO_AGENT_API_KEY) is required for provider='gemini'"
            )
        child_env["ANGELO_GEMINI_API_KEY"] = key
        base = str(base_url or env.get("ANGELO_AGENT_BASE_URL") or "https://generativelanguage.googleapis.com/v1beta").strip()
        overrides.update({
            "model_provider": '"gemini"',
            "model_providers.gemini.name": '"Gemini API"',
            "model_providers.gemini.base_url": json.dumps(base),
            "model_providers.gemini.wire_api": '"gemini"',
            "model_providers.gemini.env_http_headers.x-goog-api-key": '"ANGELO_GEMINI_API_KEY"',
            "model_providers.gemini.requires_openai_auth": "false",
            "model_providers.gemini.supports_websockets": "false",
            "model_providers.gemini.stream_idle_timeout_ms": "120000",
            "model_providers.gemini.stream_max_retries": "3",
        })
        model_provider = "gemini"
        if not eff_model:
            eff_model = "gemini-4-carbon"
    elif prov == "custom":
        base = str(base_url or env.get("ANGELO_AGENT_BASE_URL") or "").strip()
        if not base:
            raise ValueError("ANGELO_AGENT_BASE_URL is required when provider='custom'")
        key = str(env.get("ANGELO_AGENT_API_KEY") or env.get("OPENAI_API_KEY") or "").strip()
        if key:
            child_env["ANGELO_AGENT_API_KEY"] = key
        overrides.update({
            "model_provider": '"custom"',
            "model_providers.custom.name": '"Custom OpenAI-Compatible"',
            "model_providers.custom.base_url": json.dumps(base),
            "model_providers.custom.wire_api": '"responses"',
            "model_providers.custom.requires_openai_auth": "false",
            "model_providers.custom.supports_websockets": "false",
        })
        if key:
            overrides["model_providers.custom.env_key"] = '"ANGELO_AGENT_API_KEY"'
        model_provider = "custom"
    else:
        overrides["model_provider"] = '"openai"'
        model_provider = "openai"

    if eff_model:
        overrides["model"] = json.dumps(eff_model)

    for key, val in overrides.items():
        cmd.extend(["-c", f"{key}={val}"])

    return {
        "cmd": cmd,
        "env": child_env,
        "provider": prov,
        "model_provider": model_provider,
        "model": eff_model,
        "bundled": bundled,
        "api_key_login": api_key_login,
    }
