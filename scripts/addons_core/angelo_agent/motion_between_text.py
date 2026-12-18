# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The words of the In-between card (motion_between_card): the Motion from Words card's (motion_text), with its own
where they differ. Marked for translation, translated at display time."""

from .motion_text import *  # noqa: F401,F403  Shared words (download, licences, checks, buttons).
from .motion_text import MISSING as _MISSING
from .ui_text import n_

TITLE = n_("Fill an In-between")
SUBTITLE = n_("Angelo makes the motion from your character's pose at one frame to its pose at a later one, on this "
              "computer, and puts it between them in its animation.")
CANT_RUN = n_("This computer can't make in-betweens")
CANT_RUN_WHY = n_("They're made on this computer's processor, so nothing leaves it.")
MISSING = dict(_MISSING, **{
    "platform": n_("It needs an x86-64 Windows or Linux computer, or a Mac with Apple silicon."),
    "macos": n_("It needs macOS {need} or later; this Mac has macOS {have}."),
})

SETUP = n_("Set up in-betweens")
SETUP_WHY = n_("A one-time download of {size} from Angelo's servers. The model runs on this computer's processor; "
               "your scenes never leave it.")
DOWNLOADING = n_("Downloading the in-between model")

NO_CHARACTER = n_("Select your character's rig (an armature) in the scene, then open In-between again.")
FROM, TO = n_("From frame"), n_("To frame")
EARLIER, LATER = n_("One Frame Earlier"), n_("One Frame Later")
AROUND = n_("Use the Keys Around the Playhead")
SPAN = n_("{seconds} s between the two poses")
SPAN_BAD = n_("The poses are {seconds} s apart; an in-between spans {low} to {high} s. Move a frame.")
NO_ACTION = n_("{name} has no animation yet: key its pose at both frames, then open In-between again.")
TIP = n_("Angelo also reads the motion just before the first frame and just after the last, so the fill carries "
         "on smoothly. Keys outside the two frames never change.")
GENERATE = n_("Fill the In-between")

RUNNING = n_("Making the in-between")
RUNNING_WHY = n_("For {character}, between frames {first} and {last}.")
DONE = n_("The in-between is in")
DONE_WHY = n_("{action} is now {character}'s action, with the motion between frames {first} and {last} filled; the "
              "one it had is kept.")
CHECK_ENDS = n_("Meets your poses at both frames")
CHECK_ENDS_BAD = n_("Misses a pose by {cm} cm")
REMOVE_TITLE = n_("Remove the in-between model?")
REMOVING = n_("Removing the in-between model…")
AGAIN = n_("Try Another")
REROLL = n_("Reroll Gap")
EDIT_GAP = n_("Edit Gap…")
LOCKED = n_("Keep the poses at frames {first} and {last}. Only the motion between them changes.")
STALE_GAP = n_("The active take changed. Select the gap again in Pose Connector.")
FAILED = n_("The in-between wasn't made")
