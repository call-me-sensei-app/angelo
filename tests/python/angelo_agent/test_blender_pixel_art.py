# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pixel Art in Blender (pixel_art, pixel_art_bake, _bpy._angelo_texels; doc/angelo/pixel_art.rst).

Run by ``run_native_suites.py --include test_blender_pixel_art`` (BACKGROUND). Proves on meshes made here:

* set-up: a PixelArt map at the density (every face within 5%), islands on the texel grid, a power-of-two texture,
  nearest sampling, one material on every face, the old UV map kept, the texture packed, the checks all passing;
* the look: flat colours, an image texture, emission and a procedural texture each come through the bake into the
  palette; a fixed palette is all the texture uses;
* a second run replaces PixelArt and leaves no temporary map; refusals leave nothing behind;
* the agent's route: ``angelo.pixel_art`` from its properties alone (EXEC_DEFAULT) and its receipt;
* the native writer: texels painted read back exactly, put back, flood-filled, refused outside a stroke;
* an export path a script names: refused, with nothing written and a person's palette beside it unchanged;
* the export: a PNG scaled by whole texels and its .gpl palette;
* held-out meshes never used for development (heldout_meshes: the organic mesh and the architectural set, with a
  procedural material): density even and the palette kept.
* recorded, not asserted: milliseconds per mesh and its triangles.

No provider, account or network. Writes results.json under ANGELO_QA_DIR.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import traceback
from pathlib import Path

import bmesh
import bpy
import numpy as np

assert bpy.app.background and "--factory-startup" in sys.argv
ROOT = Path(__file__).resolve().parents[3]
OUT = Path(os.environ["ANGELO_QA_DIR"])
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(ANGELO_DISABLE_DEFAULT_CHAT="1", ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
                  ANGELO_STATE_DIR=str(OUT / "state"))
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
from angelo_agent import pixel_art, pixel_art_math as pam, pixel_art_ops  # noqa: E402
import heldout_meshes  # noqa: E402

report = {"checks": {}, "observed": {}, "binary": bpy.app.binary_path, "success": False}
SCENE = bpy.context.scene


def check(name, condition, **observed):
    report["checks"][name] = bool(condition)
    if observed:
        report["observed"][name] = observed


def fresh():
    if bpy.context.mode != "OBJECT":
        bpy.ops.object.mode_set(mode="OBJECT")
    for collection in (bpy.data.objects, bpy.data.meshes, bpy.data.materials, bpy.data.images, bpy.data.palettes):
        for block in list(collection):
            collection.remove(block)
    bpy.context.view_layer.update()


def link(name, bm, uv=True):
    mesh = bpy.data.meshes.new(name)
    bm.to_mesh(mesh)
    bm.free()
    if uv:
        mesh.uv_layers.new(name="UVMap")
    obj = bpy.data.objects.new(name, mesh)
    SCENE.collection.objects.link(obj)
    bpy.context.view_layer.objects.active = obj
    return obj


def cube(name, size=1.0):
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=size)
    return link(name, bm)


def flat(name, colour, emit=None):
    material = bpy.data.materials.new(name)
    bsdf = material.node_tree.nodes.get("Principled BSDF")
    bsdf.inputs["Base Color"].default_value = (*colour, 1.0)
    if emit is not None:
        bsdf.inputs["Base Color"].default_value = (0.0, 0.0, 0.0, 1.0)
        bsdf.inputs["Emission Color"].default_value = (*emit, 1.0)
        bsdf.inputs["Emission Strength"].default_value = 1.0
    return material


def textures(obj):
    image, node = pixel_art.pixel_image(obj)
    pixels = np.empty(image.size[0] * image.size[1] * 4, dtype=np.float32)
    image.pixels.foreach_get(pixels)
    return image, node, pixels.reshape(-1, 4)


def near(palette_hex, rgb, tolerance=0.08):
    colours = np.array([[int(h[i:i + 2], 16) / 255.0 for i in (1, 3, 5)] for h in palette_hex])
    target = pam.linear_to_srgb(np.array(rgb))
    return bool((np.abs(colours - target).max(axis=1) <= tolerance).any())


