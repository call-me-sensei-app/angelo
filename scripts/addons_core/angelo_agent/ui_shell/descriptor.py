# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Declarative StudioDescriptor, Effect policy, and v5.0.0 UiHost protocol (pure Python, NO_NUMPY_OK)."""

from dataclasses import dataclass
from enum import Enum
from typing import Protocol, runtime_checkable


class Effect(str, Enum):
    """Explicit side-effect class required on every registered studio or tool.

    Registration never implicitly grants safety: only ``READ`` and ``SCENE``
    operators are eligible for custom shelves and radial pie menus.
    """

    READ = "READ"
    SCENE = "SCENE"
    FILE = "FILE"
    NETWORK = "NETWORK"
    PROCESS = "PROCESS"
    CONSENT = "CONSENT"


SAFE_SHELF_EFFECTS = frozenset({Effect.READ, Effect.SCENE})

VALID_DOCKS = frozenset({"ALL", "LOOKDEV", "VFX", "MOTION", "PHYSICS", "CHARACTER", "PIPELINE"})
VALID_GROUPS = frozenset({"", "model", "rig", "render_tools", "inspect", "video_tools"})
VALID_UI_MODES = ("angelo_studio", "blender_classic")


@dataclass(frozen=True, slots=True)
class StudioTab:
    """One consolidated tab inside a host studio (keeps zero net-new floating cards)."""

    id: str
    label: str
    summary: str = ""
    legacy_operators: tuple[str, ...] = ()
    actions: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class StudioDescriptor:
    """Single declarative source of truth for a studio across Blender Classic and v5.0.0 Angelo Studio UI.

    Every field is pure Python and JSON-serializable through ``to_manifest_dict()``.
    There is intentionally no platform field: every declared studio and helper must
    work across macOS, Windows, and Linux.
    """

    id: str
    label: str
    summary: str
    operator: str
    card_kind: str
    dock: str
    group: str
    intent: str
    glyph: str
    order: int
    effect: Effect
    keywords: tuple[str, ...] = ()
    dcc_aliases: tuple[tuple[str, str], ...] = ()
    actions: tuple[str, ...] = ()
    tabs: tuple[StudioTab, ...] = ()
    catalog_query: str = ""
    shelf_ops: tuple[str, ...] = ()
    host_studio: str = ""
    target_tab: str = ""
    legacy_aliases: tuple[str, ...] = ()
    native_helpers: tuple[str, ...] = ()
    feature_id: str = ""
    profiles: tuple[str, ...] = ()

    def __post_init__(self):
        if not self.id or not isinstance(self.id, str):
            raise ValueError("StudioDescriptor.id must be a non-empty string")
        if not isinstance(self.effect, Effect):
            raise ValueError(f"StudioDescriptor {self.id!r} must declare an explicit Effect enum value")
        if self.dock not in VALID_DOCKS:
            raise ValueError(f"StudioDescriptor {self.id!r} has invalid dock {self.dock!r}")
        if self.group not in VALID_GROUPS:
            raise ValueError(f"StudioDescriptor {self.id!r} has invalid group {self.group!r}")
        if bool(self.host_studio) != bool(self.target_tab):
            raise ValueError(
                f"StudioDescriptor {self.id!r} must set both host_studio and target_tab together"
            )

    @property
    def is_extension(self) -> bool:
        """True when this descriptor extends an existing host studio tab (zero new floating card)."""
        return bool(self.host_studio)

    def all_keywords_text(self) -> str:
        """Flatten keywords and cross-DCC aliases into a single lowercase search string."""
        parts = [str(k) for k in self.keywords if k]
        for dcc, term in self.dcc_aliases:
            if dcc:
                parts.append(str(dcc))
            if term:
                parts.append(str(term))
        return " ".join(parts).strip()

    def to_manifest_dict(self) -> dict:
        """Pure JSON-serializable descriptor for v5.0.0's native Studio UI shell."""
        return {
            "id": self.id,
            "feature_id": self.feature_id or self.id,
            "label": self.label,
            "summary": self.summary,
            "operator": self.operator,
            "card_kind": self.card_kind,
            "dock": self.dock,
            "group": self.group,
            "intent": self.intent,
            "glyph": self.glyph,
            "order": self.order,
            "effect": self.effect.value,
            "keywords": list(self.keywords),
            "dcc_aliases": [{"dcc": d, "term": t} for d, t in self.dcc_aliases],
            "actions": list(self.actions),
            "tabs": [
                {
                    "id": tab.id,
                    "label": tab.label,
                    "summary": tab.summary,
                    "legacy_operators": list(tab.legacy_operators),
                    "actions": list(tab.actions),
                }
                for tab in self.tabs
            ],
            "catalog_query": self.catalog_query,
            "host_studio": self.host_studio,
            "target_tab": self.target_tab,
            "legacy_aliases": list(self.legacy_aliases),
            "native_helpers": list(self.native_helpers),
            "profiles": list(self.profiles),
        }


@runtime_checkable
class UiHost(Protocol):
    """Rendering boundary separating declarative ``card_kit.Plan`` from Blender vs v5.0.0 native UI."""

    @property
    def mode_name(self) -> str:
        """Active UI shell mode: ``'blender_classic'`` or ``'angelo_studio'``."""
        ...

    def render_plan(self, studio_id: str, plan: object) -> None:
        """Render a declarative ``card_kit.Plan`` into the active UI surface."""
        ...

    def request_redraw(self, studio_id: str = "") -> None:
        """Request an asynchronous redraw of affected regions."""
        ...
