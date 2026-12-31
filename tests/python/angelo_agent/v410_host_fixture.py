# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import json
from pathlib import Path
import sys

REPO = Path(__file__).resolve().parents[3]
ADDON_PARENT = REPO / "scripts" / "addons_core"
if str(ADDON_PARENT) not in sys.path:
    sys.path.insert(0, str(ADDON_PARENT))


def _ensure_fake_card_view():
    """Minimal headless card view matching test_native_w3_ui_cards for LTR/RTL height checks."""
    class _V:
        _font = _mono = 0

        def measure(self, text, size, font=None):
            return len(str(text)) * size * 0.5

        def wrap(self, value, width, size, font):
            rows, line = [], ""
            for word in str(value).split():
                candidate = (line + " " + word).strip()
                if line and self.measure(candidate, size) > width:
                    rows.append((line, None))
                    line = word
                else:
                    line = candidate
            return rows + [(line, None)]

    return _V()


class CacheObject(dict):
    """Object ID properties and the generation receipt Blender's attachment step writes."""

    def __init__(self, name, modifiers):
        super().__init__()
        self.name = name
        self.modifiers = modifiers

    def record_attachment(self, *, created):
        from angelo_agent.ipc_pointcache import _PREV_CACHE_PROP
        mod = self.modifiers[0]
        pc = mod.point_cache
        info = Path(pc.filepath).stat()
        self[_PREV_CACHE_PROP] = json.dumps(dict(
            role=mod.type, modifier=mod.name, cache_slot_index=0, attached_name=pc.name,
            attached_filepath=pc.filepath, attached_index=pc.index, attached_start=1, attached_end=1,
            created_modifier=created, directory_identity=[info.st_dev, info.st_ino],
        ))
