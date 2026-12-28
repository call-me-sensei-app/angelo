# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Typed Python CSG builder for ``angelo-lite cad`` (<15 ms watertight GLB, zero Blender/GPU)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Sequence


@dataclass(frozen=True)
class CadMaterial:
    name: str = "Material"
    base_color: tuple[float, float, float, float] = (0.8, 0.8, 0.8, 1.0)
    metallic: float = 0.0
    roughness: float = 0.5

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "base_color": list(self.base_color),
            "metallic": float(self.metallic),
            "roughness": float(self.roughness),
        }


class CadSolid:
    """Immutable CSG expression node supporting ``+`` (union), ``-`` (difference), ``&`` (intersect)."""

    def __init__(self, spec: dict[str, Any]) -> None:
        self._spec = dict(spec)

    @classmethod
    def box(cls, size: Sequence[float] = (1.0, 1.0, 1.0), *, center: bool = True) -> "CadSolid":
        return cls({"op": "box", "size": [float(x) for x in size], "center": bool(center)})

    @classmethod
    def cylinder(
        cls,
        *,
        radius: float = 0.5,
        height: float = 1.0,
        radius_top: float | None = None,
        segments: int = 32,
        center: bool = True,
    ) -> "CadSolid":
        d: dict[str, Any] = {"op": "cylinder", "radius": float(radius), "height": float(height),
                             "segments": int(segments), "center": bool(center)}
        if radius_top is not None:
            d["radius_top"] = float(radius_top)
        return cls(d)

    @classmethod
    def sphere(cls, *, radius: float = 0.5, segments: int = 32) -> "CadSolid":
        return cls({"op": "sphere", "radius": float(radius), "segments": int(segments)})

    @classmethod
    def torus(cls, *, major_radius: float = 1.0, minor_radius: float = 0.25,
              major_segments: int = 32, minor_segments: int = 16) -> "CadSolid":
        return cls({"op": "torus", "major_radius": float(major_radius), "minor_radius": float(minor_radius),
                    "major_segments": int(major_segments), "minor_segments": int(minor_segments)})

    @classmethod
    def extrude(cls, polygons: list[list[list[float]]], *, height: float = 1.0,
                center: bool = False, twist_deg: float = 0.0, divisions: int = 0) -> "CadSolid":
        return cls({"op": "extrude", "polygons": polygons, "height": float(height),
                    "center": bool(center), "twist_deg": float(twist_deg), "divisions": int(divisions)})

    @classmethod
    def revolve(cls, polygons: list[list[list[float]]], *, segments: int = 32, revolve_deg: float = 360.0) -> "CadSolid":
        return cls({"op": "revolve", "polygons": polygons, "segments": int(segments), "revolve_deg": float(revolve_deg)})

    def translate(self, x: float, y: float, z: float) -> "CadSolid":
        return CadSolid({"op": "transform", "child": self._spec, "translate": [float(x), float(y), float(z)]})

    def rotate_deg(self, rx: float, ry: float, rz: float) -> "CadSolid":
        return CadSolid({"op": "transform", "child": self._spec, "rotate_deg": [float(rx), float(ry), float(rz)]})

    def scale(self, sx: float, sy: float | None = None, sz: float | None = None) -> "CadSolid":
        vec = [float(sx), float(sx if sy is None else sy), float(sx if sz is None else sz)]
        return CadSolid({"op": "transform", "child": self._spec, "scale": vec})

    def __add__(self, other: "CadSolid") -> "CadSolid":
        return CadSolid({"op": "union", "children": [self._spec, other._spec]})

    def __sub__(self, other: "CadSolid") -> "CadSolid":
        return CadSolid({"op": "difference", "base": self._spec, "cutters": [other._spec]})

    def __and__(self, other: "CadSolid") -> "CadSolid":
        return CadSolid({"op": "intersect", "children": [self._spec, other._spec]})

    def subtract_all(self, cutters: Sequence["CadSolid"]) -> "CadSolid":
        return CadSolid({"op": "difference", "base": self._spec, "cutters": [c._spec for c in cutters]})

    def to_dict(self) -> dict[str, Any]:
        return dict(self._spec)

    def build_glb(
        self,
        out_path: str | os.PathLike[str],
        *,
        name: str = "Part",
        material: CadMaterial | None = None,
        angelo_lite_bin: str | None = None,
    ) -> dict[str, Any]:
        return CadAssembly([(name, self, material)]).build_glb(out_path, angelo_lite_bin=angelo_lite_bin)


def _find_lite_binary(explicit: str | None = None) -> str:
    if explicit:
        return explicit
    env_bin = os.environ.get("ANGELO_LITE_BIN")
    if env_bin and os.path.isfile(env_bin):
        return env_bin
    root = Path(__file__).resolve().parents[3]
    for name in ("angelo-lite", "angelo-lite.exe"):
        cand = root / name
        if cand.is_file():
            return str(cand)
    found = shutil.which("angelo-lite")
    if found:
        return found
    raise FileNotFoundError("angelo-lite binary not found; pass angelo_lite_bin or set ANGELO_LITE_BIN")


class CadAssembly:
    """Multi-part CAD assembly compiled to binary GLB 2.0 via native ``angelo-lite cad``."""

    def __init__(self, parts: Sequence[tuple[str, CadSolid, CadMaterial | None]] = ()) -> None:
        self._parts: list[tuple[str, CadSolid, CadMaterial | None]] = list(parts)

    def add(self, name: str, solid: CadSolid, *, material: CadMaterial | None = None) -> "CadAssembly":
        self._parts.append((name, solid, material))
        return self

    def to_spec(self, out_path: str | os.PathLike[str] | None = None) -> dict[str, Any]:
        parts_json = []
        for name, solid, mat in self._parts:
            entry: dict[str, Any] = {"name": name, "tree": solid.to_dict()}
            if mat is not None:
                entry["material"] = mat.to_dict()
            parts_json.append(entry)
        spec: dict[str, Any] = {"parts": parts_json}
        if out_path is not None:
            spec["output"] = str(out_path)
        return spec

    def build_glb(self, out_path: str | os.PathLike[str], *, angelo_lite_bin: str | None = None) -> dict[str, Any]:
        exe = _find_lite_binary(angelo_lite_bin)
        spec = self.to_spec(out_path)
        proc = subprocess.run(
            [exe, "cad", "-", "-o", str(out_path)],
            input=json.dumps(spec),
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        )
        return json.loads(proc.stdout) if proc.stdout.strip() else {"ok": False, "error": proc.stderr}