def setup_basics():
    fresh()
    obj = cube("Crate", 2.0)
    obj.data.materials.append(flat("Red", (0.8, 0.05, 0.05)))
    obj.data.materials.append(flat("Blue", (0.05, 0.1, 0.8)))
    for face in obj.data.polygons:
        face.material_index = face.index % 2
    receipt = pixel_art.setup(obj, {"density": 16.0, "colours": 8})
    checks = pixel_art_ops.checks_from_facts(receipt, 16.0, 8)
    check("checks_pass", all(c["passed"] for c in checks), checks=checks)
    side = receipt["size"][0]
    check("power_of_two", side == receipt["size"][1] and side & (side - 1) == 0, size=receipt["size"])
    d = receipt["density_px_per_m"]
    check("density_on_target", 16 * 0.95 <= d["low"] and d["high"] <= 16 * 1.05, density=d)
    mesh = obj.data
    check("uv_maps", [l.name for l in mesh.uv_layers] == ["UVMap", "PixelArt"] and mesh.uv_layers.active.name ==
          "PixelArt" and mesh.uv_layers["PixelArt"].active_render, maps=[l.name for l in mesh.uv_layers])
    check("one_material", len(mesh.materials) == 1 and not any(p.material_index for p in mesh.polygons))
    image, node, pixels = textures(obj)
    check("nearest_and_packed", node.interpolation == "Closest" and image.packed_file is not None)
    check("look_baked", receipt["look"] == "BAKED" and near(receipt["palette"], (0.8, 0.05, 0.05)) and
          near(receipt["palette"], (0.05, 0.1, 0.8)), palette=receipt["palette"])
    uvs = np.empty(len(mesh.loops) * 2)
    mesh.uv_layers["PixelArt"].uv.foreach_get("vector", uvs)
    uvs = uvs.reshape(-1, 2) * side
    lows = [uvs[[l for l in p.loop_indices]].min(axis=0) for p in mesh.polygons]
    check("islands_on_grid", all(np.allclose(low, np.round(low), atol=1e-3) for low in lows))
    paint = SCENE.tool_settings.image_paint
    check("paint_ready", paint.mode == "IMAGE" and paint.canvas == image and paint.interpolation == "CLOSEST"
          and paint.palette is not None
          and len(paint.palette.colors) == len(receipt["palette"]))
    report["observed"]["crate"] = {"ms": receipt["milliseconds"], "size": receipt["size"]}
    # A second run reads the old look through the original PixelArt map, which remains on the mesh.
    again = pixel_art.setup(obj, {"density": 32.0, "colours": 8})
    check("rerun", [l.name for l in mesh.uv_layers] == ["UVMap", "PixelArt", again["uv_map"]] and again["size"][0] >= side and
          near(again["palette"], (0.8, 0.05, 0.05)), maps=[l.name for l in mesh.uv_layers], palette=again["palette"])


def fixed_palette_and_looks():
    fresh()
    obj = cube("Fixed")
    obj.data.materials.append(flat("Any", (0.3, 0.6, 0.2)))
    receipt = pixel_art.setup(obj, {"density": 16.0, "palette": "#000000 #ff0000 #00ff00 #ffffff"})
    _image, _node, pixels = textures(obj)
    allowed = {(0, 0, 0), (255, 0, 0), (0, 255, 0), (255, 255, 255)}
    seen = {tuple(t) for t in np.round(pixels[pixels[:, 3] > 0.5, :3] * 255).astype(int).tolist()}
    check("fixed_palette", seen <= allowed and receipt["colours_used"] <= 4, seen=sorted(seen))
    fresh()   # Emission only: the Emit pass carries the colour.
    obj = cube("Glow")
    obj.data.materials.append(flat("Glow", (0, 0, 0), emit=(0.1, 0.8, 0.1)))
    receipt = pixel_art.setup(obj, {"density": 16.0, "colours": 4})
    check("emission_baked", near(receipt["palette"], (0.1, 0.8, 0.1), 0.1), palette=receipt["palette"])
    fresh()   # An image texture through the original UV map.
    obj = cube("Checker")
    material = bpy.data.materials.new("Checker")
    tree = material.node_tree
    tex = tree.nodes.new("ShaderNodeTexImage")
    tex.image = bpy.data.images.new("checker", 64, 64)
    tex.image.generated_type = "COLOR_GRID"
    tree.links.new(tex.outputs["Color"], tree.nodes["Principled BSDF"].inputs["Base Color"])
    obj.data.materials.append(material)
    receipt = pixel_art.setup(obj, {"density": 32.0, "colours": 16, "unwrap": "SMART"})
    check("image_look", receipt["look"] == "BAKED" and receipt["colours_used"] >= 6, used=receipt["colours_used"])


