# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Curated 84-pose 3D Studio Pose Bank — Standing, Fashion, Anime, Action + unified search API (NO_NUMPY_OK)."""

import random
from types import MappingProxyType

from .pose_bank_data_more import SEATED_AND_MORE_POSES, _pose

POSE_BANK_CATEGORIES = (
    "STANDING",
    "FASHION",
    "ANIME",
    "ACTION",
    "SEATED_CHAIR",
    "SEATED_FLOOR",
    "KNEELING_CROUCH",
    "DANCE_SPORT",
    "LYING_CINEMATIC",
    "DUO",
)

POSE_BANK_CATEGORY_LABELS = MappingProxyType({
    "ALL": "All Categories",
    "STANDING": "Standing & Casual",
    "FASHION": "Fashion & Editorial",
    "ANIME": "Anime & Expressive",
    "ACTION": "Action & Combat",
    "SEATED_CHAIR": "Seated (Chair)",
    "SEATED_FLOOR": "Seated (Floor)",
    "KNEELING_CROUCH": "Kneeling & Crouch",
    "DANCE_SPORT": "Dance & Sport",
    "LYING_CINEMATIC": "Lying & Cinematic",
    "DUO": "Duo (2 Characters)",
})

_CORE_POSES = {
    # =========================================================================
    # STANDING (10 poses) — classical contrapposto, real weight shift, natural hands
    # =========================================================================
    "contrapposto_classic": _pose(
        "Classic Contrapposto", "STANDING",
        ("standing", "contrapposto", "classic", "sculpture", "natural", "idle"),
        "Classical contrapposto stance with weight settled cleanly over the right leg, left hip dropped, counter-tilted ribcage, relaxed bent left knee, and poised gaze.",
        pelvis=(-3, 7, -8), ws=-0.72, spine=(2, -8, 10), head=(1, 4, -2), look_cam=True,
        arm_l=(4, 11, 10, 16, 18, 6, 0), arm_r=(6, 13, 14, 22, 16, 6, 0),
        leg_l=(12, 8, 16, 18, "FLAT", 0), leg_r=(-2, 3, 10, 2, "FLAT", 0),
        hand_l="RELAXED", hand_r="RELAXED",
    ),
    "relaxed_casual": _pose(
        "Relaxed Everyday Stand", "STANDING",
        ("standing", "casual", "everyday", "idle", "natural", "neutral"),
        "Natural relaxed standing posture with subtle weight bias to the left leg, soft elbows, loose fingers, and approachable forward look.",
        pelvis=(-2, -4, 6), ws=0.45, spine=(3, 5, -6), head=(1, -3, 0), look_cam=True,
        arm_l=(5, 10, 8, 15, 14, 4, 0), arm_r=(3, 9, 10, 18, 16, 4, 0),
        leg_l=(-1, 4, 10, 3, "FLAT", 0), leg_r=(8, 7, 14, 11, "FLAT", 0),
        hand_l="RELAXED", hand_r="RELAXED",
    ),
    "hands_on_hips_confident": _pose(
        "Hands on Hips Confident", "STANDING",
        ("standing", "confident", "hips", "hero", "power", "sassy"),
        "Confident stance with both hands planted cleanly on the iliac crest, elbows angled crisply outward-back, lifted chest, and strong weight shift.",
        pelvis=(-4, 6, -10), ws=-0.62, spine=(-4, -7, 12), head=(-2, 3, -2), look_cam=True,
        arm_l=(6, 32, 38, 92, 22, -26, 0), arm_r=(6, 32, 38, 92, 22, -26, 0),
        leg_l=(10, 10, 16, 14, "FLAT", 0), leg_r=(-2, 5, 10, 2, "FLAT", 0),
        hand_l="OPEN", hand_r="OPEN",
        ik={"hand_l": ("HIP_L", (0.025, 0.01, 0.02)), "hand_r": ("HIP_R", (-0.025, 0.01, 0.02))},
        exempt=(("hand_l", "pelvis"), ("hand_r", "pelvis"), ("hand_l", "thigh_l"), ("hand_r", "thigh_r")),
    ),
    "arms_crossed_assertive": _pose(
        "Arms Crossed Assertive", "STANDING",
        ("standing", "arms-crossed", "assertive", "business", "cool", "boss"),
        "Assertive standing pose with arms folded cleanly across the lower ribcage, grounded hip shift, proud shoulders, and steady gaze.",
        pelvis=(-3, -5, 12), ws=0.58, spine=(-2, 6, -10), head=(1, -3, -2), look_cam=True,
        arm_l=(12, 14, 48, 104, 34, 4, 0), arm_r=(8, 14, 52, 102, 34, 4, 0),
        leg_l=(-2, 6, 12, 3, "FLAT", 0), leg_r=(10, 10, 16, 12, "FLAT", 0),
        hand_l="RELAXED", hand_r="RELAXED",
        exempt=(("forearm_l", "forearm_r"), ("hand_l", "arm_r"), ("hand_r", "arm_l"), ("hand_l", "forearm_r"), ("hand_r", "forearm_l"), ("hand_l", "hand_r"), ("forearm_l", "torso"), ("forearm_r", "torso")),
    ),
    "hand_in_pocket_cool": _pose(
        "Hand in Pocket Cool", "STANDING",
        ("standing", "pocket", "cool", "street", "casual", "menswear"),
        "Effortless cool stance with right hand angled into hip pocket, left arm hanging loosely, hip shifted toward stance leg, slight chin tilt.",
        pelvis=(-3, 6, -14), ws=-0.65, spine=(2, -7, 14), head=(1, 4, 0), look_cam=True,
        arm_l=(4, 10, 8, 16, 14, 4, 0), arm_r=(8, 22, 32, 64, 18, -8, 0),
        leg_l=(12, 8, 16, 15, "FLAT", 0), leg_r=(-2, 4, 10, 2, "FLAT", 0),
        hand_l="RELAXED", hand_r="FLAT",
        ik={"hand_r": ("HIP_R", (-0.015, -0.025, -0.04))},
        exempt=(("hand_r", "pelvis"), ("hand_r", "thigh_r")),
    ),
    "over_shoulder_glance": _pose(
        "Over-the-Shoulder Glance", "STANDING",
        ("standing", "look-back", "over-shoulder", "portrait", "editorial", "anime"),
        "Three-quarter turned body looking smoothly back over the right shoulder toward the camera, lifted collarbone, graceful trailing arm.",
        pelvis=(-4, 6, 118), ws=-0.55, spine=(-4, -6, 26), head=(-2, 4, 34),
        arm_l=(10, 14, 16, 24, 16, 6, 0), arm_r=(-8, 14, -8, 18, 10, 8, 0),
        leg_l=(12, 8, 12, 16, "HEEL_LIFT", 14), leg_r=(-2, 4, 10, 2, "FLAT", 0),
        hand_l="RELAXED", hand_r="RELAXED",
    ),
    "shy_inward_stance": _pose(
        "Shy Inward Stance", "STANDING",
        ("standing", "shy", "cute", "anime", "gentle", "innocent"),
        "Gentle shy posture with subtle inward knee/toe alignment, hands clasped softly low in front, slight shoulder tuck and endearing head tilt.",
        pelvis=(3, -3, 8), ws=0.35, spine=(6, 4, -6), head=(6, 9, -2), look_cam=True,
        arm_l=(20, 8, 34, 42, 26, 8, 0), arm_r=(20, 8, 34, 42, 26, 8, 0),
        clav_l=(4, 6), clav_r=(4, 6),
        leg_l=(4, 2, -10, 8, "FLAT", 0), leg_r=(6, 3, -12, 10, "FLAT", 0),
        hand_l="RELAXED", hand_r="RELAXED",
        exempt=(("hand_l", "hand_r"),),
    ),
    "hero_power_stance": _pose(
        "Hero Power Stance", "STANDING",
        ("standing", "hero", "superhero", "strong", "confident", "action"),
        "Iconic superhero power stance with wide planted boots, expanded chest, slightly drawn-back shoulders, firm fists, and resolute upward chin.",
        pelvis=(-3, 0, -6), spine=(-8, 0, 6), head=(-6, 0, 0), look_cam=True,
        arm_l=(6, 20, 12, 26, 18, 2, 0), arm_r=(6, 20, 12, 26, 18, 2, 0),
        clav_l=(2, -6), clav_r=(2, -6),
        leg_l=(4, 14, 14, 6, "FLAT", 0), leg_r=(-2, 14, 14, 4, "FLAT", 0),
        hand_l="FIST", hand_r="FIST",
    ),
    "leaning_wall_relaxed": _pose(
        "Wall Lean Relaxed", "STANDING",
        ("standing", "lean", "wall", "cool", "street", "casual"),
        "Relaxed cool wall-lean silhouette with upper back tilted softly against an imaginary wall, one ankle braced casually forward, hands tucked relaxed.",
        support="WALL_LEAN", pelvis=(-10, 4, -14), ws=-0.45, spine=(-10, -5, 12), head=(10, 4, 2), look_cam=True,
        arm_l=(14, 16, 26, 62, 22, 6, 0), arm_r=(6, 14, 14, 34, 16, 4, 0),
        leg_l=(24, 8, 18, 34, "HEEL_LIFT", 18), leg_r=(14, 5, 10, 12, "FLAT", 0),
        hand_l="RELAXED", hand_r="RELAXED",
        ik={"hand_l": ("HIP_L", (0.015, -0.02, -0.03))},
        exempt=(("hand_l", "pelvis"), ("hand_l", "thigh_l")),
    ),
    "thinking_chin_rest": _pose(
        "Thinking Chin Rest", "STANDING",
        ("standing", "thinking", "chin", "ponder", "smart", "business"),
        "Thoughtful standing pose with left forearm folded across ribs supporting the right elbow while right fingertips rest gently beneath the chin.",
        pelvis=(-2, -5, 10), ws=0.52, spine=(4, 5, -8), head=(4, -6, 0), look_cam=True,
        arm_l=(24, 10, 48, 92, 32, 6, 0), arm_r=(52, 14, 28, 130, -18, -10, 0),
        leg_l=(-2, 5, 10, 3, "FLAT", 0), leg_r=(10, 8, 14, 14, "FLAT", 0),
        hand_l="OPEN", hand_r="PINCH",
        ik={"hand_r": ("CHIN", (-0.01, -0.02, -0.02))},
        exempt=(("hand_r", "head"), ("forearm_r", "head"), ("forearm_l", "torso"), ("hand_l", "arm_r")),
    ),

    # =========================================================================
    # FASHION (10 poses) — runway S-curves, editorial arms, dramatic weight lines
    # =========================================================================
    "runway_walk_stride": _pose(
        "Runway Catwalk Stride", "FASHION",
        ("fashion", "runway", "walk", "model", "catwalk", "stride"),
        "High-fashion runway catwalk mid-stride with crisp crossover step, pronounced contrapposto hip sway, lifted sternum, and effortless trailing arms.",
        pelvis=(-5, 10, -16), ws=-0.32, spine=(-4, -10, 18), head=(-2, 3, -2), look_cam=True,
        arm_l=(16, 11, 8, 16, 16, 8, 0), arm_r=(-22, 12, 4, 12, 14, 10, 0),
        leg_l=(26, -6, 10, 10, "FLAT", 0), leg_r=(-20, -2, 8, 20, "HEEL_LIFT", 26),
        hand_l="RELAXED", hand_r="RELAXED",
    ),
    "editorial_s_curve": _pose(
        "Editorial High-Fashion S-Curve", "FASHION",
        ("fashion", "editorial", "s-curve", "glamour", "contrapposto", "model"),
        "Dramatic high-fashion S-curve silhouette: bold hip push left, opposite ribcage counter-tilt, elegant raised wrist near hip, elongated neck.",
        pelvis=(-6, -11, 18), ws=0.82, spine=(-6, 13, -18), head=(0, -6, 2), look_cam=True,
        arm_l=(10, 30, 36, 88, 24, -22, 0), arm_r=(14, 18, -14, 24, -16, 18, 0),
        leg_l=(-2, 3, 12, 2, "FLAT", 0), leg_r=(18, 10, 22, 24, "HEEL_LIFT", 24),
        hand_l="OPEN", hand_r="OPEN",
        ik={"hand_l": ("HIP_L", (0.025, 0.01, 0.02))},
        exempt=(("hand_l", "pelvis"), ("hand_l", "thigh_l")),
    ),
    "hand_behind_head_glam": _pose(
        "Hand Behind Head Glamour", "FASHION",
        ("fashion", "glamour", "hair", "arm-up", "editorial", "portrait"),
        "Editorial glamour pose lifting right hand smoothly behind the crown to open the torso line while left hand rests poised on the hip.",
        pelvis=(-5, 9, -14), ws=-0.72, spine=(-6, -10, 16), head=(-2, 6, -4), look_cam=True,
        arm_l=(8, 30, 36, 88, 24, -24, 0), arm_r=(78, 78, -56, 122, -26, 10, 0),
        leg_l=(14, 10, 20, 20, "HEEL_LIFT", 20), leg_r=(-2, 3, 10, 2, "FLAT", 0),
        hand_l="OPEN", hand_r="OPEN",
        ik={"hand_l": ("HIP_L", (0.025, 0.01, 0.02)), "hand_r": ("BACK_HEAD", (-0.06, 0.05, 0.04))},
        exempt=(("hand_l", "pelvis"), ("hand_l", "thigh_l"), ("hand_r", "head")),
    ),
    "collar_adjust_editorial": _pose(
        "Collarbone Touch Editorial", "FASHION",
        ("fashion", "editorial", "portrait", "collar", "elegant", "clothing"),
        "Refined studio lookbook pose with left fingertips poised near the collarbone/lapel, crisp 3/4 torso turn, and calm model gaze.",
        pelvis=(-3, 6, 22), ws=-0.55, spine=(-2, -7, -14), head=(0, 5, -6), look_cam=True,
        arm_l=(58, 18, 42, 126, -24, -8, 0), arm_r=(6, 14, 12, 22, 14, 6, 0),
        leg_l=(12, 8, 16, 16, "FLAT", 0), leg_r=(-2, 4, 12, 2, "FLAT", 0),
        hand_l="PINCH", hand_r="RELAXED",
        ik={"hand_l": ("COLLAR_L", (0.02, -0.05, -0.02))},
        exempt=(("hand_l", "torso"),),
    ),
    "coat_drape_turn": _pose(
        "Coat Showcase 3/4 Turn", "FASHION",
        ("fashion", "coat", "jacket", "lookbook", "turn", "clothing"),
        "Dynamic outerwear lookbook 3/4 turn with one shoulder led forward, subtle lapel-grip hand, and sweeping silhouette.",
        pelvis=(-4, -6, -34), ws=0.52, spine=(-2, 7, 24), head=(0, -4, 8), look_cam=True,
        arm_l=(26, 20, 32, 78, 18, -8, 0), arm_r=(-14, 18, -10, 24, 14, 10, 0),
        leg_l=(-4, 6, 12, 4, "FLAT", 0), leg_r=(18, 8, 16, 18, "HEEL_LIFT", 16),
        hand_l="PINCH", hand_r="RELAXED",
    ),
    "hip_pop_turnback": _pose(
        "Hip-Pop Profile Turnback", "FASHION",
        ("fashion", "glamour", "hip-pop", "turnback", "profile", "s-curve"),
        "Striking near-profile look-back pose with pronounced S-curve hip pop, arched back, hand grazing outer thigh, and captivating shoulder-over glance.",
        pelvis=(-10, 8, -76), ws=-0.62, spine=(-10, -8, 36), head=(0, 5, 36),
        arm_l=(12, 14, 18, 30, 18, 8, 0), arm_r=(8, 18, 22, 42, 24, 10, 0),
        leg_l=(16, 6, 12, 24, "TIPTOE", 30), leg_r=(-4, 4, 8, 3, "FLAT", 0),
        hand_l="RELAXED", hand_r="OPEN",
        ik={"hand_r": ("THIGH_R", (-0.115, -0.02, 0.04))},
        exempt=(("hand_r", "thigh_r"),),
    ),
    "minimal_high_fashion": _pose(
        "Sculptural Minimal Fashion", "FASHION",
        ("fashion", "minimal", "avant-garde", "sculptural", "editorial"),
        "Avant-garde sculptural fashion stance with crisp geometric angular arms, elongated torso lean, narrow stance, and cool detached gaze.",
        pelvis=(-6, -8, 16), ws=0.68, spine=(-6, 11, -14), head=(-4, -7, 0), look_cam=True,
        arm_l=(64, 46, 18, 104, 38, 22, 0), arm_r=(-10, 26, -18, 14, 10, 14, 0),
        leg_l=(-2, 2, 14, 2, "FLAT", 0), leg_r=(14, -4, 18, 18, "FLAT", 0),
        hand_l="BLADE", hand_r="OPEN",
    ),
    "tiptoe_elongated": _pose(
        "Tiptoe Elongated Poise", "FASHION",
        ("fashion", "tiptoe", "heels", "elongated", "graceful", "glamour"),
        "Elongated tiptoe balance pose extending the silhouette vertically, gently arched back, delicate floating wrists, and poised gaze.",
        pelvis=(-6, 6, -10), ws=-0.55, spine=(-8, -7, 12), head=(-2, 5, -2), look_cam=True,
        arm_l=(12, 22, -14, 32, -18, 18, 0), arm_r=(18, 24, 16, 48, 20, 14, 0),
        leg_l=(14, 6, 18, 18, "TIPTOE", 38), leg_r=(-2, 4, 14, 4, "TIPTOE", 36),
        hand_l="OPEN", hand_r="OPEN",
    ),
    "lean_forward_allure": _pose(
        "Forward Hinge Hands on Thighs", "FASHION",
        ("fashion", "glamour", "lean-forward", "allure", "portrait", "editorial"),
        "Expressive slight forward hinge toward camera with arched back, both palms resting lightly on upper thighs, and direct magnetic gaze.",
        pelvis=(18, 4, -8), ws=-0.45, spine=(10, -5, 8), head=(-24, 5, 0), look_cam=True,
        arm_l=(28, 14, 20, 26, 36, -18, 0), arm_r=(28, 14, 20, 26, 36, -18, 0),
        leg_l=(16, 8, 12, 24, "FLAT", 0), leg_r=(6, 6, 10, 10, "FLAT", 0),
        hand_l="OPEN", hand_r="OPEN",
        ik={"hand_l": ("THIGH_L", (0.04, -0.08, 0.05)), "hand_r": ("THIGH_R", (-0.04, -0.08, 0.05))},
        exempt=(("hand_l", "thigh_l"), ("hand_r", "thigh_r")),
    ),
    "skirt_hold_sway": _pose(
        "Skirt Hem Sway", "FASHION",
        ("fashion", "skirt", "dress", "sway", "cute", "anime", "clothing"),
        "Playful fashion sway with fingers delicately pinched outward at hip-thigh level to showcase a skirt or coat hem, joyful tilt.",
        pelvis=(-4, -8, 12), ws=0.62, spine=(-4, 9, -12), head=(0, -8, 2), look_cam=True,
        arm_l=(12, 26, -8, 34, -12, 12, 0), arm_r=(14, 28, -8, 38, -12, 12, 0),
        leg_l=(-2, 5, 14, 4, "FLAT", 0), leg_r=(14, 12, 20, 22, "HEEL_LIFT", 22),
        hand_l="PINCH", hand_r="PINCH",
    ),

    # =========================================================================
    # ANIME (10 poses) — expressive silhouettes, iconic V-signs, dynamic energy
    # =========================================================================
    "anime_peace_wink": _pose(
        "Anime Peace Sign & Hip Pop", "ANIME",
        ("anime", "peace", "victory", "cute", "idol", "wink", "v-sign"),
        "Vibrant anime V-sign pose: right hand raised cheerfully near cheek flashing a Victory sign, left hand on hip, playful hip pop and lifted heel.",
        pelvis=(-4, -9, 14), ws=0.68, spine=(-4, 10, -14), head=(2, -11, 2), look_cam=True,
        arm_l=(8, 30, 36, 90, 22, -24, 0), arm_r=(62, 34, -26, 126, -48, -8, 0),
        leg_l=(-2, 5, 12, 4, "FLAT", 0), leg_r=(16, 12, -10, 28, "TIPTOE", 32),
        hand_l="OPEN", hand_r="VICTORY",
        ik={"hand_l": ("HIP_L", (0.025, 0.01, 0.02)), "hand_r": ("CHEEK_R", (-0.08, -0.06, 0.01))},
        exempt=(("hand_l", "pelvis"), ("hand_l", "thigh_l"), ("hand_r", "head")),
    ),
    "magical_girl_twirl": _pose(
        "Magical Girl Twirl", "ANIME",
        ("anime", "magical-girl", "idol", "twirl", "cute", "dynamic"),
        "Sparkling magical-girl balance pose: lifted tucked knee, right hand raised high casting magic, sweeping balance arm, exuberant arched spine.",
        pelvis=(-8, 8, -16), ws=-0.70, spine=(-12, -10, 18), head=(-4, 10, -2), look_cam=True,
        arm_l=(16, 62, -22, 38, -28, -12, 0), arm_r=(126, 36, -24, 34, -30, -14, 0),
        leg_l=(64, 24, 22, 100, "POINTED", 42), leg_r=(2, 4, 14, 6, "FLAT", 0),
        hand_l="OPEN", hand_r="POINT",
    ),
    "idol_stage_point": _pose(
        "Idol Stage Star Point", "ANIME",
        ("anime", "idol", "point", "stage", "pop", "energetic"),
        "Upbeat concert idol pose pointing confidently straight toward the viewer with the right hand, left hand propped on hip, dynamic step.",
        pelvis=(-4, 8, -18), ws=-0.58, spine=(-6, -8, 22), head=(-2, 8, -4), look_cam=True,
        arm_l=(8, 30, 36, 90, 22, -24, 0), arm_r=(88, 12, 4, 14, 36, -6, 0),
        leg_l=(16, 12, 18, 20, "HEEL_LIFT", 20), leg_r=(-4, 6, 10, 4, "FLAT", 0),
        hand_l="OPEN", hand_r="POINT",
        ik={"hand_l": ("HIP_L", (0.025, 0.01, 0.02))},
        exempt=(("hand_l", "pelvis"), ("hand_l", "thigh_l")),
    ),
    "katana_ready_stance": _pose(
        "Katana Ready Stance", "ANIME",
        ("anime", "katana", "sword", "samurai", "combat", "action"),
        "Sharp anime swordsman ready stance: low grounded feet, coiled torso, both fists aligned along an imaginary katana grip at ready angle.",
        pelvis=(10, -2, -28), ws=-0.15, spine=(10, 2, 24), head=(-6, -2, 6), look_cam=True,
        arm_l=(46, 16, 36, 86, 14, -10, 0), arm_r=(54, 18, 32, 76, 18, -12, 0),
        leg_l=(26, 18, 18, 36, "FLAT", 0), leg_r=(-14, 16, 22, 22, "FLAT", 0),
        hand_l="CUP_GRIP", hand_r="CUP_GRIP",
    ),
    "shonen_power_charge": _pose(
        "Shonen Power Charge", "ANIME",
        ("anime", "shonen", "power-up", "charge", "rage", "action"),
        "Explosive shonen power-up crouch: wide braced legs, clenched fists pulled tightly beside ribs, proud arched chest, fierce tilted head.",
        pelvis=(14, 0, -6), spine=(-14, 0, 6), head=(-16, 0, 0),
        arm_l=(-18, 34, 16, 108, -32, 8, 0), arm_r=(-18, 34, 16, 108, -32, 8, 0),
        clav_l=(8, -10), clav_r=(8, -10),
        leg_l=(36, 22, 20, 48, "FLAT", 0), leg_r=(32, 22, 20, 44, "FLAT", 0),
        hand_l="FIST", hand_r="FIST",
    ),
    "airborne_hero_leap": _pose(
        "Airborne Hero Leap", "ANIME",
        ("anime", "jump", "leap", "airborne", "action", "hero"),
        "Dynamic mid-air anime leap: left knee tucked high, right leg trailing gracefully back, opposite arm thrust forward in soaring momentum.",
        support="AIRBORNE", air_z=0.48, pelvis=(12, -6, -18), spine=(10, 6, 24), head=(-14, -4, -6), look_cam=True,
        arm_l=(-28, 36, 10, 74, 12, 0, 0), arm_r=(108, 22, -12, 34, 18, -8, 0),
        leg_l=(88, 12, 10, 106, "POINTED", 34), leg_r=(-34, 10, 12, 54, "POINTED", 42),
        hand_l="OPEN", hand_r="FIST",
    ),
    "cool_coat_sweep": _pose(
        "Cool Rival Coat Sweep", "ANIME",
        ("anime", "cool", "rival", "dark", "coat", "cinematic"),
        "Brooding anime rival silhouette: deep 3/4 turn, chin dipped with sharp upward stare, one arm swept dramatically back, front hand poised low.",
        pelvis=(-2, 6, -38), ws=-0.52, spine=(4, -6, 26), head=(8, 4, 14),
        arm_l=(-28, 32, -16, 22, 18, 10, 0), arm_r=(24, 14, 18, 36, -12, -6, 0),
        leg_l=(-10, 10, 14, 8, "FLAT", 0), leg_r=(16, 10, 12, 16, "FLAT", 0),
        hand_l="OPEN", hand_r="CLAW",
    ),
    "heart_hands_cute": _pose(
        "Cute Chest Heart Gesture", "ANIME",
        ("anime", "cute", "heart", "idol", "kawaii", "portrait"),
        "Sweet anime pose with both hands lifted neatly near the upper chest forming a symmetrical heart-like gesture, soft knee bend, cute head tilt.",
        pelvis=(-3, 6, -8), ws=-0.55, spine=(4, -6, 8), head=(2, 10, -2), look_cam=True,
        arm_l=(44, 24, 48, 118, 22, 18, 0), arm_r=(44, 24, 48, 118, 22, 18, 0),
        leg_l=(12, 8, -8, 18, "HEEL_LIFT", 18), leg_r=(-2, 4, 6, 4, "FLAT", 0),
        hand_l="PINCH", hand_r="PINCH",
        ik={"hand_l": ("CHEST_CENTER", (0.055, -0.15, 0.04)), "hand_r": ("CHEST_CENTER", (-0.055, -0.15, 0.04))},
        exempt=(("hand_l", "hand_r"), ("forearm_l", "hand_r"), ("hand_l", "forearm_r")),
    ),
    "landing_three_point": _pose(
        "Three-Point Superhero Landing", "ANIME",
        ("anime", "superhero", "landing", "crouch", "action", "iconic"),
        "Iconic three-point superhero landing: deep crouched stance, right fist planted firmly on the ground, left arm swept high-back for drama, fierce upward stare.",
        support="KNEELING", pelvis=(34, -4, -18), spine=(24, 4, 22), head=(-46, 0, -4), look_cam=True,
        arm_l=(-36, 48, -14, 28, 20, 0, 0), arm_r=(66, 12, 10, 12, 34, 0, 0),
        leg_l=(104, 16, 18, 112, "FLAT", 0), leg_r=(4, 12, 8, 104, "KNEEL_TOES", 42),
        hand_l="OPEN", hand_r="FIST",
        ik={"hand_r": ("FLOOR_FRONT", (-0.18, -0.26, 0.04))},
    ),
    "dramatic_point_sky": _pose(
        "Heroic Point to the Sky", "ANIME",
        ("anime", "hero", "point", "sky", "victory", "dramatic"),
        "Triumphant anime declaration pose thrusting the right index finger high diagonally skyward, wide athletic base, strong chest arch.",
        pelvis=(-4, -6, 16), ws=0.45, spine=(-12, 8, -16), head=(-12, -6, 4), look_cam=True,
        arm_l=(-10, 24, 12, 58, 16, 0, 0), arm_r=(136, 26, -16, 12, 18, -6, 0),
        leg_l=(-6, 14, 14, 6, "FLAT", 0), leg_r=(16, 16, 18, 20, "FLAT", 0),
        hand_l="FIST", hand_r="POINT",
    ),

    # =========================================================================
    # ACTION (10 poses) — biomechanically grounded combat, sprint & athleticism
    # =========================================================================
    "sprint_mid_stride": _pose(
        "Explosive Sprint Mid-Stride", "ACTION",
        ("action", "sprint", "run", "running", "sport", "athletic"),
        "Explosive sprinter mid-stride leaning forward into momentum, high front knee drive, opposite 90-degree arm pump, extended rear push-off.",
        pelvis=(16, -4, -14), spine=(14, 4, 22), head=(-22, 0, -6), look_cam=True,
        arm_l=(-38, 12, 6, 94, 10, 0, 0), arm_r=(62, 10, 14, 96, 10, 0, 0),
        leg_l=(68, 4, 4, 72, "HEEL_LIFT", 22), leg_r=(-34, 4, 4, 48, "TIPTOE", 44),
        hand_l="BLADE", hand_r="BLADE",
    ),
    "boxing_guard": _pose(
        "Boxing Orthodox Guard", "ACTION",
        ("action", "boxing", "fight", "guard", "combat", "martial-arts"),
        "Tight orthodox boxing stance: chin tucked behind lead shoulder, fists guarding cheeks/jaw, elbows protecting ribs, springy staggered feet.",
        pelvis=(6, -2, -32), ws=0.1, spine=(10, 2, 16), head=(8, -6, 16),
        arm_l=(68, 16, 28, 118, 14, 0, 0), arm_r=(54, 14, 34, 132, 12, 0, 0),
        clav_l=(10, 12), clav_r=(6, 6),
        leg_l=(20, 12, 10, 26, "FLAT", 0), leg_r=(-14, 12, 18, 22, "HEEL_LIFT", 22),
        hand_l="FIST", hand_r="FIST",
        ik={"hand_r": ("CHEEK_R", (-0.06, -0.08, -0.04))},
        exempt=(("hand_r", "head"),),
    ),
    "high_roundhouse_kick": _pose(
        "High Roundhouse Kick", "ACTION",
        ("action", "kick", "martial-arts", "combat", "fight", "dynamic"),
        "Balanced martial-arts high kick: pivoted left base leg, counter-leaning torso, right leg whipped cleanly high to the side, tight guard fists.",
        pelvis=(-6, 26, 48), ws=0.75, spine=(4, 14, -28), head=(-2, -16, -22),
        arm_l=(36, 28, 24, 106, 16, 0, 0), arm_r=(24, 34, 20, 96, 16, 0, 0),
        leg_l=(4, 6, 36, 10, "FLAT", 0), leg_r=(52, 68, 34, 12, "POINTED", 42),
        hand_l="FIST", hand_r="FIST",
    ),
    "archer_full_draw": _pose(
        "Archer Full Bow Draw", "ACTION",
        ("action", "archer", "bow", "fantasy", "combat", "aim"),
        "Crisp full-draw archery pose: sideways planted stance, straight left bow arm extended dead level, right drawing hand anchored near cheek, focused gaze.",
        pelvis=(0, 0, -76), spine=(-2, 0, -8), head=(0, 0, 82),
        arm_l=(6, 88, 0, 4, 20, 0, 0), arm_r=(14, 82, 24, 134, -18, 4, 0),
        leg_l=(4, 14, 12, 6, "FLAT", 0), leg_r=(4, 14, 12, 6, "FLAT", 0),
        hand_l="CUP_GRIP", hand_r="PINCH",
        ik={"hand_r": ("CHEEK_R", (-0.075, -0.06, -0.02))},
        exempt=(("hand_r", "head"), ("forearm_r", "head")),
    ),
    "parkour_vault_reach": _pose(
        "Parkour Vault Leap", "ACTION",
        ("action", "parkour", "vault", "jump", "athletic", "urban"),
        "Mid-vault parkour pose clearing an obstacle sideways, left palm pushing downward off vault plane, knees tucked dynamically across.",
        support="AIRBORNE", air_z=0.42, pelvis=(22, -22, 20), spine=(14, 12, -16), head=(-18, 10, -4), look_cam=True,
        arm_l=(46, 38, -14, 14, 48, -56, 0), arm_r=(-18, 52, -12, 58, 16, 0, 0),
        leg_l=(86, 18, 12, 114, "RELAXED", 18), leg_r=(62, 16, 10, 96, "POINTED", 28),
        hand_l="FLAT", hand_r="OPEN",
    ),
    "shield_brace_defend": _pose(
        "Shield Brace Defense", "ACTION",
        ("action", "shield", "defend", "knight", "combat", "guard"),
        "Heavy braced defensive stance: low grounded legs, lead left forearm angled across torso as a shield guard, rear right fist cocked to counter.",
        pelvis=(14, -4, -26), ws=0.15, spine=(14, 4, 16), head=(-14, -4, 10), look_cam=True,
        arm_l=(64, 20, 44, 96, 18, 0, 0), arm_r=(-22, 26, 12, 74, 16, 0, 0),
        leg_l=(38, 16, 16, 48, "FLAT", 0), leg_r=(-22, 14, 22, 18, "FLAT", 0),
        hand_l="FIST", hand_r="FIST",
    ),
    "sword_overhead_slash": _pose(
        "Overhead Two-Handed Slash", "ACTION",
        ("action", "sword", "slash", "attack", "fantasy", "combat"),
        "Powerful overhead two-handed weapon wind-up: arched chest, both hands raised high together above head, wide charging step.",
        pelvis=(-6, -4, 18), ws=-0.1, spine=(-18, 4, -20), head=(-4, -2, 6), look_cam=True,
        arm_l=(140, 14, 28, 60, 20, -10, 0), arm_r=(150, 14, 26, 54, 20, -10, 0),
        leg_l=(32, 14, 14, 38, "FLAT", 0), leg_r=(-24, 12, 18, 14, "HEEL_LIFT", 22),
        hand_l="CUP_GRIP", hand_r="CUP_GRIP",
        exempt=(("hand_l", "hand_r"),),
    ),
    "lunge_thrust_forward": _pose(
        "Forward Lunge Thrust", "ACTION",
        ("action", "lunge", "thrust", "fencing", "combat", "spear"),
        "Deep athletic forward lunge with straight driving rear leg, extended right thrusting arm, counter-balanced trailing left arm.",
        pelvis=(14, -4, -36), ws=0.1, spine=(12, 2, 28), head=(-12, 0, 10), look_cam=True,
        arm_l=(-36, 42, -16, 26, 12, -10, 0), arm_r=(86, 12, 4, 8, 22, 0, 0),
        leg_l=(56, 14, 12, 68, "FLAT", 0), leg_r=(-34, 12, 24, 10, "FLAT", 0),
        hand_l="OPEN", hand_r="FIST",
    ),
    "dodge_duck_weave": _pose(
        "Evasive Duck & Weave", "ACTION",
        ("action", "dodge", "evade", "boxing", "combat", "dynamic"),
        "Low agile evasive slip dipping torso diagonally right with coiled knees, tight protective hands, eyes locked ahead.",
        pelvis=(20, -10, -16), ws=-0.42, spine=(22, -14, 24), head=(-24, 12, -6), look_cam=True,
        arm_l=(52, 22, 18, 118, 18, 0, 0), arm_r=(44, 22, 20, 122, 18, 0, 0),
        leg_l=(46, 18, 14, 58, "FLAT", 0), leg_r=(54, 18, 16, 68, "FLAT", 0),
        hand_l="FIST", hand_r="FIST",
    ),
    "victory_fist_pump": _pose(
        "Victory Fist Pump", "ACTION",
        ("action", "victory", "celebrate", "happy", "sport", "win"),
        "Triumphant celebration pose punching right fist skyward, open ecstatic chest, opposite fist pulled energetically at hip.",
        pelvis=(-4, -6, 12), ws=0.42, spine=(-12, 6, -12), head=(-14, -6, 2), look_cam=True,
        arm_l=(-14, 26, 12, 92, -14, 0, 0), arm_r=(142, 24, -14, 22, 12, 0, 0),
        leg_l=(-6, 12, 14, 6, "FLAT", 0), leg_r=(16, 14, 16, 20, "FLAT", 0),
        hand_l="FIST", hand_r="FIST",
    ),
}

