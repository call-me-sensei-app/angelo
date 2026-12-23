# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The words of the Motion from Words card (motion_card), marked for translation and translated at display time."""

from .ui_text import n_

TITLE = n_("Motion from Words")
SUBTITLE = n_("Describe what your character does, step by step. Angelo makes the motion on this computer and puts it "
              "on your rig as a new action.")
CHECKING = n_("Checking this computer…")

# Who can run it (motion_capability codes).
CANT_RUN = n_("This computer can't run Motion from Words")
CANT_RUN_WHY = n_("Motion from Words runs locally on this computer, so nothing leaves it.")
MISSING = {
    "platform": n_("It needs Apple Silicon (macOS 14+) or 64-bit Windows/Linux."),
    "nvidia_gpu": n_("No NVIDIA graphics card was found (an RTX 20-series or newer, with its driver installed)."),
    "gpu_too_old": n_("{gpu} is too old: it needs an RTX 20-series or newer card."),
    "vram": n_("The graphics card has {have} GB of memory; it needs {need} GB."),
    "driver": n_("The NVIDIA driver is version {have}; update it to {need} or newer."),
    "ram": n_("This computer has {have} GB of memory; it needs {need} GB."),
    "disk": n_("There are {have} GB free on this disk; the download needs {need} GB."),
    "check_failed": n_("Angelo couldn't check this computer ({error}). Close this and try again."),
    "no_folder": n_("Angelo has no folder to keep the models in: its user folder couldn't be found."),
}

# Set up (download).
SETUP = n_("Set up Motion from Words")
SETUP_WHY = n_("A one-time download of {size} from Angelo's servers. The models run on this computer's graphics "
               "card; your scenes and words never leave it.")
ACCEPT = n_("I accept the {licence}")
READ = n_("Read")
NOT_READY = n_("The models aren't available to download yet. Try again after the next update.")
DOWNLOAD, CANCEL, STOP, CLOSE = n_("Download"), n_("Cancel"), n_("Stop"), n_("Close")
DOWNLOADING = n_("Downloading the motion models")
DOWNLOADING_WHY = n_("{done} of {total}. You can keep working; Stop keeps what has arrived for next time.")
INSTALLING = {"python": n_("Preparing the motion engine…"), "packages": n_("Installing the motion engine…"),
              "unpacking": n_("Unpacking the motion engine…"), "kimodo": n_("Finishing the motion engine…"),
              "verifying": n_("Checking the motion engine…")}
INSTALLING_COUNT = n_("{done} of {total} packages. You can keep working; Stop keeps what has arrived for next time.")
DOWNLOAD_FAILED = n_("The download stopped")
DOWNLOAD_FAILED_WHY = {
    "offline": n_("This computer seems to be offline. Check the connection and try again."),
    "disk_space": n_("The disk is full. Free some space and try again."),
    "digest": n_("A file didn't match what Angelo expected, so it was removed. Try again."),
    "busy": n_("Another Angelo window is downloading these models. Wait for it to finish, then open this again."),
    "packages_failed": n_("The motion engine's packages couldn't be installed. Check the connection and try again; "
                          "what has arrived is kept."),
    "verify_failed": n_("The motion engine didn't start after installing. Try again; Angelo's log has the details."),
    "ca_bundle": n_("The trusted certificates your organization's policy adds couldn't be read, so the motion engine "
                    "wasn't installed. Ask your IT team to check that certificate file, then try again."),
}
DOWNLOAD_FAILED_OTHER = n_("Something went wrong ({code}). Try again; what has arrived is kept.")
TRY_AGAIN = n_("Try Again")
REMOVE = n_("Remove Models…")
REMOVE_TITLE = n_("Remove the motion models?")
REMOVE_WHY = n_("This frees {size} on this disk: the models and the motion engine. You can download them again here.")
REMOVE_CONFIRM = n_("Remove")
REMOVE_BUSY = n_("A motion is being made or the models are downloading. Remove them once that's finished.")
REMOVING = n_("Removing the motion models…")