def refusals():
    fresh()
    empty = bpy.data.objects.new("Empty", None)
    SCENE.collection.objects.link(empty)
    obj = link("NoUV", _cube_bm(), uv=False)
    before = (len(bpy.data.images), len(bpy.data.materials))
    refused, translated = [], []
    for target, spec in ((empty, {}), (obj, {"unwrap": "KEEP"}), (obj, {"density": 0.5}), (obj, {"colours": 1}),
                         (obj, {"palette": "#12345"}), (obj, {"colour": 3}), (obj, {"from_palette": "Nope"}),
                         (obj, {"density": 4096.0})):
        try:
            pixel_art.setup(target, spec)
            refused.append(False)
        except ValueError as error:
            refused.append(True)
            if isinstance(error, pixel_art.Refusal):   # What the person can meet: a template the report translates.
                translated.append(str(error) == error.template.format(**error.fields))
    check("refused", all(refused), refused=refused)
    check("person_refusals_are_templates", len(translated) == 5 and all(translated), translated=translated)
    check("nothing_left", (len(bpy.data.images), len(bpy.data.materials)) == before and
          [l.name for l in obj.data.uv_layers] == [])


def _cube_bm():
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0)
    return bm


def ensure_operators():
    """The operators and receipt property (the add-on is not enabled under --factory-startup in the background)."""
    from angelo_agent import pixel_art_ui
    if not hasattr(bpy.types.WindowManager, "angelo_pixel_art_receipt"):
        bpy.types.WindowManager.angelo_pixel_art_receipt = bpy.props.StringProperty(options={"SKIP_SAVE"})
    for cls in pixel_art_ui.CLASSES:
        if not hasattr(bpy.types, cls.__name__):
            bpy.utils.register_class(cls)


def operator_exec():
    ensure_operators()
    fresh()
    obj = cube("Agent")
    obj.data.materials.append(flat("Wood", (0.4, 0.2, 0.05)))
    obj.select_set(False)
    with bpy.context.temp_override(active_object=obj, object=obj, selected_objects=[obj]):
        result = bpy.ops.angelo.pixel_art(density=24.0, colours=16)
    receipt = json.loads(bpy.context.window_manager.angelo_pixel_art_receipt)
    check("operator_exec", result == {"FINISHED"} and all(c["passed"] for c in receipt["checks"]) and
          receipt["object"] == "Agent", checks=receipt.get("checks"))
    with bpy.context.temp_override(active_object=obj, object=obj, selected_objects=[obj]):
        bpy.ops.angelo.pixel_art_check(density=24.0, colours=16)
    again = json.loads(bpy.context.window_manager.angelo_pixel_art_receipt)
    check("check_operator", [c["name"] for c in again["checks"]] == [c["name"] for c in receipt["checks"]] and
          all(c["passed"] for c in again["checks"]))
    path = OUT / "agent.png"
    with bpy.context.temp_override(active_object=obj, object=obj, selected_objects=[obj]):
        bpy.ops.angelo.pixel_art_export(filepath=str(path), scale=4)
    saved = bpy.data.images.load(str(path))
    lines = (OUT / "agent.gpl").read_text(encoding="utf-8").splitlines()
    check("export", list(saved.size) == [receipt["size"][0] * 4, receipt["size"][1] * 4] and
          lines[0] == "GIMP Palette" and len(lines) - 4 == receipt["colours_used"], size=list(saved.size))


