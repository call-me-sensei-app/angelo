# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Camera Look's driver scan, native (``_bpy._angelo_driver_scan``) against its Python reference
(``look_scan._python_scan``), and what it costs (doc/angelo/camera_look.rst, "What the look owns").

Background, no render. A file holds drivers of every kind the scan tells apart: a single property, a transform channel
and a two-object distance variable (their targets and paths); a variable with no target; a simple expression; a
Python expression and a ``use_self`` driver ("self"); drivers on objects, camera data, a material's and a world's
embedded node trees, a light's and a shape key's; and an Action with two slots and two layers (every layer's
channels are read: each layer animates, not only the active one). The native scan must give exactly the Python
scan's entries, in the counts the file was built with, and Apply must refuse focus breathing over a focal-length
curve on a non-active layer. Then, on light-sky-220's fixture (3,000 driven objects, 300 driven material trees),
both scans and Apply, reapply and Take Off with each are timed (medians of 5): the numbers are reported, not judged
against a machine-tuned threshold.
Writes look-driver-scan.json under ANGELO_QA_DIR.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import statistics
import tempfile
import time
import traceback
from pathlib import Path

import bpy

from angelo_agent import look_card, look_nodes, look_scan, look_spec, look_system  # noqa: E402

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-look-driver-scan"))
OUT.mkdir(parents=True, exist_ok=True)
REPORT = {"phase": "start", "success": False, "checks": {}, "details": {}, "measured": {}}


def check(name, passed, detail=""):
    REPORT["checks"][name] = bool(passed)
    REPORT["details"][name] = detail


def key(entry):
    kind, block, text = entry
    return (kind, ("", "", 0) if block is None else (type(block).__name__, block.name, block.session_uid), text)


def driven(owner, path, expression, kind="SINGLE_PROP", target=None, target_path="", index=-1):
    curve = owner.driver_add(path, index) if index >= 0 else owner.driver_add(path)
    if isinstance(curve, list):
        curve = curve[0]
    var = curve.driver.variables.new()
    var.type = kind
    if target is not None:
        if kind == "SINGLE_PROP":
            var.targets[0].id_type = target.id_type if hasattr(target, "id_type") else "OBJECT"
        var.targets[0].id = target
        var.targets[0].data_path = target_path
    curve.driver.expression = expression
    return curve


def build_kinds():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    a = bpy.data.objects.new("A", None)
    b = bpy.data.objects.new("B", None)
    for ob in (a, b):
        scene.collection.objects.link(ob)
    driven(a, "location", "var", target=b, target_path="rotation_euler[0]", index=0)
    curve = a.driver_add("location", 1)
    var = curve.driver.variables.new()
    var.type = "TRANSFORMS"
    var.targets[0].id = b
    curve = a.driver_add("location", 2)
    var = curve.driver.variables.new()
    var.type = "LOC_DIFF"
    var.targets[0].id, var.targets[1].id = a, b
    curve.driver.expression = "var * 2"
    curve = b.driver_add("scale", 0)
    curve.driver.variables.new()   # A variable with no target.
    curve.driver.expression = "frame"
    curve = b.driver_add("scale", 1)
    curve.driver.expression = "bpy.context.scene.frame_current"   # A Python expression: "self".
    curve = b.driver_add("scale", 2)
    curve.driver.use_self = True
    curve.driver.expression = "self.location[0]"
    curve = a.driver_add("rotation_euler", 0)   # use_self with a simple expression: "self" from the flag alone.
    curve.driver.use_self = True
    curve.driver.expression = "1.0"

    data = bpy.data.cameras.new("Lens")
    camera = bpy.data.objects.new("Cam", data)
    scene.collection.objects.link(camera)
    driven(data, "lens", "var + 10", target=camera, target_path='["angelo_look_base_lens"]')

    material = bpy.data.materials.new("Mat")
    material.use_nodes = True
    node = material.node_tree.nodes.new("ShaderNodeValue")
    curve = node.outputs[0].driver_add("default_value")
    curve.driver.expression = "frame / 10"
    world = bpy.data.worlds.new("World")
    world.use_nodes = True
    world.node_tree.nodes.new("ShaderNodeValue").outputs[0].driver_add("default_value").driver.expression = "1.0"
    light = bpy.data.lights.new("Light", "POINT")
    driven(light, "energy", "var", target=a, target_path="location.x")

    mesh_ob = bpy.data.objects.new("Mesh", bpy.data.meshes.new("Mesh"))
    scene.collection.objects.link(mesh_ob)
    mesh_ob.shape_key_add(name="Basis")
    shape = mesh_ob.shape_key_add(name="Smile")
    driven(shape.id_data, 'key_blocks["Smile"].value', "var", target=b, target_path="location.z")

    action = bpy.data.actions.new("Act")
    first = action.slots.new("OBJECT", "First")
    second = action.slots.new("OBJECT", "Second")
    layer = action.layers.new("Base")
    strip = layer.strips.new(type="KEYFRAME")
    strip.channelbag(first, ensure=True).fcurves.new("location", index=0)
    strip.channelbag(second, ensure=True).fcurves.new('["angelo_look_writes"]')
    top = action.layers.new("Top")
    top_strip = top.strips.new(type="KEYFRAME")
    top_strip.channelbag(first, ensure=True).fcurves.new("rotation_euler", index=2)
    action.layers.active = top
    return scene


