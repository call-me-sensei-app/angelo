# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Every card ``card_host`` shows, built for host tests: one factory per ``kit.BaseCard`` subclass in the add-on, each
from the same fixtures as that card's own host test (``test_native_card_rtl_corner`` refuses a card class without
one, so a new card joins every generated check). ``built(key)`` is a context manager that yields the card; its layout
runs inside it, with whatever the factory set up (the patches its own test uses, ``notices_fakes``' stand-in Blender
for a module that imports ``bpy``).

Nothing here opens a window, a file, a network connection or a provider: every action is a no-op.
"""

import contextlib
import importlib
import sys
import types
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from suite_isolation import next_session_uid

HERE = Path(__file__).resolve().parent
ADDON = HERE.parents[2] / "scripts/addons_core/angelo_agent"


def card_classes():
    """``{(module, class)}`` of every card class in the add-on: a ``kit.BaseCard`` or ``NoticeCard`` subclass, directly
    or through another card class (``motion_between_card.BetweenCard(MotionCard)``), at any depth of its module (a
    card class defined inside the function that shows it: ``safe_start_notice``'s, the add-on server's)."""
    import ast
    classes = {}   # name -> [(module, base names)]
    for path in sorted(ADDON.glob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.ClassDef):
                bases = {ast.unparse(base).split(".")[-1] for base in node.bases}
                classes.setdefault(node.name, []).append((path.stem, bases))
    cards, roots = set(), {"BaseCard", "NoticeCard"}
    changed = True
    while changed:
        changed = False
        for name, defined in classes.items():
            for module, bases in defined:
                if (module, name) not in cards and bases & (roots | {n for _m, n in cards}):
                    cards.add((module, name))
                    changed = True
    return cards


def _noop(*_args, **_kwargs):
    return None


def _blender(stack, name):
    """``angelo_agent.<name>`` imported afresh on ``notices_fakes``' stand-in Blender for the rest of ``stack``."""
    import angelo_agent
    from notices_fakes import Notices
    before = {key: value for key, value in vars(angelo_agent).items() if isinstance(value, types.ModuleType)}

    def unbind():   # After the stand-in is gone: no module imported on it stays bound on the package.
        for key, value in list(vars(angelo_agent).items()):
            if isinstance(value, types.ModuleType) and before.get(key) is not value:
                if key in before:
                    setattr(angelo_agent, key, before[key])
                else:
                    delattr(angelo_agent, key)
    stack.callback(unbind)
    bpy = stack.enter_context(Notices()).bpy
    for name_, stand_in in (("props", lambda attribute: _noop), ("types", lambda attribute: type(attribute, (), {}))):
        module = sys.modules.get("bpy." + name_)   # Any property or type the module declares beyond the stand-ins.
        if module is not None and "__getattr__" not in vars(module):
            module.__getattr__ = stand_in
    bpy.app.build_commit_date, bpy.app.build_hash = b"2026-11-27", b"0123456789ab"
    saved, attribute = sys.modules.pop("angelo_agent." + name, None), getattr(angelo_agent, name, None)

    def restore():
        sys.modules.pop("angelo_agent." + name, None)
        if saved is not None:
            sys.modules["angelo_agent." + name] = saved
        if attribute is not None:
            setattr(angelo_agent, name, attribute)
    stack.callback(restore)
    return importlib.import_module("angelo_agent." + name)


def _fixtures(stack, module, *names):
    """``names`` from another card's host test. What importing it built by hand into sys.modules (a module without a
    spec: a render engine's stand-in) leaves with ``stack``, and the test module too, so its own file later imports
    it afresh with its own (run_host_tests fails a test whose stand-ins outlive it). Real modules it imported stay."""
    before = dict(sys.modules)
    found = importlib.import_module(module)
    added = [key for key, value in sys.modules.items() if before.get(key) is not value
             and (key == module or getattr(value, "__spec__", None) is None)]

    def forget():
        for key in added:
            if key in before:
                sys.modules[key] = before[key]
            else:
                sys.modules.pop(key, None)
    stack.callback(forget)
    return tuple(getattr(found, name) for name in names)


def _patch(stack, target, name, value):
    stack.enter_context(mock.patch.object(target, name, value))


def _about(stack):
    about_card = _blender(stack, "about_card")
    _patch(stack, about_card, "banner_ready", lambda: None)
    return about_card.AboutCard()


def _ai_render(stack):
    DREAM, scene = _fixtures(stack, "test_native_render_engines", "DREAM", "scene")
    ai_render_card = _blender(stack, "ai_render_card")   # It imports bpy: never the host's (no _bpy outside Blender).
    _patch(stack, ai_render_card.ai_render, "shown_scope", lambda entry: None)
    return ai_render_card.AiRenderCard(scene(), [DREAM], {"style": "ink", "connection": "", "model": ""})