def agent_route():
    """The feature guide's own example, run as the agent runs it: angelo_execute_python through the executor (the
    script confined, as one the person approved), then the receipt it reads."""
    ensure_operators()
    from angelo_agent import feature_guide
    from angelo_agent.blender_tools import BlenderExecutor
    from qa_person import reviewing
    guide = next(g for g in feature_guide.GUIDES if g.id == "pixel_art")
    example = guide.examples[0]["arguments"]
    fresh()
    obj = cube("Crate", 1.5)
    obj.data.materials.append(flat("Wood", (0.4, 0.2, 0.05)))
    bpy.context.window_manager.angelo_pixel_art_receipt = ""
    result = reviewing(BlenderExecutor)(bpy.context.window).execute("angelo_execute_python", dict(example))
    output = result.get("result") if isinstance(result, dict) else None
    receipt = json.loads(bpy.context.window_manager.angelo_pixel_art_receipt or "{}")
    check("agent_route_runs_confined", not result.get("error") and receipt.get("checks")
          and all(c["passed"] for c in receipt["checks"]),
          error=str(result.get("error"))[:600], result=str(output)[:600])
    # Confined Fast UV Layout from Object Mode returns to Object Mode (never silently stuck in Edit Mode),
    # and refuses before entering Edit Mode when another mesh (even hidden) is editing in the same layer.
    from angelo_agent import uv_layout_ui
    uv_layout_ui.register() if not hasattr(bpy.types, "ANGELO_OT_uv_layout") else None
    uv_obj = cube("ConfinedLayoutCube", 1.2)
    uv_probe = reviewing(BlenderExecutor)(bpy.context.window).execute("angelo_execute_python", {
        "description": "Run Fast UV Layout confined from Object Mode",
        "code": "import bpy\nobj = bpy.data.objects['ConfinedLayoutCube']\n"
                "bpy.ops.object.select_all(action='DESELECT')\nobj.select_set(True)\n"
                "bpy.context.view_layer.objects.active = obj\n"
                "res = bpy.ops.angelo.uv_layout(texture_size='1024', packer='FAST', unwrap='SMART', search=0)\n"
                "result = {'res': sorted(res), 'mode': obj.mode}\n"})
    check("confined_uv_layout_returns_to_object_mode",
          not uv_probe.get("error") and "'res': ['FINISHED']" in str(uv_probe.get("result"))
          and "'mode': 'OBJECT'" in str(uv_probe.get("result")) and uv_obj.mode == "OBJECT",
          probe=str(uv_probe)[:400])
    # A script never writes through the native writer (it could leave an image Undo step open): refused in C.
    from _bpy import _angelo_texels as tx
    probe = reviewing(BlenderExecutor)(bpy.context.window).execute("angelo_execute_python", {
        "description": "Try the native texel writer from a script",
        "code": "import bpy\nfrom _bpy import _angelo_texels as t\n"
                "image = bpy.data.images.new('probe', 8, 8)\nt.begin(image)\nresult = {'open': t.is_open()}\n"})
    check("scripts_cannot_open_a_stroke", not tx.is_open() and "'open': True" not in str(probe.get("result")),
          probe=str(probe)[:400])
    export_refusals()


EXPORT_SCRIPT = '''
obj = bpy.data.objects[NAME]
try:
    with bpy.context.temp_override(object=obj, active_object=obj, selected_objects=[obj]):
        result = sorted(bpy.ops.angelo.pixel_art_export(filepath=TARGET, scale=2))
except RuntimeError as error:
    result = "refused: " + str(error)[:200]
'''


