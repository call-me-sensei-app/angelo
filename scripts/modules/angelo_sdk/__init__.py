# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Typed Python Authoring SDK for Angelo 4.0.0 (zero ``bpy`` required).

Compiles concise, loop-friendly, type-checked Python code directly into validated, transactional
Angelo scene-program JSON (``.ang.json`` / ``angelo_scene_program``) and native ``angelo-lite cad``
CSG trees — combining Python brevity & math with Angelo's 152 native studios, 1-Undo safety,
declarative 3D assertions, and cross-platform macOS/Windows/Linux execution.
"""

from .assertions import Assert
from .cad import CadAssembly, CadMaterial, CadSolid
from .program import SceneProgram

__all__ = [
    "Assert",
    "CadAssembly",
    "CadMaterial",
    "CadSolid",
    "SceneProgram",
]
