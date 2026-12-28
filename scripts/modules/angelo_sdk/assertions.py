# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Declarative 3D unit-test assertion helpers for ``SceneProgram.post(assertions=[...])`` and ``angelo test``."""

from __future__ import annotations

from typing import Any, Sequence


class Assert:
    """Factory for declarative 3D scene assertion specs."""

    @staticmethod
    def watertight(target: str | None = None, *, weld_dist: float = 1e-5) -> dict[str, Any]:
        d: dict[str, Any] = {"kind": "watertight", "weld_dist": float(weld_dist)}
        if target is not None:
            d["target"] = target
        return d

    @staticmethod
    def manifold(target: str | None = None, *, weld_dist: float = 1e-5) -> dict[str, Any]:
        d: dict[str, Any] = {"kind": "manifold", "weld_dist": float(weld_dist)}
        if target is not None:
            d["target"] = target
        return d

    @staticmethod
    def grounded(target: str | None = None, *, z: float = 0.0, tol: float = 1e-3) -> dict[str, Any]:
        d: dict[str, Any] = {"kind": "grounded", "z": float(z), "tol": float(tol)}
        if target is not None:
            d["target"] = target
        return d

    @staticmethod
    def no_interpenetration(target_a: str, target_b: str, *, max_overlap_tris: int = 0) -> dict[str, Any]:
        return {"kind": "no_interpenetration", "target_a": target_a, "target_b": target_b,
                "max_overlap_tris": int(max_overlap_tris)}

    @staticmethod
    def bbox_within(
        target: str | None = None,
        *,
        dims: Sequence[float] | None = None,
        min_pt: Sequence[float] | None = None,
        max_pt: Sequence[float] | None = None,
        tol: float = 1e-2,
    ) -> dict[str, Any]:
        d: dict[str, Any] = {"kind": "bbox_within", "tol": float(tol)}
        if target is not None:
            d["target"] = target
        if dims is not None:
            d["dims"] = [float(x) for x in dims]
        if min_pt is not None:
            d["min"] = [float(x) for x in min_pt]
        if max_pt is not None:
            d["max"] = [float(x) for x in max_pt]
        return d

    @staticmethod
    def tri_budget(max_tris: int, *, target: str | None = None) -> dict[str, Any]:
        d: dict[str, Any] = {"kind": "tri_budget", "max_tris": int(max_tris)}
        if target is not None:
            d["target"] = target
        return d

    @staticmethod
    def uv_overlap(target: str | None = None, *, max_oob_loops: int = 0) -> dict[str, Any]:
        d: dict[str, Any] = {"kind": "uv_overlap", "max_oob_loops": int(max_oob_loops)}
        if target is not None:
            d["target"] = target
        return d

    @staticmethod
    def all_materials_bound(target: str | None = None) -> dict[str, Any]:
        d: dict[str, Any] = {"kind": "all_materials_bound"}
        if target is not None:
            d["target"] = target
        return d

    @staticmethod
    def ssim_vs_golden(image: str, reference: str, *, min_ssim: float = 0.98) -> dict[str, Any]:
        return {"kind": "ssim_vs_golden", "image": image, "reference": reference, "min_ssim": float(min_ssim)}