def export_refusals():
    """A path a script names is refused, and nothing is written: neither the picture nor the palette beside it, so a
    person's own .gpl there stays as it was (owned_paths.require_writable; doc/angelo/pixel_art.rst)."""
    import gc
    import tempfile
    from angelo_agent import script_confinement, script_errors
    from confinement_attacks_admit import admit

    def run(target):
        namespace = {"__name__": "__angelo_script__", "bpy": bpy, "NAME": "Crate", "TARGET": target}
        admit("escape", EXPORT_SCRIPT)
        outcome = {"refused": None}
        try:
            _, result = script_confinement.run_confined(
                EXPORT_SCRIPT, namespace, None, "escape", finish=lambda ns: script_errors.read_back(ns.get("result")))
            outcome["result"] = json.dumps(result, default=str)[:300]
        except script_confinement.ScriptConfined as error:
            outcome["refused"] = script_confinement.reason_of(error)
        except Exception as error:   # noqa: BLE001 - reported as the check's detail.
            outcome["error"] = repr(error)[:300]
        gc.collect()
        return outcome

    plain = Path(tempfile.mkdtemp(prefix="pixel-plain-"))   # A folder of the person's: never Angelo's.
    outcome = run(str(plain / "assistant.png"))
    check("script_export_path_refused_nothing_written",
          not (plain / "assistant.png").exists() and not (plain / "assistant.gpl").exists()
          and (outcome["refused"] or "refused" in str(outcome.get("result", "")) or outcome.get("error")), **outcome)
    persons = plain / "persons.gpl"
    persons.write_text("the person's own palette", encoding="utf-8")
    outcome = run(str(plain / "persons.png"))
    check("script_export_keeps_a_persons_palette", persons.read_text(encoding="utf-8") == "the person's own palette"
          and not (plain / "persons.png").exists(), **outcome)


def person_export_after_a_script():
    """Export to a person's picked path after a script ran (agent_route), with native permission checks active.
    The export honours confirmation of a regular singly linked palette and refuses folders, links and unconfirmed
    palettes. A picture past the size limit is refused before reading and a failed write leaves nothing behind."""
    import tempfile
    from unittest import mock
    from angelo_agent import owned_paths, pixel_art_export as px, sibling_files
    obj = bpy.data.objects["Crate"]
    image = pixel_art.pixel_image(obj)[0]
    folder = Path(tempfile.mkdtemp(prefix="pixel-person-"))   # A folder of the person's: never Angelo's.

    def picked(name):
        path = folder / name
        owned_paths.vouch(str(path))
        return path

    def refused(name, palette=True, replace=(), scale=1, source=image):
        path = picked(name)
        gpl = px.palette_path(str(path)) if palette else None
        try:
            with owned_paths.vouched_during(list(replace), folder=False):
                px.export(obj.name, source, str(path), scale, gpl, list(replace))
        except (PermissionError, px.TooLarge, OSError, RuntimeError) as error:
            return type(error).__name__, not path.exists()
        return None, not path.exists()

    def leftovers():
        return sorted(p.name for p in folder.iterdir() if p.name.endswith(".part"))

    path = picked("hero.png")
    with bpy.context.temp_override(active_object=obj, object=obj, selected_objects=[obj]):
        result = bpy.ops.angelo.pixel_art_export(filepath=str(path), scale=2)
    saved = bpy.data.images.load(str(path)) if path.exists() else None
    lines = (folder / "hero.gpl").read_text(encoding="utf-8").splitlines() if (folder / "hero.gpl").exists() else []
    check("person_export_after_script_writes_both", result == {"FINISHED"} and saved is not None
          and list(saved.size) == [image.size[0] * 2, image.size[1] * 2] and lines[:1] == ["GIMP Palette"],
          result=sorted(result), size=list(saved.size) if saved else None, lines=lines[:2])
    again = refused("hero.png")   # Angelo made hero.gpl this session: exporting again replaces it unasked.
    check("person_export_again_replaces_angelos_palette", again == (None, False), outcome=again)

    other = folder / "elsewhere.txt"
    other.write_text("not a palette", encoding="utf-8")
    os.symlink(other, folder / "linked.gpl")
    os.mkdir(folder / "boxed.gpl")
    outcomes = {"link": refused("linked.png"), "folder": refused("boxed.png")}
    check("person_export_refuses_a_link_or_folder_at_the_palette",
          all(o == ("NotAFile", True) for o in outcomes.values())
          and other.read_text(encoding="utf-8") == "not a palette", **outcomes)

    theirs = folder / "keep.gpl"
    theirs.write_text("GIMP Palette\nName: curated\n", encoding="utf-8")
    unconfirmed = refused("keep.png")
    check("person_export_keeps_an_unconfirmed_palette", unconfirmed == ("ReplaceUnconfirmed", True)
          and "curated" in theirs.read_text(encoding="utf-8"), outcome=unconfirmed)
    twin = theirs.with_name("keep-twin.gpl")
    os.link(theirs, twin)
    linked = refused("keep.png", replace=[str(theirs)])
    check("person_export_refuses_a_confirmed_hard_link", linked == ("HardLinkedFile", True) and twin.samefile(theirs)
          and "curated" in theirs.read_text(encoding="utf-8") and not leftovers(), outcome=linked)
    twin.unlink()
    confirmed = refused("keep.png", replace=[str(theirs)])
    check("person_export_replaces_a_confirmed_palette_whole", confirmed == (None, False)
          and "curated" not in theirs.read_text(encoding="utf-8"), outcome=confirmed)

    big = bpy.data.images.new("big", 4096, 4096, alpha=True)
    try:
        with mock.patch.object(px, "_texels", side_effect=AssertionError("the texture was read")):
            too = refused("huge.png", scale=32, source=big)
    finally:
        bpy.data.images.remove(big)
    check("person_export_refuses_past_the_size_limit_unread", too == ("TooLarge", True)
          and px.largest_scale(4096, 4096) == 4 and not (folder / "huge.gpl").exists(), outcome=too)

    with mock.patch.object(pixel_art_ops, "gimp_palette", side_effect=OSError(28, "No space left on device")):
        halfway = refused("half.png")
    check("person_export_failing_halfway_leaves_nothing", halfway == ("OSError", True)
          and not (folder / "half.gpl").exists() and leftovers() == [], outcome=halfway, leftovers=leftovers())