# What build_kinds() holds, counted by hand: variable targets (single property, transform channel, two-object
# distance x2, the untargeted one, the lens, the light, the shape key), drivers (A x4, B x3, lens, the two embedded
# trees, light, shape key) and channels (two slots on the Base layer, one on Top).
EXPECTED_KINDS = {"var": 8, "driver": 12, "path": 3}


def parity(label):
    """The native scan gives exactly the Python scan's entries, each as many times."""
    from collections import Counter
    native = sorted(map(key, look_scan._native.scan()))
    python = sorted(map(key, look_scan._python_scan()))
    more, fewer = Counter(native) - Counter(python), Counter(python) - Counter(native)
    check("%s_native_equals_python" % label, native == python,
          {"native_extra": list(more.items())[:20], "native_missing": list(fewer.items())[:20],
           "native": len(native), "python": len(python)})
    return native


def kinds_cases():
    check("native_module_present", look_scan._native is not None)
    if look_scan._native is None:
        return
    build_kinds()
    native = parity("kinds")
    counts = {kind: sum(1 for k, _b, _t in native if k == kind) for kind in EXPECTED_KINDS}
    check("kinds_counted_as_built", counts == EXPECTED_KINDS, counts)
    texts = [text for kind, _block, text in native if kind == "driver"]
    check("python_and_self_drivers_marked_self",
          sum(text.endswith("\nself") for text in texts) == 3, texts)
    check("use_self_with_a_simple_expression_marked_self",
          ("driver", ("Object", "A", bpy.data.objects["A"].session_uid), "1.0\nrotation_euler\nself") in native,
          texts)
    check("variable_without_target_listed", any(k == "var" and b == ("", "", 0) for k, b, _t in native))
    embedded = [b for k, b, _t in look_scan._native.scan()
                if k == "driver" and isinstance(b, bpy.types.NodeTree) and b.is_embedded_data]
    check("embedded_trees_scanned", len(embedded) == 2, [b.name for b in embedded])
    paths = sorted(t for k, _b, t in native if k == "path")
    # Every layer animates: the Base layer's channels (not the active layer) are read as well as the Top layer's.
    check("action_paths_from_every_layer",
          {"location", '["angelo_look_writes"]', "rotation_euler"} <= set(paths), paths)


def camera_scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.render.resolution_x, scene.render.resolution_y = 64, 36
    camera = bpy.data.objects.new("Camera", bpy.data.cameras.new("Camera"))
    scene.collection.objects.link(camera)
    scene.camera = camera
    return scene, camera