def _bevel_edit(stack):
    bevel_edit_card, = _fixtures(stack, "test_native_card_shelf", "bevel_edit_card")
    return bevel_edit_card()


def _bake_maps(stack):
    bake_maps_card = _blender(stack, "bake_maps_card")
    bpy = sys.modules["bpy"]   # The output folder in its subtitle is named from the object (bake_maps_spec).
    if not hasattr(bpy, "path"):
        _patch_attr(stack, bpy, "path", SimpleNamespace(clean_name=lambda name: name))
    if not hasattr(bpy.data, "objects"):   # Its objects, meshes with UVs (the card checks they have one).
        _patch_attr(stack, bpy.data, "objects", Blocks(mesh(name) for name in ("Body", "Body_low")))
    if not hasattr(bpy.context, "scene"):
        bake = SimpleNamespace(use_cage=False, cage_object=None, cage_extrusion=0.0, max_ray_distance=0.0)
        _patch_attr(stack, bpy.context, "scene", SimpleNamespace(render=SimpleNamespace(bake=bake)))
    if not hasattr(bpy.context, "view_layer"):
        _patch_attr(stack, bpy.context, "view_layer", SimpleNamespace(depsgraph=SimpleNamespace()))
    return bake_maps_card.BakeMapsCard(["Body", "Body_low"], "Body_low")


class Blocks(dict):
    """A ``bpy.data`` collection stand-in: ``get`` and ``[]`` by name, and iterating gives the blocks (the card
    holds them by ``session_uid``: card_identity)."""

    def __init__(self, blocks=()):
        super().__init__((block.name, block) for block in blocks)

    def __iter__(self):
        return iter(list(self.values()))


_IDENTITY = ((1.0, 0.0, 0.0, 0.0), (0.0, 1.0, 0.0, 0.0), (0.0, 0.0, 1.0, 0.0), (0.0, 0.0, 0.0, 1.0))


def mesh(name):
    """A mesh object stand-in with a UV map and its own session id."""
    made = SimpleNamespace(name=name, type='MESH', data=SimpleNamespace(uv_layers=["UVMap"]), matrix_world=_IDENTITY)
    made.evaluated_get = lambda _depsgraph: made
    made.session_uid = next_session_uid()
    return made


def _patch_attr(stack, target, name, value):
    """``target.name = value`` for the rest of ``stack`` (an attribute the stand-in lacks)."""
    setattr(target, name, value)
    stack.callback(lambda: delattr(target, name) if hasattr(target, name) else None)


def _chat_hint(stack):
    from angelo_agent import chat_hint
    return chat_hint.ChatHint("manual", lambda: "docked", lambda: ("Ctrl", "Option", "N"))


def _crash(stack):
    import tempfile
    make_flow, = _fixtures(stack, "test_native_notice_cards", "make_flow")
    from angelo_agent import crash_card
    actions = SimpleNamespace(saved=0, problems=[], copied=[], finished_calls=0, stopped=0,
                              save=_noop, problem=_noop, copy=_noop, finished=_noop, stop=_noop)
    folder = tempfile.TemporaryDirectory()
    stack.callback(folder.cleanup)
    return crash_card.CrashCard(make_flow(folder.name), actions)


def _opengl(stack):
    return _blender(stack, "crash_ui")._OpenGLNotice(
        "alert", "Angelo restarted with OpenGL", "The graphics driver stopped.", [("opengl", "Restart", "primary")])


def _engine_export(stack):
    from angelo_agent.engine_export_card import EngineExportCard
    report = {"target": "UNITY", "verified": True, "verdict": "warnings",
              "preflight": {"findings": [{"code": "leaf_bones", "severity": "info", "subject": "Rig"}]},
              "readback": {"findings": [{"code": "reimport_take_slot", "severity": "warn", "subject": "Camera"}]}}
    return EngineExportCard(report, "scene.fbx", "/exports")


def _engine_status(stack):
    """Starting, as a newly enabled engine is: its vendor's service never asked here. Its state otherwise follows a
    background check and the clock, so two layouts of one card could show different states (and heights)."""
    engine_status = _blender(stack, "engine_status")   # It imports bpy.
    stack.enter_context(mock.patch.object(engine_status, "service_answers", lambda module, *a, **k: None))
    return engine_status.EngineStatusCard("vray_blender", "V-Ray")


def _suggestion(stack):
    return _blender(stack, "engine_suggest_ui").SuggestionCard("unreal")


def _look(stack):
    from angelo_agent import look_card
    return look_card.LookCard("Camera")


def _photo_drop(stack):
    facts, = _fixtures(stack, "test_native_photo_drop", "facts")
    from angelo_agent.photo_drop_card import PhotoDropCard
    return PhotoDropCard(facts(), (300, 200), _noop, area=1)


def _failures(stack):
    from angelo_agent import safe_start_notice as notice
    rows = [("addon_%d" % i, "Add-on %d" % i, "RuntimeError: %d" % i) for i in range(5)]
    return notice.FailuresCard(rows, 3, _noop)