def native_writer():
    from _bpy import _angelo_texels as tx
    fresh()
    image = bpy.data.images.new("canvas", 32, 32, alpha=True)
    try:
        tx.paint(image, 0, [(1, 1)], (1, 0, 0))
        outside = False
    except RuntimeError:
        outside = True
    check("refused_outside_stroke", outside)
    recording = tx.begin(image, space="3D")
    # A stroke records Undo where Blender has an Undo stack (here, with the harness's event simulation) and paints
    # without one elsewhere; restore needs the recorded tiles.
    report["observed"]["stroke_records_undo"] = recording
    try:
        colour = (26 / 255, 43 / 255, 60 / 255)
        written = tx.paint(image, 0, np.array([[1, 1], [2, 1], [40, 40]], dtype=np.int32), colour)
        read = tx.read(image, 0, 2, 1)
        check("paint_exact", written == 2 and np.allclose(read[:3], colour, atol=1e-6) and read[3] == 1.0,
              written=written, read=read)
        try:
            tx.restore(image, 0, [(2, 1)])
            # Back to the new image's own colour (opaque black); the texel beside it keeps the stroke's.
            restored = bool(np.allclose(tx.read(image, 0, 2, 1), (0, 0, 0, 1), atol=1e-6)
                            and np.allclose(tx.read(image, 0, 1, 1)[:3], colour, atol=1e-6))
        except RuntimeError:
            restored = None
        check("restore_follows_undo", isinstance(recording, bool) and restored is (True if recording else None),
              restored=restored)
        painted = 1 if restored else 2
        filled = tx.fill(image, 0, 10, 10, (0, 1, 0))
        check("fill", filled == 32 * 32 - painted, filled=filled)
        mask = np.zeros(32 * 32, dtype=np.uint8)
        mask[:32] = 1   # The bottom row only.
        refill = tx.fill(image, 0, 5, 0, (0, 0, 1), mask=mask.tobytes())
        check("fill_mask", refill == 32, refill=refill)
        floats = bpy.data.images.new("linear", 8, 8, alpha=True, float_buffer=True)
        tx.end(image)
        tx.begin(floats)
        tx.paint(floats, 0, [(3, 3)], (0.5, 0.25, 0.75, 1.0))
        back = tx.read(floats, 0, 3, 3)
        check("float_round_trip", np.allclose(back, (0.5, 0.25, 0.75, 1.0), atol=1e-4), read=back)
        bad_rejected = True
        for bad in (
            np.array([[5, 5]], dtype=np.uint32),
            np.array([[5, 5]], dtype=np.int64),
            np.array([[5, 5]], dtype=">i4" if sys.byteorder == "little" else "<i4"),
        ):
            try:
                tx.paint(floats, 0, bad, (1, 0, 0, 1))
                bad_rejected = False
            except TypeError:
                pass
        check("int32_buffer_format_guard", bad_rejected, bad_rejected=bad_rejected)
        tx.end(floats)
    finally:
        tx.end()
    check("stroke_closed", not tx.is_open())