def layers_cases():
    """Every layer of a layered Action animates: a focal-length curve on the camera object's non-active layer is the
    person's, so Apply refuses focus breathing (look_system ``foreign_lens`` reads every layer) and changes nothing.
    Control: without the curve the same Apply goes through and makes the breathing driver."""
    for keyed in (True, False):
        scene, camera = camera_scene()
        action = bpy.data.actions.new("CameraAction")
        slot = action.slots.new("OBJECT", "Camera")
        base = action.layers.new("Base")
        bag = base.strips.new(type="KEYFRAME").channelbag(slot, ensure=True)
        if keyed:
            bag.fcurves.new("data.lens").keyframe_points.insert(1, 50.0)
        top = action.layers.new("Top")
        top.strips.new(type="KEYFRAME").channelbag(slot, ensure=True).fcurves.new("location", index=0)
        action.layers.active = top
        camera.animation_data_create()
        camera.animation_data.action = action
        camera.animation_data.action_slot = slot
        lens = camera.data.lens
        try:
            look_system.apply(scene, camera, "VINTAGE", breathing=0.15)
            refusal = ""
        except look_spec.LookError as error:
            refusal = str(error)
        drivers = camera.data.animation_data.drivers if camera.data.animation_data else ()
        breathing = any(curve.data_path == "lens" for curve in drivers)
        if keyed:
            unchanged = (camera.data.lens == lens and not breathing and look_system.STATE not in scene
                         and not any(n.get(look_nodes.MARK) for n in (scene.compositing_node_group.nodes
                                                                     if scene.compositing_node_group else ())))
            check("breathing_refused_over_a_lens_curve_on_a_non_active_layer",
                  "focal length" in refusal and unchanged, {"refusal": refusal, "unchanged": unchanged})
        else:
            check("breathing_applies_without_that_curve", refusal == "" and breathing, refusal)


def take_off_layer_cases():
    """A key on the look's node on a non-active layer is the person's animation: Take Off keeps the node."""
    scene, camera = camera_scene()
    look_system.apply(scene, camera, "VINTAGE")
    group = scene.compositing_node_group
    node = next(n for n in group.nodes if n.get(look_nodes.MARK))
    # The person's key on an input the look does not drive (its drivers stay as made), on the action's one layer.
    socket = node.inputs["Image"]
    socket.default_value = (0.25, 0.5, 0.75, 1.0)
    socket.keyframe_insert("default_value", frame=1)
    path = socket.path_from_id("default_value")
    action = group.animation_data.action
    top = action.layers.new("Top")
    top.strips.new(type="KEYFRAME")
    action.layers.active = top   # The key now lives on a layer that is not the active one.
    name = node.name

    def keys():
        """(index, frame, value) of every key on the Image socket's full RNA path in the assigned slot, Base layer."""
        adt = group.animation_data
        slot = adt.action_slot if adt is not None and adt.action == action else None
        bag = action.layers[0].strips[0].channelbag(slot) if slot is not None else None
        return sorted((c.array_index, k.co[0], k.co[1]) for c in (bag.fcurves if bag is not None else ())
                      if c.data_path == path for k in c.keyframe_points)

    keyed = keys()
    try:
        receipt = look_system.apply(scene, camera, "CLEAN")
        said = ""
    except look_spec.LookError as error:
        receipt, said = {}, str(error)
    expected = [(0, 1.0, 0.25), (1, 1.0, 0.5), (2, 1.0, 0.75), (3, 1.0, 1.0)]
    after_keys = keys()
    key = keyed == expected and after_keys == keyed
    check("take_off_keeps_a_node_keyed_on_a_non_active_layer",
          not said and receipt.get("cleared") is True and (receipt.get("kept") or {}).get("node") == name
          and name in group.nodes and key,
          {"said": said, "receipt": receipt, "nodes": [n.name for n in group.nodes], "path": path,
           "before": keyed, "after": after_keys})