# Compose.
CHARACTER = n_("Character")
NO_CHARACTER = n_("Select your character's rig (an armature) in the scene, then open Motion from Words again.")
NOT_HUMANOID = n_("{name} doesn't look like a humanoid rig: Angelo couldn't find its hips and legs.")
STEPS = n_("What happens")
FIRST_PLACEHOLDER = n_("A person walks forward slowly")
NEXT_PLACEHOLDER = n_("Then: waves with the right hand")
ADD_STEP, REMOVE_STEP = n_("Add a Step"), n_("Remove")
SECONDS = n_("{count} s")
TIP = n_("Describe the body's movement in plain words; the model doesn't see your scene.")
WHERE = n_("Where it goes")
FREE, ALONG, TO = n_("Its Own Way"), n_("Along {curve}"), n_("To {object}")
WHERE_WHY_TO = n_("The first step ends at {object}.")
WHERE_NEEDS = n_("Select a curve to follow, or an object to walk to, with the character.")
KEEP_POSES = n_("Keep My Key Poses ({count})")
KEEP_POSES_WHY = n_("The motion passes through your character's own pose at each of its keys from frame {first} to "
                    "{last}.")
KEEP_POSES_SOME = n_("Angelo keeps {kept} of your {count} key poses, spread over the motion.")
KEEP_POSES_NONE = n_("Key your character's pose at frames {first} to {last}, and Angelo can keep it there.")
ROOT_MOTION = n_("Root motion")
ROOT_LABELS = {"KEEP": n_("Moves"), "IN_PLACE": n_("In Place"), "ROOT": n_("On the Root Bone")}
GENERATE = n_("Make the Motion")
TOO_LONG = n_("At most {seconds} seconds in one go.")