def _face(stack):   # No face chosen: the card says so (its states need Blender: test_blender_face_rig_gui).
    if "mathutils" not in sys.modules:   # Its Blender data layer names Matrix and Vector; laying out uses neither.
        stub = types.ModuleType("mathutils")
        stub.Matrix = stub.Vector = object
        stack.enter_context(mock.patch.dict(sys.modules, {"mathutils": stub}))
    face_rig_card = _blender(stack, "face_rig_card")
    return face_rig_card.FaceCard(None, [])


def _import(stack):
    from angelo_agent import settings_import as si, settings_import_card as card
    return card.ImportCard("import", si.BLENDER, "5.2", "/home/someone/.config/blender/5.2", _noop)


def _setup(stack):
    Recorder, = _fixtures(stack, "test_native_first_launch_cards", "Recorder")
    from angelo_agent import setup_card
    return setup_card.SetupCard(Recorder(None, None), _noop)


def _skeleton(stack):
    """With a real report (an A-posed rig with extra controls, test_native_engine_skeleton's): its findings fill the
    card's scrolling section, whose notices and details are controls inside a clipped box."""
    facts, humanoid = _fixtures(stack, "test_native_engine_skeleton", "facts", "humanoid")
    from angelo_agent import skeleton_check, skeleton_report_card

    def runner(scene, name, target, fmt):
        return skeleton_check.check(facts(humanoid(pose="A", controls=2).rig(), armature=name), target, fmt)
    return skeleton_report_card.SkeletonReportCard("Hero", lambda: object(), "UNITY", runner=runner)


def _start(stack):
    from angelo_agent import start_card
    return start_card.StartCard(["/s/Bridge.blend", "/s/Ring.blend", "/s/Tree.blend"], _noop)


def _library(stack):
    ops = _blender(stack, "studio_library_ops")
    _patch(stack, ops.space, "size", lambda directory: 3 * 1024 * 1024)
    _patch(stack, ops, "_directory", lambda: "/lib")
    _patch(stack, ops, "links_from_library", lambda: False)
    return ops.LibraryCard("models", 77)


def _tension(stack):
    FakeSource, = _fixtures(stack, "test_native_tension_map", "FakeSource")
    from angelo_agent import tension_map_card
    return tension_map_card.TensionCard(FakeSource())


def _update(stack):
    offer, = _fixtures(stack, "test_native_notice_cards", "offer")
    from angelo_agent import update_card
    return update_card.UpdateCard(offer(), "1.0.0", _noop)


def _notice(stack):
    from angelo_agent import update_card
    return update_card.NoticeCard("alert", "Could not check for updates", "Angelo could not reach the update server.",
                                  (("retry", "Try again", "primary"),))


def _save(stack):
    update_restart = _blender(stack, "update_restart")
    return update_restart.SaveCard("castle.blend", 2, _noop)


def _uv_checker(stack):
    settings, = _fixtures(stack, "test_native_uv_checker", "settings")
    from angelo_agent import uv_checker_card
    _patch(stack, uv_checker_card.UVCheckerCard, "settings", property(lambda card: settings()))
    _patch(stack, uv_checker_card, "_redraw_views", _noop)
    return uv_checker_card.UVCheckerCard(1, ["UVMap", "Lightmap"])


def _whatsnew(stack):
    from angelo_agent import release_notes, whatsnew_card
    return whatsnew_card.WhatsNewCard(release_notes.for_version("1.0.0"), _noop, _noop)


def _learn(stack):
    learn_ui = _blender(stack, "learn_ui")
    _patch(stack, learn_ui, "teaching", lambda chat_id: False)
    _patch(stack, learn_ui, "more_rows", lambda chat_id: [])
    return learn_ui.LearnCard("chat-1")


def _region_render(stack):
    return _blender(stack, "render_region_card").RegionRenderCard("applied")


def _review(stack):
    review_card = _blender(stack, "review_card")
    descriptor = {"arguments": {"name": "Tower", "floors": 12}, "changes": {"object_count_before": 3,
                  "object_count_after": 5}, "checks": [{"name": "watertight", "status": "passed"}]}
    return review_card.ReviewAcceptCard(descriptor, False, _noop)


def _request(stack):
    engine_link_ui = _blender(stack, "engine_link_ui")
    asset = SimpleNamespace(project="/p/Game", engine="UNITY", kind=".blend", editable="/p/Game/Hero.blend",
                            name="Hero", working="/p/Game/Hero.blend")
    return engine_link_ui.RequestCard({"project_name": "Game", "asset": asset, "live": True})


def _endpoint(stack):
    endpoint_sheet = _blender(stack, "endpoint_sheet")
    _patch(stack, endpoint_sheet.endpoint_ui, "key_slot", lambda endpoint_id: None)
    card = endpoint_sheet.EndpointSheet("missing")
    _patch(stack, card, "_endpoint", lambda: None)
    return card