def refusal_cases():
    """The native scan's refusals reach the caller (no silent Python walk), and a scan whose file changed while it
    was read is dropped: a driver retargeted, or a driver's owner removed, after the wrappers are made."""
    if look_scan._native is None:
        return

    saved = look_scan._native

    class Refusing:
        @staticmethod
        def scan():
            raise saved.ScanDropped("refused")

    look_scan._native = Refusing
    try:
        look_scan._scan()
        propagated = False
    except saved.ScanDropped:
        propagated = True
    finally:
        look_scan._native = saved
    check("a_native_refusal_reaches_the_caller", propagated)

    # Any other error stays what it is (never the look's STALE_CONTEXT); the marker goes with it, so the next Apply
    # scans normally.
    class Failing:
        @staticmethod
        def scan():
            raise RuntimeError("not a refusal")

    scene, camera = camera_scene()
    look_scan._native = Failing
    try:
        look_system.apply(scene, camera, "VINTAGE")
        said = "applied"
    except look_spec.LookError as error:
        said = "LookError " + error.code
    except RuntimeError as error:
        said = "RuntimeError " + str(error)
    finally:
        look_scan._native = saved
    try:
        after = look_system.apply(scene, camera, "VINTAGE").get("preset")
    except Exception as error:   # noqa: BLE001
        after = repr(error)
    check("another_scan_error_is_kept_and_the_next_apply_scans", said == "RuntimeError not a refusal"
          and not look_scan._SCOPE and after == "VINTAGE", {"said": said, "after": after})

    # Interrupted marker installation: raising once on the profile callback for _SCOPE.append returning propagates
    # the exception, clears the marker via finally, and leaves the next Apply scanning normally.
    scene, camera = camera_scene()
    fired, profile_scans = [], []

    class ProfileCounting:
        @staticmethod
        def scan():
            profile_scans.append(1)
            return saved.scan()

    previous = sys.getprofile()

    def interrupt(frame, event, arg):
        if (event == "c_return" and getattr(arg, "__self__", None) is look_scan._SCOPE
                and getattr(arg, "__name__", "") == "append"):
            sys.setprofile(previous)
            fired.append(len(look_scan._SCOPE))
            raise RuntimeError("interrupted after append")

    look_scan._native = ProfileCounting
    sys.setprofile(interrupt)
    try:
        try:
            look_system.apply(scene, camera, "VINTAGE")
            said = "applied"
        except look_spec.LookError as error:
            said = "LookError " + error.code
        except RuntimeError as error:
            said = "RuntimeError " + str(error)
    finally:
        sys.setprofile(previous)
    cleared = not look_scan._SCOPE
    try:
        after = look_system.apply(scene, camera, "VINTAGE").get("preset")
    except Exception as error:   # noqa: BLE001
        after = repr(error)
    finally:
        look_scan._native = saved
    check("interrupted_marker_installation_clears_scope_and_next_apply_scans",
          fired == [1] and said == "RuntimeError interrupted after append" and cleared
          and after == "VINTAGE" and profile_scans == [1],
          {"fired": fired, "said": said, "cleared": cleared, "after": after, "scans": profile_scans})

    scene, camera = camera_scene()   # Apply refuses before any change when the scan cannot be completed.
    look_scan._native = Refusing
    try:
        look_system.apply(scene, camera, "VINTAGE")
        code = ""
    except look_spec.LookError as error:
        code = error.code
    finally:
        look_scan._native = saved
    untouched = look_system.STATE not in scene and not any(
        n.get(look_nodes.MARK) for n in (scene.compositing_node_group.nodes if scene.compositing_node_group else ()))
    check("a_scan_refusal_refuses_apply_before_any_change", code == "STALE_CONTEXT" and untouched,
          {"code": code, "untouched": untouched})

    # Take Off too: with the look's node renamed (Take Off then restores settings before it reads any node), a scan
    # that cannot be completed refuses with nothing restored or dropped.
    scene, camera = camera_scene()
    look_system.apply(scene, camera, "VINTAGE")
    next(n for n in scene.compositing_node_group.nodes if n.get(look_nodes.MARK)).name = "Renamed by the person"
    before = look_state(scene, camera)
    look_scan._native = Refusing
    try:
        look_system.apply(scene, camera, "CLEAN")
        code = ""
    except look_spec.LookError as error:
        code = error.code
    finally:
        look_scan._native = saved
    after = look_state(scene, camera)
    check("a_scan_refusal_refuses_take_off_before_any_change", code == "STALE_CONTEXT" and after == before,
          {"code": code, "changed": {k: (before[k], after[k]) for k in before if before[k] != after[k]}})

    # An Apply, or a read of the scan, that arrives while the scan is still being made (Python a wrapper's
    # constructor runs) refuses and changes nothing; the Apply that was scanning goes on. Attempted once.
    scene, camera = camera_scene()
    inner, entries, attempted = [], 0, False

    class Reentering:
        @staticmethod
        def scan():
            nonlocal entries, attempted
            entries += 1
            if not attempted:
                attempted = True
                before = look_state(scene, camera)
                try:
                    look_system.apply(scene, camera, "NOIR")
                    inner.append("applied")
                except look_spec.LookError as error:
                    inner.append(error.code)
                try:
                    look_scan.driver_reads()
                    inner.append("read")
                except look_spec.LookError as error:
                    inner.append(error.code)
                inner.append(look_state(scene, camera) == before)
            return saved.scan()

    look_scan._native = Reentering
    try:
        receipt = look_system.apply(scene, camera, "VINTAGE")
    finally:
        look_scan._native = saved
    check("an_apply_while_the_scan_is_made_refuses",
          entries == 1 and inner == ["STALE_CONTEXT", "STALE_CONTEXT", True] and receipt.get("preset") == "VINTAGE",
          {"entries": entries, "inner": inner, "receipt": receipt})

    # Take Off (CLEAN, which calls clear()) scans the file once.
    scans = []

    class Counting:
        @staticmethod
        def scan():
            scans.append(1)
            return saved.scan()

    look_scan._native = Counting
    try:
        look_system.apply(scene, camera, "CLEAN")
    finally:
        look_scan._native = saved
    check("take_off_scans_once", len(scans) == 1, len(scans))

    def scan_after(change):
        build_kinds()
        try:
            look_scan._native.scan(_test_after_wrapping=change)
            return "returned"
        except look_scan._native.ScanDropped as error:
            return str(error)

    def retarget():
        bpy.data.objects["A"].animation_data.drivers[0].driver.variables[0].targets[0].data_path = '["angelo_look"]'

    def remove_owner():
        bpy.data.lights.remove(bpy.data.lights["Light"])

    check("a_driver_retargeted_while_read_drops_the_scan", "changed" in scan_after(retarget))
    check("a_driver_owner_removed_while_read_drops_the_scan", "dropped" in scan_after(remove_owner))
    check("nothing_changed_while_read_returns_the_scan", scan_after(lambda: None) == "returned")

    # The file replaced while an empty scan is read: no row and no wrapper changes, only the file itself.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    try:
        look_scan._native.scan(_test_after_wrapping=lambda: bpy.ops.wm.read_factory_settings(use_empty=True))
        said = "returned"
    except look_scan._native.ScanDropped as error:
        said = str(error)
    check("the_file_replaced_while_read_drops_the_scan", "changed" in said, said)


