# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Build-accuracy test ``oneshot-acc-classroom`` (held-out set): its request, checks and ground truth are in
``oneshot_accuracy`` (``oneshot_minis`` rules: one message, the factory scene kept, no still)."""

import oneshot_accuracy as accuracy
import oneshot_minis as minis
from oneshot_accuracy import CAMERAS, LIMITS
from oneshot_minis import FINAL_STILL, FINAL_VIEW, FRAME, GROUND_TRUTH, SUBJECT  # noqa: F401

ID = "oneshot_acc_classroom"
TITLE, PROMPT, CHECKS = accuracy.request("acc-classroom")
TURNS = minis.turn(TITLE, PROMPT, CHECKS)


def build_turn(bpy, turn_id):
    if turn_id != "brief":
        raise KeyError(turn_id)
    accuracy.build("acc-classroom", bpy)


def build(bpy, upto=None):
    build_turn(bpy, "brief")