def _personal_endpoint(stack):
    """The add sheet at its tallest: a search found more models than it lists, one ticked, with a notice under them."""
    module = _blender(stack, "personal_endpoint_sheet")
    card = module.PersonalEndpointSheet()
    card.address.text = "http://192.168.1.20:11434"
    card.found = ["model-%02d:%db" % (i, 3 + i) for i in range(module.MAX_SHOWN + 3)]
    card.chosen = card.found[:1]
    card.status = ("warn", "The server answered slowly.", "Its first answer took longer than usual.")
    return card


def _connection(stack):
    return _blender(stack, "providers_sheet").ConnectionSheet()


def _decals(stack):
    """The Decals card for a crate carrying three decals, with no thumbnails (they are drawn from decal_art in
    Blender): its pick page, Place and the bake row."""
    from angelo_agent import decal_card
    _patch(stack, decal_card, "SESSION", {"folded": None})
    return decal_card.DecalCard("Crate", 3, False, _noop, _noop, _noop, thumbnails=None, has_surface=True,
                                cancel_bake=_noop)


def _motion(stack):
    """The Motion from Words card in its setup state (each licence, Read, the size; the In-between card is the same
    class with its own pack): no machine check runs (its worker thread is stood in) and no motion folder is read."""
    motion_card = _blender(stack, "motion_card")
    from angelo_agent import motion_install
    _patch(stack, motion_card, "threading", SimpleNamespace(Thread=lambda *a, **k: SimpleNamespace(start=_noop)))
    _patch(stack, motion_install, "root", lambda: None)
    card = motion_card.MotionCard(None, ("free", ""))
    card.phase = "setup"
    return card


def _pixel_art(stack):
    """The result card (an object card: its texture an item, folding by card_fold), as test_native_pixel_art_card
    makes it; the compose card's own controls are pinned there."""
    from angelo_agent import pixel_art_card
    receipt = {"object": "Crate", "size": [64, 64], "colours_used": 12, "density_px_per_m": {"mean": 31.8},
               "palette": ["#%02x%02x%02x" % (i, i, i) for i in range(0, 240, 15)]}
    actions = SimpleNamespace(run=lambda spec: dict(receipt), paint=_noop, export=_noop,
                              painter=lambda receipt: (lambda rect, alpha: None))
    card = pixel_art_card.PixelArtCard("Crate", ["Rock"], actions, spec={"start_painting": False})
    card.act("make", None, SimpleNamespace(redraw=_noop, close=_noop))
    return card


def _scatter(stack):
    from angelo_agent import scatter_card
    return scatter_card.ScatterCard("Terrain", ["Terrain", "Rock"])


def _sky(stack):
    import datetime
    from angelo_agent import sky_card
    _patch(stack, sky_card, "SESSION", {"folded": None})   # No fold choice from another test.
    return sky_card.SkyCard(today=datetime.date(2026, 6, 21))


def _lights(stack):
    rows, worlds = _fixtures(stack, "test_native_light_sky_cards", "ROWS", "WORLDS")
    from angelo_agent import light_card
    _patch(stack, light_card, "SESSION", {"folded": None})
    card = light_card.LightCard([dict(row) for row in rows], worlds)
    card.picked = rows[0]["name"]   # A light's controls under the list: the card at its tallest.
    return card


def _light_place(stack):
    from angelo_agent import light_place_card
    return light_place_card.PlaceCard("Highlight")


def _captured(stack, show):
    """The card ``show()`` asks ``card_host`` for (a card class defined inside the function that shows it)."""
    import angelo_agent
    asked = []
    host = types.ModuleType("angelo_agent.card_host")   # A stand-in: the real host draws with gpu.
    host.request, host.pump = asked.append, _noop
    stack.enter_context(mock.patch.dict(sys.modules, {"angelo_agent.card_host": host}))
    stack.enter_context(mock.patch.object(angelo_agent, "card_host", host, create=True))
    show()
    return asked[-1]


def _safe_start(stack):
    notice = _blender(stack, "safe_start_notice")
    return _captured(stack, lambda: notice._card("safe_start", *notice.text(["add_on_one", "add_on_two"], "add_on_one")))


def _addon_server(stack):
    notice = _blender(stack, "addon_server_notice")
    title, body = notice.text(["bl_ext.user_default.example_tools.ops"], {"bl_ext.user_default.example_tools"},
                              "Contact your IT team.")
    return notice.card_class()("alert", title, body, buttons=[("show", "Show the policy", "secondary")],
                               on_action=_noop)


def _moved_chats(stack):
    notice = _blender(stack, "moved_state_notice")
    _patch(stack, notice, "moved_to", lambda config_directory, environ=None: "/old/config")
    return notice.card("/config")


