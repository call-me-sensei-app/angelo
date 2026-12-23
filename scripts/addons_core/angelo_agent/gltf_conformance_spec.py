# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Closed typed contract for Angelo v3.3.0 Strict Khronos glTF 2.0 Conformance & Sanitizer (NO_NUMPY_OK)."""

from .action_schema_types import boolean, enum, nullable, obj, text

GLTF_PROFILES = ("SPEC_ONLY", "GAME_STANDARD", "MOBILE_WEB", "VRCHAT_AVATAR")

GLTF_CONFORMANCE_SCHEMA = obj({
    "filepath": text(512),
    "profile": enum(GLTF_PROFILES, "GAME_STANDARD"),
    "sanitize": boolean(False),
    "output_path": nullable(text(512)),
}, required=("filepath",))

GLTF_CONF_SCHEMAS = {"gltf_conformance_check": GLTF_CONFORMANCE_SCHEMA}
GLTF_CONF_SCENE_KINDS = frozenset({"gltf_conformance_check"})
GLTF_CONF_CREATE_KINDS = frozenset()
GLTF_CONF_GEOMETRY_KEEPS = frozenset({"gltf_conformance_check"})
GLTF_CONF_MUTATIONS = {"gltf_conformance_check": ()}
GLTF_CONF_NOTES = {
    "gltf_conformance_check": (
        "Strict Khronos glTF 2.0 binary/JSON conformance validator separating spec errors from "
        "game-engine profile warnings, with optional idempotent mechanical sanitization to a new file."
    ),
}


def gltf_conformance_spec_rules():
    def _check_gltf(result, _raw=None):
        p = result["parameters"]
        if not str(p.get("filepath") or "").strip():
            raise ValueError("gltf_conformance_check requires filepath")
        if p.get("sanitize") and not str(p.get("output_path") or "").strip():
            raise ValueError("gltf_conformance_check sanitize=True requires a separate output_path")
        return result

    return {"gltf_conformance_check": _check_gltf}


def gltf_conformance_references(_operation):
    return []
