# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Face Expressions in the interface (doc/angelo/face_expressions.rst): registration and the chat bar's + menu rows
in the Rig group. Face Expressions opens the card (``face_rig_card``) that walks the steps; Face Controls and Face
Capture run their operators on the selected face directly; Live Face Capture opens the card at its Live part, where
the person opens the port (``face_rig_live``). Every operator is also in F3.
"""

import bpy

from . import (face_rig_card as card, face_rig_confirm as confirm, face_rig_controls as controls,
               face_rig_live as live, face_rig_ops as ops)
from .ui_text import n_

FEATURE_IDS = ("face_expressions", "face_controls", "face_capture", "face_live")
CLASSES = (*ops.CLASSES, *confirm.CLASSES, *controls.CLASSES, *live.CLASSES, *card.CLASSES)


def register():
    from . import chat_destinations
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    for feature in (   # The chat bar's + menu: rows of its Rig group.
            chat_destinations.Feature(
                "face_expressions", n_("Face Expressions"), n_("52 standard expression shape keys fitted to a face"),
                glyph="face_expressions", order=50, operator="angelo.face_card", owner="face_rig_ui", opens="card"),
            chat_destinations.Feature(
                "face_controls", n_("Face Controls"), n_("A board of controls that drive a face's expressions"),
                glyph="face_controls", order=51, operator="angelo.face_controls", owner="face_rig_ui", opens="done"),
            chat_destinations.Feature(
                "face_capture", n_("Face Capture"), n_("Key a recorded face-tracking take onto a face's expressions"),
                glyph="face_capture", order=52, operator="angelo.face_capture", owner="face_rig_ui", opens="files"),
            chat_destinations.Feature(
                "face_live", n_("Live Face Capture"), n_("Drive a face from a phone's face tracking, and record it"),
                glyph="face_live", order=53, operator="angelo.face_card", owner="face_rig_ui", opens="card")):
        chat_destinations.register(feature)
    live.register()
    controls.register()


def unregister():
    from . import chat_destinations
    controls.unregister()
    live.unregister()
    for feature_id in FEATURE_IDS:
        chat_destinations.unregister(feature_id)
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