# Running, done, failed.
RUNNING = n_("Making the motion")
RUNNING_WHY = n_("For {character}. The first time takes longer while the model loads.")
APPLYING = n_("Putting it on {character}")
APPLYING_WHY = n_("You can keep working. Stop puts {character} back as it was.")
DONE = n_("Your character moves")
DONE_WHY = n_("{action} is now {character}'s action; the one it had is kept.")
CHECK_FEET = n_("Feet stay planted")
CHECK_FEET_BAD = n_("A foot slides {cm} cm")
CHECK_GROUND = n_("Feet on the ground")
CHECK_GROUND_BAD = n_("A foot goes {cm} cm into the ground")
CHECK_FLOAT_BAD = n_("A foot floats {cm} cm above the ground")
CHECK_PATH = n_("Follows the path")
CHECK_PATH_BAD = n_("Strays {cm} cm from the path on average")
CHECK_REACH = n_("Arrives at {object}")
CHECK_REACH_BAD = n_("Stops {cm} cm from {object}")
AGAIN = n_("Make Another")
SEED_LABEL = n_("Seed: {seed}")
SEED_RANDOM = n_("Random Seed")
STEP_DEC = n_("−0.5 s")
STEP_INC = n_("+0.5 s")
POSE_ENDPOINTS_BTN = n_("Pose Start / End…")
POSING_TITLE = n_("Pose your character")
POSING_WHY = n_("Orbit and pose {name} freely in the 3D view, then capture Start and End poses.")
BACK_TO_MOTION = n_("Back to Motion")
START_CAPTURED = n_("Start pose ready")
END_CAPTURED = n_("End pose ready")
CAPTURE_START_POSE = n_("Capture Start Pose")
CLEAR_START_POSE = n_("Clear Start")
CAPTURE_END_POSE = n_("Capture End Pose")
CLEAR_END_POSE = n_("Clear End")
CAPTURE_POSE_HINT = n_("Capture live poses straight from the viewport — no keyframes needed.")
PREVIEW_MANNEQUIN = n_("Preview on SOMA Mannequin")
MANNEQUIN_SHORT = n_("Preview Mannequin")
APPLY_TO_CHAR = n_("Apply to {name}")
APPLIED_TO_CHAR = n_("Applied motion to {name}.")
NEXT_CHAR = n_("Next Character")
ADD_CHAR_TO_APPLY = n_("Add or select a local humanoid character in this scene to transfer the preview motion.")
PLAY_TAKE = n_("Play Take")
STOP_PLAY = n_("Stop Playback")
COMPARE_PREV = n_("Compare Previous")
SHOW_NEW_TAKE = n_("Show New Take")
TAKE_NEW = n_("New Take")
TAKE_PREV = n_("Previous")
LOCAL_ACTIVE_BADGE = n_("Running locally on this computer ({backend}).")
LOCAL_SETUP_TITLE = n_("Set up Motion from Words (Local)")
LOCAL_SETUP_WHY = n_("Runs locally using {backend} (about {size}). Accept the model licences and import a verified bundle folder.")
LOCAL_FOLDER_HINT = n_("Target folder: {folder}")
LOCAL_BUNDLE_PLACEHOLDER = n_("Paste path to your verified local bundle folder…")
LOCAL_IMPORTING = n_("Verifying SHA-256 digests and importing bundle…")
OPEN_MOTION_FOLDER = n_("Open Motion Folder")
CHECK_AGAIN = n_("Check Again")
IMPORT_LOCAL_BUNDLE = n_("Import Bundle Folder")
LOCAL_ERR_MANIFEST = n_("This folder is missing a valid manifest.json with SHA-256 digests.")
LOCAL_ERR_DIGEST = n_("A file in this folder failed SHA-256 verification. Check the bundle and try again.")
LOCAL_ERR_BANNED = n_("This folder contains a non-commercial model checkpoint that Angelo cannot import.")
LOCAL_ERR_BINARY = n_("This folder is missing a runnable local motion engine binary.")
LOCAL_ERR_FILES = n_("This folder is missing required GGUF model or tokenizer files.")
LOCAL_ERR_SYMLINK = n_("This folder contains symbolic links outside the bundle and was refused for safety.")
LOCAL_ERR_LICENCE = n_("Accept every required licence above before importing.")
LOCAL_ERR_BUSY = n_("Another setup or import is already running. Wait for it to finish and try again.")
LOCAL_ERR_FOLDER = n_("Choose an existing bundle folder path first.")
LOCAL_ERR_OTHER = n_("Could not import bundle: {detail}")
GGML_ACTIVE_HINT = n_("Running locally on this computer.")
GGML_AVAILABLE_HINT = n_("Local motion generation is supported on this computer (about 5.6 GB).")
FAILED = n_("The motion wasn't made")
ERRORS = {   # The job's error code (job_motion), as the person reads it: what happened and what to do.
    "no_cuda": n_("The graphics card wasn't available to the motion model. Update the NVIDIA driver, restart Angelo "
                  "and try again."),
    "out_of_memory": n_("The graphics card ran out of memory. Close other programs that use it, or make a shorter "
                        "motion, and try again."),
    "worker_exited": n_("The motion model stopped unexpectedly. Try again; if it happens again, Angelo's log has the "
                        "details."),
    "timeout": n_("The motion model took too long and was stopped. Try a shorter motion."),
    "disk_full": n_("The disk is full. Free some space and try again."),
    "apply_failed": n_("The motion couldn't be put on your character, so nothing was changed. Angelo's log has the "
                       "details."),
    "start": n_("The motion model couldn't start on this computer. Try again; Angelo's log has the details."),
    "poses": n_("Your character's key poses couldn't be read. Check its keys inside the motion, or turn off Keep My "
                "Key Poses."),
}
ERRORS_OTHER = n_("Something went wrong ({code}). Try again; Angelo's log has the details.")
