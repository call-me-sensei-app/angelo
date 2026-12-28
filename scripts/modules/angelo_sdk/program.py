# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Fluent typed builder for Angelo ``angelo_scene_program`` JSON and ``.ang.json`` files."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Sequence


class SceneProgram:
    """Typed, composable builder that compiles into an Angelo scene-program dict or ``.ang.json``."""

    def __init__(
        self,
        *,
        mode: str = "APPLY",
        on_error: str = "ABORT",
        detail: str = "delta",
        max_bytes: int | None = None,
    ) -> None:
        self.mode = mode
        self.on_error = on_error
        self.detail = detail
        self.max_bytes = max_bytes
        self.operations: list[dict[str, Any]] = []
        self.post_spec: dict[str, Any] = {}
        self.expected_checks: list[dict[str, Any]] = []
        self._alias_seq = 0

    def _next_alias(self, prefix: str) -> str:
        self._alias_seq += 1
        return f"${prefix}_{self._alias_seq}"

    def op(self, kind: str, target: str | None = None, **parameters: Any) -> "SceneProgram":
        clean = {k: v for k, v in parameters.items() if v is not None}
        self.operations.append({"kind": kind, "target": target, "parameters": clean})
        return self

    def include(self, program_file: str, *, vars: dict[str, Any] | None = None) -> "SceneProgram":
        entry: dict[str, Any] = {"$include": program_file}
        if vars:
            entry["vars"] = dict(vars)
        self.operations.append(entry)
        return self

    def primitive(
        self,
        kind: str,
        *,
        name: str | None = None,
        alias: str | None = None,
        location: Sequence[float] | None = None,
        rotation: Sequence[float] | None = None,
        scale: Sequence[float] | None = None,
        **extra: Any,
    ) -> str:
        al = alias or self._next_alias(kind.lower())
        if not al.startswith("$"):
            al = "$" + al
        params: dict[str, Any] = {"primitive": kind.upper(), "alias": al}
        if name is not None:
            params["name"] = name
        if location is not None:
            params["location"] = [float(x) for x in location]
        if rotation is not None:
            params["rotation"] = [float(x) for x in rotation]
        if scale is not None:
            params["scale"] = [float(x) for x in scale]
        params.update(extra)
        self.op("create_primitive", None, **params)
        return al

    def transform(
        self,
        target: str,
        *,
        location: Sequence[float] | None = None,
        rotation: Sequence[float] | None = None,
        scale: Sequence[float] | None = None,
        mode: str = "SET",
    ) -> "SceneProgram":
        return self.op(
            "transform",
            target,
            mode=mode,
            location=[float(x) for x in location] if location is not None else None,
            rotation=[float(x) for x in rotation] if rotation is not None else None,
            scale=[float(x) for x in scale] if scale is not None else None,
        )

    def boolean(
        self,
        target: str,
        cutter: str,
        *,
        operation: str = "DIFFERENCE",
        solver: str = "MANIFOLD",
        delete_cutter: bool = True,
    ) -> "SceneProgram":
        self.op(
            "mesh_boolean",
            target,
            operation=operation.upper(),
            cutter=cutter,
            solver=solver.upper(),
        )
        if delete_cutter:
            self.op("object_delete", cutter)
        return self

    def bevel(self, target: str, *, offset: float = 0.05, segments: int = 3) -> "SceneProgram":
        return self.op("mesh_bevel", target, offset=float(offset), segments=int(segments))

    def material_principled(
        self,
        target: str,
        *,
        name: str = "Material",
        base_color: Sequence[float] = (0.8, 0.8, 0.8, 1.0),
        metallic: float = 0.0,
        roughness: float = 0.5,
        inputs: dict[str, Any] | None = None,
        **extra: Any,
    ) -> "SceneProgram":
        col = list(base_color)
        if len(col) == 3:
            col.append(1.0)
        bsdf_inputs: dict[str, Any] = {
            "Base Color": [float(c) for c in col],
            "Metallic": float(metallic),
            "Roughness": float(roughness),
        }
        if inputs:
            bsdf_inputs.update(inputs)
        return self.op(
            "material_principled",
            target,
            name=name,
            inputs=bsdf_inputs,
            **extra,
        )

    def anime_character(self, *, alias: str = "$hero", preset: str = "STANDARD", **extra: Any) -> str:
        al = alias if alias.startswith("$") else "$" + alias
        self.op("anime_character_base", None, alias=al, preset=preset, **extra)
        return al

    def anime_garment(self, target: str, *, garment_type: str = "PLEATED_SKIRT", **extra: Any) -> "SceneProgram":
        return self.op("anime_garment_fit", target, garment_type=garment_type, **extra)

    def treegen(self, *, alias: str = "$tree", species: str = "OAK", **extra: Any) -> str:
        al = alias if alias.startswith("$") else "$" + alias
        self.op("treegen_studio", None, alias=al, species=species, **extra)
        return al

    def weathering(self, target: str, *, operation: str = "ADD_MOSS", **extra: Any) -> "SceneProgram":
        return self.op("weathering_ops", target, operation=operation, **extra)

    def camera(
        self,
        *,
        name: str = "Camera",
        location: Sequence[float] = (5.0, -5.0, 3.0),
        look_at: Sequence[float] = (0.0, 0.0, 0.0),
        lens: float = 50.0,
        **settings: Any,
    ) -> "SceneProgram":
        return self.op(
            "camera_create",
            None,
            name=name,
            location=[float(x) for x in location],
            look_at=[float(x) for x in look_at],
            settings={"lens": float(lens), **settings},
        )

    def light(
        self,
        *,
        name: str = "KeyLight",
        light_type: str = "AREA",
        energy: float = 200.0,
        location: Sequence[float] = (3.0, -3.0, 5.0),
        **settings: Any,
    ) -> "SceneProgram":
        cfg = {"light_type": light_type.upper(), "energy": float(energy), **settings}
        return self.op("light_create", None, name=name, location=[float(x) for x in location], settings=cfg)

    def post(
        self,
        *,
        save: bool | str | None = None,
        checkpoint: str | None = None,
        export: dict[str, Any] | list[dict[str, Any]] | None = None,
        render: dict[str, Any] | None = None,
        preview: dict[str, Any] | None = None,
        assertions: list[dict[str, Any]] | None = None,
    ) -> "SceneProgram":
        if save is not None:
            self.post_spec["save"] = save
        if checkpoint is not None:
            self.post_spec["checkpoint"] = checkpoint
        if export is not None:
            self.post_spec["export"] = export
        if render is not None:
            self.post_spec["render"] = render
        if preview is not None:
            self.post_spec["preview"] = preview
        if assertions is not None:
            self.post_spec["assert"] = list(assertions)
        return self

    def to_dict(self) -> dict[str, Any]:
        doc: dict[str, Any] = {
            "mode": self.mode,
            "operations": list(self.operations),
        }
        if self.on_error != "ABORT":
            doc["on_error"] = self.on_error
        if self.detail != "delta":
            doc["detail"] = self.detail
        if self.max_bytes is not None:
            doc["max_bytes"] = int(self.max_bytes)
        if self.expected_checks:
            doc["expected_checks"] = list(self.expected_checks)
        if self.post_spec:
            doc["post"] = dict(self.post_spec)
        return doc

    def save(self, path: str | os.PathLike[str]) -> Path:
        dst = Path(path)
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_text(json.dumps(self.to_dict(), indent=2) + "\n", encoding="utf-8")
        return dst

    def validate(self) -> dict[str, Any]:
        """Run local <5 ms static preflight without needing a running Blender worker."""
        addons_dir = str(Path(__file__).resolve().parents[1].parent / "addons_core")
        if addons_dir not in sys.path:
            sys.path.insert(0, addons_dir)
        from angelo_agent import program_preflight
        return program_preflight.validate_program_static(self.to_dict())

    def run(
        self,
        *,
        blend_file: str | os.PathLike[str],
        client: str = "external",
        state_dir: str | None = None,
        in_place: bool = False,
        timeout: float = 120.0,
    ) -> dict[str, Any]:
        """Execute this program against ``blend_file`` via Angelo's local CLI (warm daemon by default)."""
        cli_script = Path(__file__).resolve().parents[1].parent / "angelo" / "angelo_cli.py"
        cmd = [sys.executable, "-I", str(cli_script), "--client", client, "--file", str(blend_file)]
        if state_dir:
            cmd.extend(["--state-dir", str(state_dir)])
        if in_place:
            cmd.append("--in-place")
        cmd.extend(["call", "angelo_scene_program", json.dumps(self.to_dict())])
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        try:
            return json.loads(proc.stdout)
        except ValueError:
            return {"ok": False, "returncode": proc.returncode, "stdout": proc.stdout, "stderr": proc.stderr}