def by_value(value):
    """An ID property as plain values (a group as a dict, an array as a list), so a snapshot never shares it."""
    for name in ("to_dict", "to_list"):
        if hasattr(value, name):
            return getattr(value, name)()
    return value


def look_state(scene, camera):
    """What Apply and Take Off write: the camera's bokeh, the film's white balance, the records, the look's nodes."""
    dof, view = camera.data.dof, scene.view_settings
    group = scene.compositing_node_group
    return {"dof": (dof.aperture_blades, dof.aperture_rotation, dof.aperture_ratio, dof.aperture_fstop, dof.use_dof),
            "white_balance": (view.use_white_balance, view.white_balance_temperature, view.white_balance_tint),
            "scene_record": str(scene.get(look_system.STATE)),
            "camera_keys": {k: by_value(camera.data[k]) for k in camera.data.keys()},
            "nodes": sorted((n.name, n.bl_idname, str(n.get(look_nodes.MARK))) for n in (group.nodes if group else ()))}


def constructor_cases():
    """A real RNA constructor that retires the datablock it is wrapping (an add-on's node tree class whose __init__
    removes the tree) is the file changing while it is read: the scan refuses (ScanDropped, not RNA's
    ReferenceError), and Apply refuses before any change."""
    if look_scan._native is None:
        return
    calls = []

    class RetiringTree(bpy.types.NodeTree):
        bl_idname = "AngeloTestRetiringTree"
        bl_label = "Retiring"
        bl_icon = "NODETREE"
        armed = False   # False, "retire" (remove the tree being wrapped) or "raise" (an error of its own).

        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            mode, RetiringTree.armed = RetiringTree.armed, False
            if mode:
                calls.append(self.name)
            if mode == "retire":
                bpy.data.node_groups.remove(self)
            elif mode == "raise":
                raise RuntimeError("the add-on's own error")

    class CardHost:
        def __init__(self, win=None):
            self._window = win
            self.closed, self.redraws = None, 0

        def window(self):
            return self._window

        def redraw(self):
            self.redraws += 1

        def close(self, how="done"):
            self.closed = how

    bpy.utils.register_class(RetiringTree)

    def reopened(mode="retire", empty=True, applied=None):
        """A file holding a driven RetiringTree, saved and opened again: no Python wrapper of the tree exists yet
        (Blender reuses a live one), so the scan makes the first one and the class's constructor runs."""
        if empty:
            scene, camera = camera_scene()
        else:
            bpy.ops.wm.read_factory_settings()   # A window and screen so LookCard's undo_push succeeds on retry.
            scene = bpy.context.scene
            camera = scene.camera
            if camera is None or camera.type != "CAMERA":
                camera = bpy.data.objects.new("Camera", bpy.data.cameras.new("Camera"))
                scene.collection.objects.link(camera)
                scene.camera = camera
        if applied:
            look_system.apply(scene, camera, applied)
        tree = bpy.data.node_groups.new("Retiring", RetiringTree.bl_idname)
        tree.use_fake_user = True
        tree["x"] = 0.0
        tree.driver_add('["x"]').driver.expression = "frame"
        del tree
        path = str(OUT / "retiring.blend")
        bpy.ops.wm.save_as_mainfile(filepath=path)
        bpy.ops.wm.open_mainfile(filepath=path)
        calls.clear()
        RetiringTree.armed = mode
        return bpy.context.scene, bpy.context.scene.camera

    try:
        reopened()
        try:
            look_scan._native.scan()
            said = "returned"
        except Exception as error:   # noqa: BLE001  The kind of error is what is checked.
            said = type(error).__name__ + ": " + str(error)
        check("a_constructor_retiring_its_datablock_drops_the_scan",
              calls == ["Retiring"] and said.startswith("ScanDropped") and "changed" in said,
              {"calls": calls, "said": said})

        scene, camera = reopened()
        before = look_state(scene, camera)
        try:
            look_system.apply(scene, camera, "VINTAGE")
            code = ""
        except look_spec.LookError as error:
            code = error.code
        after = look_state(scene, camera)
        check("a_constructor_retiring_its_datablock_refuses_apply_before_any_change",
              calls == ["Retiring"] and code == "STALE_CONTEXT" and after == before,
              {"calls": calls, "code": code, "changed": [k for k in before if before[k] != after[k]]})

        # A constructor's own error, the file left as it was, is that error: never the look's refusal.
        scene, camera = reopened("raise")
        before = look_state(scene, camera)
        try:
            look_system.apply(scene, camera, "VINTAGE")
            said = "applied"
        except look_spec.LookError as error:
            said = "LookError " + error.code
        except RuntimeError as error:
            said = "%s %s" % (type(error).__name__, error)
        after = look_state(scene, camera)
        check("a_constructor_error_is_kept_and_changes_nothing",
              calls == ["Retiring"] and said == "RuntimeError the add-on's own error" and after == before,
              {"calls": calls, "said": said})

        # At the Camera Look card boundary, the constructor's error is reported on the card without escaping, leaving
        # the card interactive, dismissible and retryable for both Apply and Take Off.
        scene, camera = reopened("raise", empty=False)
        before = look_state(scene, camera)
        card = look_card.LookCard(camera.name, camera.data.dof.aperture_fstop, camera_uid=camera.session_uid)
        window = bpy.context.window_manager.windows[0]
        host = CardHost(window)
        with bpy.context.temp_override(window=window, screen=window.screen):
            card.act("apply", None, host)
            after_fail = look_state(scene, camera)
            first_error, first_phase = card.error, card.phase
            card.act("apply", None, host)   # Retry succeeds once the constructor no longer raises.
        check("card_apply_reports_constructor_error_and_stays_retryable",
              calls == ["Retiring"] and first_phase == "compose"
              and first_error == "RuntimeError: the add-on's own error" and after_fail == before
              and host.closed is None and card.phase == "done" and card.error == ""
              and (card.receipt or {}).get("preset") == "VINTAGE",
              {"calls": calls, "first_phase": first_phase, "first_error": first_error,
               "phase": card.phase, "error": card.error, "receipt": card.receipt})

        scene, camera = reopened("raise", empty=False, applied="VINTAGE")
        before = look_state(scene, camera)
        card = look_card.LookCard(camera.name, camera.data.dof.aperture_fstop, applied="VINTAGE",
                                  camera_uid=camera.session_uid)
        window = bpy.context.window_manager.windows[0]
        host = CardHost(window)
        with bpy.context.temp_override(window=window, screen=window.screen):
            card.act("take_off", None, host)
            after_fail = look_state(scene, camera)
            first_error, first_phase = card.error, card.phase
            card.act("take_off", None, host)   # Retry Take Off succeeds.
            retry_phase, retry_error, retry_receipt = card.phase, card.error, card.receipt
            card.act("close", None, host)   # And the card remains dismissible.
        check("card_take_off_reports_constructor_error_and_stays_retryable_and_dismissible",
              calls == ["Retiring"] and first_phase == "compose"
              and first_error == "RuntimeError: the add-on's own error" and after_fail == before
              and retry_phase == "done" and retry_error == "" and (retry_receipt or {}).get("cleared") is True
              and host.closed == "closed",
              {"calls": calls, "first_phase": first_phase, "first_error": first_error,
               "retry_phase": retry_phase, "retry_error": retry_error, "closed": host.closed})
    finally:
        RetiringTree.armed = False
        bpy.ops.wm.read_factory_settings(use_empty=True)
        bpy.utils.unregister_class(RetiringTree)