STARTER_POSE_BANK = MappingProxyType({**_CORE_POSES, **SEATED_AND_MORE_POSES})
STARTER_POSE_IDS = tuple(STARTER_POSE_BANK.keys())


def get_starter_pose(pose_id):
    """Look up a starter pose spec by exact ID (case-insensitive) or return None."""
    if not pose_id:
        return None
    key = str(pose_id).strip().lower()
    return STARTER_POSE_BANK.get(key)


def search_starter_poses(query="", *, category="", tags=(), duo_only=False, single_only=False, limit=25, random_seed=None):
    """Search, filter, or randomly sample built-in 3D starter poses (pure Python, NO_NUMPY_OK)."""
    cat_u = str(category or "").strip().upper()
    if cat_u == "ALL":
        cat_u = ""
    q_tokens = [tok for tok in str(query or "").strip().lower().replace("-", " ").replace("_", " ").split() if tok]
    req_tags = {str(t).strip().lower() for t in (tags or ()) if str(t).strip()}

    scored = []
    for pid, spec in STARTER_POSE_BANK.items():
        if cat_u and spec["category"] != cat_u:
            continue
        if duo_only and not spec["is_duo"]:
            continue
        if single_only and spec["is_duo"]:
            continue
        pose_tags = {t.lower() for t in spec["tags"]}
        if req_tags and not (req_tags <= pose_tags):
            continue
        score = 0
        if q_tokens:
            hay_id = pid.replace("_", " ")
            hay_title = spec["title"].lower()
            hay_tags = " ".join(spec["tags"]).lower().replace("-", " ")
            hay_prompt = spec["prompt"].lower()
            hay_cat = spec["category"].lower().replace("_", " ")
            matched_all = True
            for tok in q_tokens:
                if tok in hay_id or tok in hay_title:
                    score += 6
                elif tok in hay_tags or tok in hay_cat:
                    score += 4
                elif tok in hay_prompt:
                    score += 2
                else:
                    matched_all = False
                    break
            if not matched_all:
                continue
        scored.append((score, pid, spec))

    if random_seed is not None:
        rng = random.Random(int(random_seed))
        rng.shuffle(scored)
    elif q_tokens:
        scored.sort(key=lambda item: (-item[0], item[1]))

    lim = max(1, min(len(STARTER_POSE_BANK), int(limit))) if limit else len(scored)
    return [
        {
            "pose_id": pid,
            "title": spec["title"],
            "category": spec["category"],
            "tags": list(spec["tags"]),
            "support_mode": spec["support"],
            "is_duo": bool(spec["is_duo"]),
            "prompt_description": spec["prompt"],
        }
        for _sc, pid, spec in scored[:lim]
    ]


def category_counts():
    """Return {category: count} across all built-in starter poses."""
    counts = {c: 0 for c in POSE_BANK_CATEGORIES}
    for spec in STARTER_POSE_BANK.values():
        counts[spec["category"]] = counts.get(spec["category"], 0) + 1
    return counts


def starter_pose_choices(category="ALL"):
    """Return ((pose_id, title), ...) choices for UI cards."""
    cat_u = str(category or "ALL").strip().upper()
    out = []
    for pid, spec in STARTER_POSE_BANK.items():
        if cat_u in ("", "ALL") or spec["category"] == cat_u:
            out.append((pid, spec["title"]))
    return tuple(out)