def stroke_order():
    """The Pixel Pencil's samples in order: whatever a stroke paints and puts back, the texture ends with exactly the
    texels Pixel Perfect keeps (random walks over UVs, applied as the operator applies each event)."""
    import random
    from types import SimpleNamespace
    from angelo_agent import pixel_art_paint as pp
    rng = random.Random(16)
    ok = True
    for _ in range(50):
        stroke = pp.Stroke(SimpleNamespace(size=(64, 64), source="GENERATED"), 1, False, True, (1, 0, 0))
        canvas, u, v = set(), 0.5, 0.5
        for _event in range(30):
            last = {}
            for _sample in range(rng.randint(1, 4)):
                u, v = u + rng.uniform(-0.03, 0.03), v + rng.uniform(-0.03, 0.03)
                for texel, keep in stroke.texels_for((u, v)).get(0, []):
                    last.pop(texel, None)
                    last[texel] = keep
            canvas.difference_update(t for t, keep in last.items() if not keep)
            canvas.update(t for t, keep in last.items() if keep)
        ok = ok and canvas == set(stroke.perfect.path)
    check("stroke_keeps_what_pixel_perfect_keeps", ok)


def held_out():
    """Meshes never used to develop this: density even and the palette kept, with a procedural material."""
    for build in (heldout_meshes.organic, heldout_meshes.architecture):
        fresh()
        obj, _how = build()
        material = bpy.data.materials.new("Noise")
        tree = material.node_tree
        noise = tree.nodes.new("ShaderNodeTexNoise")
        ramp = tree.nodes.new("ShaderNodeValToRGB")
        tree.links.new(noise.outputs["Fac"], ramp.inputs["Fac"])
        tree.links.new(ramp.outputs["Color"], tree.nodes["Principled BSDF"].inputs["Base Color"])
        obj.data.materials.append(material)
        bpy.context.view_layer.objects.active = obj
        triangles = sum(len(p.vertices) - 2 for p in obj.data.polygons)
        receipt = pixel_art.setup(obj, {"density": 32.0, "colours": 32, "unwrap": "SMART"})
        checks = pixel_art_ops.checks_from_facts(receipt, 32.0, 32)
        check("heldout_" + obj.name.lower(), all(c["passed"] for c in checks), checks=checks)
        report["observed"]["heldout_" + obj.name.lower() + "_cost"] = {
            "ms": receipt["milliseconds"], "triangles": triangles, "size": receipt["size"]}


try:
    setup_basics()
    fixed_palette_and_looks()
    refusals()
    operator_exec()
    agent_route()
    person_export_after_a_script()
    native_writer()
    stroke_order()
    held_out()
    report["success"] = all(report["checks"].values()) and bool(report["checks"])
except Exception:
    report["error"] = traceback.format_exc()
    traceback.print_exc()
finally:
    (OUT / "results.json").write_text(json.dumps(report, indent=2, default=str))
failed = sorted(name for name, passed in report["checks"].items() if not passed)
print("PIXEL_ART failed checks:", json.dumps(failed))
assert report["success"], failed or report.get("error")