def light_sky_fixture():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    camera = bpy.data.objects.new("Camera", bpy.data.cameras.new("Camera"))
    scene.collection.objects.link(camera)
    scene.camera = camera
    for i in range(3000):
        ob = bpy.data.objects.new("O%d" % i, None)
        scene.collection.objects.link(ob)
        driven(ob, "location", "var", target=ob, target_path="rotation_euler[0]", index=0)
    for i in range(300):
        material = bpy.data.materials.new("M%d" % i)
        material.use_nodes = True
        material.node_tree.nodes.new("ShaderNodeValue").outputs[0].driver_add("default_value").driver.expression = \
            "frame"
    return scene, camera


def timed(fn):
    start = time.perf_counter()
    fn()
    return (time.perf_counter() - start) * 1000.0


def look_timings(scene, camera):
    rows = {k: [] for k in ("apply", "reapply", "takeoff")}
    for _ in range(5):
        rows["apply"].append(timed(lambda: look_system.apply(scene, camera, "VINTAGE")))
        rows["reapply"].append(timed(lambda: look_system.apply(scene, camera, "NOIR")))
        rows["takeoff"].append(timed(lambda: look_system.apply(scene, camera, "CLEAN")))
    return {k: round(statistics.median(v), 1) for k, v in rows.items()}