def _motion_combo(stack):
    # This gallery measures controls on a text-only view. The GUI suite exercises the live drawing.
    module = _blender(stack, "motion_combo_card")
    card = module.ComboCard(None)
    card.humanoid = True
    card.rig_object = lambda: SimpleNamespace(name="Dancer", animation_data=None, mode="POSE")
    return card


def _between(stack):
    """The In-between card with no rig chosen (its own pack): its setup state, as the Motion card's."""
    between = _blender(stack, "motion_between_card")
    from angelo_agent import motion_install
    _patch(stack, sys.modules["angelo_agent.motion_card"], "threading",   # Imported with it, on the same stand-in.
           SimpleNamespace(Thread=lambda *a, **k: SimpleNamespace(start=_noop)))
    _patch(stack, motion_install, "root", lambda: None)
    scene = SimpleNamespace(render=SimpleNamespace(fps=24, fps_base=1.0), frame_current=10)
    card = between.BetweenCard(None, scene)
    card.phase = "setup"
    return card


def _detail(stack):
    from angelo_agent import detail_card
    return detail_card.DetailCard("panels", "Hull", ["Pole", "Post"])


def _anime(stack):
    from angelo_agent import anime_card
    snap = anime_card.Snapshot(names=("Hero", "Hair"), engine="CYCLES")
    source = SimpleNamespace(snapshot=lambda: snap, apply=lambda *a, **k: (True, ""))
    return anime_card.AnimeCard(source)


def _stylized_hair(stack):
    from angelo_agent import hair_card
    _patch(stack, hair_card, "SESSION", {"collapsed": None, "anchor": None})
    snap = hair_card.Snapshot(
        names=("Head", "HairGuide.001", "HairGuide.002"), curve_count=2, mesh_count=1, wall_count=1,
    )
    source = SimpleNamespace(snapshot=lambda: snap, apply=lambda *a, **k: (True, ""))
    return hair_card.HairCard(source)


def _hand_grab(stack):
    from angelo_agent import hand_grab_card
    snap = hand_grab_card.Snapshot(armature="HeroRig", props=("Sword",), frame_start=1, frame_end=48)
    source = SimpleNamespace(snapshot=lambda: snap, apply=lambda *a, **k: (True, ""))
    return hand_grab_card.HandGrabCard(source)


def _shape_keys(stack):
    from angelo_agent import shape_key_card
    snap = shape_key_card.Snapshot(
        active_name="Body", target_names=("Jacket", "Shirt"), key_count=58,
        categories=(("ARKIT", 52), ("CORRECTIVE", 4), ("OTHER", 2)),
        driven_count=12, locked_count=2,
    )
    source = SimpleNamespace(snapshot=lambda: snap, apply=lambda *a, **k: (True, ""))
    return shape_key_card.ShapeKeyCard(source)


def _cloth_refit(stack):
    from angelo_agent import cloth_refit_card
    _patch(stack, cloth_refit_card, "SESSION", {"collapsed": None, "anchor": None})
    snap = cloth_refit_card.Snapshot(
        body_name="AvatarBody", garment_name="Jacket", armature_name="AvatarRig",
        garment_verts=1420, selected_count=2,
        clipping_summary="Pose sweep clean on Jacket: 0 clipped vertices across 5 poses",
    )
    source = SimpleNamespace(snapshot=lambda: snap, apply=lambda *a, **k: (True, ""), swap=_noop)
    return cloth_refit_card.ClothRefitCard(source)


def _garment_studio(stack):
    from angelo_agent import garment_studio_card
    _patch(stack, garment_studio_card, "SESSION", {"collapsed": None, "anchor": None})
    snap = garment_studio_card.Snapshot(body_name="AvatarBody", garment_name="Tailored Blazer", tri_count=2140)
    source = SimpleNamespace(snapshot=lambda: snap, apply=lambda *a, **k: (True, "success", "", ""))
    return garment_studio_card.GarmentStudioCard(source)


def _char_precision(stack):
    from angelo_agent import char_precision_card
    _patch(stack, char_precision_card, "SESSION", {"collapsed": None, "anchor": None})
    snap = char_precision_card.Snapshot(mesh_name="HeroHead", ref_name="HeroRef", armature_name="HeroRig", tri_count=6420)
    source = SimpleNamespace(snapshot=lambda: snap, apply=lambda *a, **k: (True, "success", "", ""))
    return char_precision_card.CharPrecisionCard(source)


def _char_conform(stack):
    from angelo_agent import char_conform_card
    _patch(stack, char_conform_card, "SESSION", {"collapsed": None, "anchor": None})
    snap = char_conform_card.Snapshot(source_name="BaseBody", target_name="TargetMesh", has_backup=True)
    source = SimpleNamespace(snapshot=lambda: snap, apply=lambda *a, **k: (True, "success", "", ""))
    return char_conform_card.CharConformCard(source)


