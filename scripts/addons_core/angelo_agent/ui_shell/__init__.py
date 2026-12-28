# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Angelo v4.0.0 UI Shell & v5.0.0 Dual-UI Seam (declarative registry, projections, state bus, receipts)."""

from .descriptor import Effect, SAFE_SHELF_EFFECTS, StudioDescriptor, StudioTab, UiHost, VALID_DOCKS, VALID_UI_MODES
from .navigation import FEATURE_INTENT_MAP, GROUP_INTENTS, MODEL_INTENTS, RIG_INTENTS, organize_group_page_rows
from .receipts import RECEIPT_VERSION, make_error_receipt, make_success_receipt
from .state_bus import BusEvent, EVENT_KINDS, StateBus, SubscriptionToken, default_bus

__all__ = (
    "BusEvent",
    "EVENT_KINDS",
    "Effect",
    "FEATURE_INTENT_MAP",
    "GROUP_INTENTS",
    "MODEL_INTENTS",
    "RECEIPT_VERSION",
    "RIG_INTENTS",
    "SAFE_SHELF_EFFECTS",
    "StateBus",
    "StudioDescriptor",
    "StudioTab",
    "SubscriptionToken",
    "UiHost",
    "VALID_DOCKS",
    "VALID_UI_MODES",
    "default_bus",
    "make_error_receipt",
    "make_success_receipt",
    "organize_group_page_rows",
)