def cost_cases():
    if look_scan._native is None:
        return
    scene, camera = light_sky_fixture()
    parity("fixture")
    native_ms = statistics.median(timed(look_scan._native.scan) for _ in range(5))
    python_ms = statistics.median(timed(lambda: list(look_scan._python_scan())) for _ in range(5))
    REPORT["measured"]["scan_ms"] = {"native": round(native_ms, 2), "python": round(python_ms, 2)}
    REPORT["measured"]["look_native_ms"] = look_timings(scene, camera)
    saved = look_scan._native
    look_scan._native = None
    try:
        REPORT["measured"]["look_python_ms"] = look_timings(scene, camera)
    finally:
        look_scan._native = saved
    check("native_scan_faster_than_python", native_ms < python_ms, REPORT["measured"]["scan_ms"])


def main():
    try:
        for phase in (kinds_cases, layers_cases, take_off_layer_cases, refusal_cases, constructor_cases, cost_cases):
            REPORT["phase"] = phase.__name__
            try:
                phase()
            except Exception:
                check("%s_ran" % phase.__name__, False, traceback.format_exc())
        REPORT["phase"] = "complete"
        REPORT["failed_checks"] = [name for name, passed in REPORT["checks"].items() if not passed]
        REPORT["success"] = bool(REPORT["checks"]) and not REPORT["failed_checks"]
    except Exception:
        REPORT["error"] = traceback.format_exc()
    (OUT / "look-driver-scan.json").write_text(json.dumps(REPORT, indent=1, default=str), encoding="utf-8")
    print("ANGELO_LOOK_DRIVER_SCAN", "PASS" if REPORT["success"] else "FAIL", REPORT.get("failed_checks"),
          json.dumps(REPORT["measured"]))
    sys.exit(0 if REPORT["success"] else 1)


main()