def _rig_transfer(stack):
    from angelo_agent import rig_transfer_card
    _patch(stack, rig_transfer_card, "SESSION", {"collapsed": None, "anchor": None})
    snap = rig_transfer_card.Snapshot(
        donor_name="DonorBody",
        target_name="TargetMesh",
        donor_armature="DonorRig",
        target_armature="TargetMesh_Rig",
        donor_bones=58,
        donor_helpers=12,
        donor_keys=8,
        override_count=2,
        has_backup=True,
        has_refit_backup=True,
        last_wrap_mm=1.4,
    )
    source = SimpleNamespace(snapshot=lambda: snap, apply=lambda *a, **k: (True, "success", "", ""))
    return rig_transfer_card.RigTransferCard(source)


def _takes(stack):
    from angelo_agent import takes_card
    _patch(stack, takes_card, "SESSION", {"collapsed": None, "anchor": None})
    snap = takes_card.Snapshot(
        active_take="Hero_Day",
        takes=(
            takes_card.TakeItem(name="Hero_Day", marked=True, active=True, summary="HeroCam, Cycles"),
            takes_card.TakeItem(name="Clay_Turntable", marked=True, active=False, summary="Clay, EEVEE"),
        ),
        camera_name="HeroCam",
        render_engine="CYCLES",
    )
    source = SimpleNamespace(snapshot=lambda: snap, apply=lambda *a, **k: (True, "success", "", ""))
    return takes_card.TakesCard(source)


def _light_mixer(stack):
    from angelo_agent import light_mixer_card
    _patch(stack, light_mixer_card, "SESSION", {"collapsed": None, "anchor": None})
    snap = light_mixer_card.Snapshot(
        channels=(
            light_mixer_card.MixerChannelItem("LG_KeyLight", ev=0.5, muted=False, solo=False),
            light_mixer_card.MixerChannelItem("LG_RimLight", ev=-0.5, muted=False, solo=False),
        ),
        active_light="KeyLight",
        active_gobo="WINDOW_BLINDS",
    )
    source = SimpleNamespace(snapshot=lambda: snap, apply=lambda *a, **k: (True, "success", "", ""))
    return light_mixer_card.LightMixerCard(source)


def _animator_pack(stack):
    from angelo_agent import animator_pack_card
    _patch(stack, animator_pack_card, "SESSION", {"collapsed": None, "anchor": None})
    snap = animator_pack_card.Snapshot(
        armature_name="HeroRig",
        active_bone="Hand.L",
        mesh_name="HeroMesh",
        picker_bones=("Head", "Chest", "Hand.L", "Hand.R", "Foot.L", "Foot.R"),
        overlay_active=False,
    )
    source = SimpleNamespace(snapshot=lambda: snap, apply=lambda *a, **k: (True, "success", "", ""))
    return animator_pack_card.AnimatorPackCard(source)


def _volume_array(stack):
    from angelo_agent import volume_array_card
    _patch(stack, volume_array_card, "SESSION", {"collapsed": None, "anchor": None})
    snap = volume_array_card.Snapshot(mesh_name="BlockA", other_name="CutterB")
    source = SimpleNamespace(snapshot=lambda: snap, apply=lambda *a, **k: (True, "success", "", ""))
    return volume_array_card.VolumeArrayCard(source)


def _shelves_migrator(stack):
    from angelo_agent import shelves_migrator_card
    _patch(stack, shelves_migrator_card, "SESSION", {"collapsed": None, "anchor": None})
    snap = shelves_migrator_card.Snapshot(
        active_shelf="Modeling Essentials",
        shelf_names=("Modeling Essentials", "Character & Garment", "Lookdev & Render"),
        items=(("Set Flow", "angelo.mesh_set_flow"), ("Smart Extrude", "angelo.mesh_smart_extrude")),
    )
    source = SimpleNamespace(snapshot=lambda: snap, apply=lambda *a, **k: (True, "success", "", ""))
    return shelves_migrator_card.ShelvesMigratorCard(source)


def _flesh(stack):
    """On a posed body with a collider and a selection (test_native_flesh's source), this session's choices fresh,
    with no objects on screen (keep-clear is card_keep_clear's and card_fold's own tests')."""
    source, = _fixtures(stack, "test_native_flesh", "FakeSource")
    from angelo_agent import flesh_card
    _patch(stack, flesh_card, "SESSION", {"collapsed": None, "anchor": None})
    return flesh_card.FleshCard(source())


def _headless_busy(stack):   # Another Angelo works for an app without its window: this launch asks what to do.
    busy_card = _blender(stack, "headless_busy_card")
    return busy_card.BusyCard("Claude Code", True, types.SimpleNamespace(quit=_noop, end=_noop), "win32")


def _places(stack):
    from angelo_agent import places_card
    defaults = places_card.default_places_paths(home="/home/artist")
    effects = types.SimpleNamespace(
        initial_places=lambda: dict(defaults),
        recommended_places=lambda: dict(defaults),
        save_places=lambda places: (places, ()),
        pick_folder=lambda *a, **k: False,
    )
    return places_card.PlacesCard(effects, _noop, places=defaults)


def _game_dev(stack):
    from angelo_agent import game_dev_card
    _patch(stack, game_dev_card, "SESSION", {"collapsed": None, "anchor": None})
    snap = game_dev_card.Snapshot(mesh_name="HeroArmor", gn_modifier="ArmorTrim", default_output_dir="/exports/gamedev")
    source = SimpleNamespace(snapshot=lambda: snap, apply=lambda *a, **k: (True, "success", "", ""))
    return game_dev_card.GameDevCard(source)


def _arch_cad(stack):
    from angelo_agent import arch_cad_card
    _patch(stack, arch_cad_card, "SESSION", {"collapsed": None, "anchor": None})
    snap = arch_cad_card.Snapshot(mesh_name="Wall_01", selected_meshes=2, default_output_dir="/exports/archcad")
    source = SimpleNamespace(snapshot=lambda: snap, apply=lambda *a, **k: (True, "success", "", ""))
    return arch_cad_card.ArchCadCard(source)


def _v30_corner_card(mod_name, cls_name, **snap_kw):
    def _factory(stack):
        import importlib
        mod = importlib.import_module("angelo_agent." + mod_name)
        if hasattr(mod, "SESSION"):
            _patch(stack, mod, "SESSION", {"collapsed": None, "anchor": None})
        snap = mod.Snapshot(**snap_kw)
        source = SimpleNamespace(snapshot=lambda: snap, apply=lambda *a, **k: (True, "success", "", ""))
        return getattr(mod, cls_name)(source)
    return _factory


FACTORIES = {
    ("about_card", "AboutCard"): _about,
    ("headless_busy_card", "BusyCard"): _headless_busy,
    ("addon_server_notice", "AddOnServerCard"): _addon_server,
    ("anime_card", "AnimeCard"): _anime,
    ("hair_card", "HairCard"): _stylized_hair,
    ("flesh_card", "FleshCard"): _flesh,
    ("motion_between_card", "BetweenCard"): _between,
    ("motion_combo_card", "ComboCard"): _motion_combo,
    ("moved_state_notice", "MovedChatsCard"): _moved_chats,
    ("safe_start_notice", "SafeStartCard"): _safe_start,
    ("ai_render_card", "AiRenderCard"): _ai_render,
    ("bake_maps_card", "BakeMapsCard"): _bake_maps,
    ("bevel_edit_card", "BevelEditCard"): _bevel_edit,
    ("chat_hint", "ChatHint"): _chat_hint,
    ("crash_card", "CrashCard"): _crash,
    ("crash_ui", "_OpenGLNotice"): _opengl,
    ("detail_card", "DetailCard"): _detail,
    ("decal_card", "DecalCard"): _decals,
    ("endpoint_sheet", "EndpointSheet"): _endpoint,
    ("engine_export_card", "EngineExportCard"): _engine_export,
    ("engine_link_ui", "RequestCard"): _request,
    ("engine_status", "EngineStatusCard"): _engine_status,
    ("engine_suggest_ui", "SuggestionCard"): _suggestion,
    ("face_rig_card", "FaceCard"): _face,
    ("hand_grab_card", "HandGrabCard"): _hand_grab,
    ("learn_ui", "LearnCard"): _learn,
    ("light_card", "LightCard"): _lights,
    ("light_place_card", "PlaceCard"): _light_place,
    ("look_card", "LookCard"): _look,
    ("motion_card", "MotionCard"): _motion,
    ("photo_drop_card", "PhotoDropCard"): _photo_drop,
    ("places_card", "PlacesCard"): _places,
    ("game_dev_card", "GameDevCard"): _game_dev,
    ("arch_cad_card", "ArchCadCard"): _arch_cad,
    ("openpbr_card", "OpenPbrCard"): _v30_corner_card("openpbr_card", "OpenPbrCard", object_name="Hero", material_name="Mat"),
    ("image_to_pbr_card", "ImageToPbrCard"): _v30_corner_card("image_to_pbr_card", "ImageToPbrCard", object_name="TileWall", material_name="TileWall_PBR", has_recipe=True, detected_surface="CERAMIC_TILE"),
    ("char_studio_card", "CharStudioCard"): _v30_corner_card("char_studio_card", "CharStudioCard", object_name="HeroBody", armature_name="HeroRig", tri_count=12400, measured_height_cm=168.0),
    ("fracture_damage_card", "FractureDamageCard"): _v30_corner_card("fracture_damage_card", "FractureDamageCard", object_name="StoneBlock", has_modifier=True, is_manifold=True, method="AUTO", island_count=9),
    ("pbr_paint_card", "PbrPaintCard"): _v30_corner_card("pbr_paint_card", "PbrPaintCard", object_name="Hero", layer_count=2),
    ("v30_fluids_card", "V30FluidsCard"): _v30_corner_card("v30_fluids_card", "V30FluidsCard", mesh_name="Domain"),
    ("v30_pipeline_card", "V30PipelineCard"): _v30_corner_card("v30_pipeline_card", "V30PipelineCard", mesh_name="Hero", scene_meshes=4),
    ("agent_macro_card", "AgentMacroCard"): _v30_corner_card("agent_macro_card", "AgentMacroCard", mesh_name="Hero", selected_count=1, recorded_steps=3),
    ("blockout_video_card", "BlockoutGuideCard"): _v30_corner_card("blockout_video_card", "BlockoutGuideCard", camera_name="Camera"),
    ("pro_scene_card", "ProSceneCard"): _v30_corner_card("pro_scene_card", "ProSceneCard", object_name="Gear", object_type="MESH", selected_count=2),
    ("v27_physics_card", "V27PhysicsCard"): _v30_corner_card("v27_physics_card", "V27PhysicsCard", mesh_name="Wall", selected_count=1),
    ("v27_char_card", "V27CharCard"): _v30_corner_card("v27_char_card", "V27CharCard", mesh_name="Body", armature_name="Rig"),
    ("skin_voxel_card", "SkinVoxelCard"): _v30_corner_card("skin_voxel_card", "SkinVoxelCard", mesh_name="Body", armature_name="Rig"),
    ("jewelry_card", "JewelryCard"): _v30_corner_card("jewelry_card", "JewelryCard", active_name="Ring", active_type="MESH", is_mm_scene=True, selected_count=1),
    ("mograph_fields_card", "MoGraphFieldsCard"): _v30_corner_card("mograph_fields_card", "MoGraphFieldsCard", object_name="Cloner", field_count=1),
    ("personal_endpoint_sheet", "PersonalEndpointSheet"): _personal_endpoint,
    ("pixel_art_card", "PixelArtCard"): _pixel_art,
    ("providers_sheet", "ConnectionSheet"): _connection,
    ("render_region_card", "RegionRenderCard"): _region_render,
    ("review_card", "ReviewAcceptCard"): _review,
    ("safe_start_notice", "FailuresCard"): _failures,
    ("scatter_card", "ScatterCard"): _scatter,
    ("settings_import_card", "ImportCard"): _import,
    ("setup_card", "SetupCard"): _setup,
    ("shape_key_card", "ShapeKeyCard"): _shape_keys,
    ("cloth_refit_card", "ClothRefitCard"): _cloth_refit,
    ("garment_studio_card", "GarmentStudioCard"): _garment_studio,
    ("char_precision_card", "CharPrecisionCard"): _char_precision,
    ("char_conform_card", "CharConformCard"): _char_conform,
    ("rig_transfer_card", "RigTransferCard"): _rig_transfer,
    ("takes_card", "TakesCard"): _takes,
    ("light_mixer_card", "LightMixerCard"): _light_mixer,
    ("animator_pack_card", "AnimatorPackCard"): _animator_pack,
    ("volume_array_card", "VolumeArrayCard"): _volume_array,
    ("shelves_migrator_card", "ShelvesMigratorCard"): _shelves_migrator,
    ("skeleton_report_card", "SkeletonReportCard"): _skeleton,
    ("sky_card", "SkyCard"): _sky,
    ("start_card", "StartCard"): _start,
    ("studio_library_ops", "LibraryCard"): _library,
    ("tension_map_card", "TensionCard"): _tension,
    ("update_card", "UpdateCard"): _update,
    ("update_card", "NoticeCard"): _notice,
    ("update_restart", "SaveCard"): _save,
    ("uv_checker_card", "UVCheckerCard"): _uv_checker,
    ("whatsnew_card", "WhatsNewCard"): _whatsnew,
}


def _set_error_attr(card, text):
    card.error = text


def _set_refusal(card, text):
    card.refuse(text)


def _set_skeleton_error(card, text):
    card.report, card.error = None, text


# Cards whose ``error`` is not a plain string declare how to set a long error in their own shape.
ERROR_SETTERS = {
    ("pixel_art_card", "PixelArtCard"): _set_refusal,
    ("skeleton_report_card", "SkeletonReportCard"): _set_skeleton_error,
}


def error_setter(key, card):
    """How to set a long error on ``card`` in its own shape, or None when the card has no ``error``."""
    if key in ERROR_SETTERS:
        return ERROR_SETTERS[key]
    if not hasattr(card, "error"):
        return None
    if isinstance(card.error, str):
        return _set_error_attr
    raise TypeError("%s.%s has non-string error=%r; declare its setter in card_gallery.ERROR_SETTERS"
                    % (key[0], key[1], card.error))


@contextlib.contextmanager
def built(key):
    """The card of class ``key``, with what its factory set up held until the block ends (lay it out inside)."""
    with contextlib.ExitStack() as stack:
        yield FACTORIES[key](stack)
