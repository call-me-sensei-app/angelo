# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pixel Art export failures and colour read-back, run by run_native_suites.py in background Blender."""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import errno
import io
import json
import traceback
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import bpy
import numpy as np
from mathutils import Color

from angelo_agent import color_spaces, owned_paths, pixel_art, pixel_art_export as px
from angelo_agent import pixel_art_paint as paint, pixel_art_ui, shared_replace, sibling_files

OUT = Path(os.environ["ANGELO_QA_DIR"])
REPORT = OUT / "pixel-art-export-faults.json"
OLD_PNG = b"the previous picture bytes"
OLD_PALETTE = b"GIMP Palette\nName: Curated\n"
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
checks = {}


def target(name, with_png=True):
    folder = OUT / name
    folder.mkdir()
    picture = folder / "tiles.png"
    palette = folder / "tiles.gpl"
    if with_png:
        picture.write_bytes(OLD_PNG)
    palette.write_bytes(OLD_PALETTE)
    owned_paths.vouch(str(picture))
    return picture, palette


def refusal_at_palette(picture, palette, *, refuse_restore=False):
    attempts = []
    told = []

    def windows_replace(source, destination):
        path = Path(destination)
        attempts.append(path)
        if path == palette:
            assert picture.read_bytes().startswith(PNG_SIGNATURE), "the PNG must already have landed"
            raise PermissionError(errno.EACCES, "fixture: palette reader holds the entry", destination)
        if refuse_restore and path == picture and palette in attempts:
            raise OSError(errno.EIO, "fixture: PNG restoration failed", destination)
        os.replace(source, destination)

    def windows_rename(source, destination):
        path = Path(destination)
        attempts.append(path)
        os.replace(source, destination)

    return attempts, told, (
        mock.patch.object(shared_replace, "_WINDOWS", True),
        mock.patch.object(shared_replace, "_windows_replace", side_effect=windows_replace),
        mock.patch.object(os, "rename", side_effect=windows_rename),
        mock.patch.object(shared_replace.time, "sleep"),
        mock.patch.object(shared_replace, "on_refused", told.append),
    )


def after_second_replacement_refused(image):
    from contextlib import ExitStack
    for with_png in (True, False):
        picture, palette = target("old-picture" if with_png else "new-picture", with_png)
        approval = sibling_files.Confirmation((sibling_files.observe(palette),))
        attempts, told, patches = refusal_at_palette(picture, palette)
        visible_during_encode = []
        orig_write_png = px._write_png

        def spy_write_png(out, texels, scale):
            visible_during_encode.append(picture.exists())
            return orig_write_png(out, texels, scale)

        with ExitStack() as stack:
            for p in patches:
                stack.enter_context(p)
            stack.enter_context(mock.patch.object(px, "_write_png", side_effect=spy_write_png))
            try:
                px.export("Tiles", image, str(picture), 2, str(palette), approval)
            except shared_replace.Refused as error:
                failed_path = getattr(error, "export_failed_path", None)
                picture_saved = getattr(error, "export_picture_saved", False)
            else:
                raise AssertionError("refusal at palette publication was swallowed")
        if with_png:
            png_restored = (picture.read_bytes() == OLD_PNG and attempts[-1] == picture
                            and (owned_paths._GUARD is None or not owned_paths.owned(str(picture))))
        else:
            png_restored = not picture.exists()
        checks[picture.parent.name] = (
            attempts[0] == picture and palette in attempts
            and [Path(p) for p in told] == [palette]
            and Path(failed_path) == palette and picture_saved is False
            and visible_during_encode == [with_png]
            and png_restored
            and palette.read_bytes() == OLD_PALETTE
            and not list(picture.parent.glob("*.part")))

    # Brand-new PNG + brand-new palette: failure after PNG publication removes BOTH files cleanly.
    new_png, new_gpl = target("new-pair", with_png=False)
    new_gpl.unlink()
    orig_publish = px._Output.publish

    def fail_new_palette(output, also_verify=None):
        if Path(output.destination.path) == new_gpl:
            assert new_png.exists(), "the PNG must have landed before palette publication"
            raise OSError(errno.EIO, "fixture: new palette publish failed", output.destination.path)
        return orig_publish(output, also_verify=also_verify)

    with mock.patch.object(px._Output, "publish", autospec=True, side_effect=fail_new_palette):
        try:
            px.export("Tiles", image, str(new_png), 2, str(new_gpl))
        except OSError as error:
            new_pair_failed = getattr(error, "export_failed_path", None)
            new_pair_saved = getattr(error, "export_picture_saved", True)
        else:
            raise AssertionError("new palette failure was swallowed")
    checks["new_pair_rollback_leaves_neither_file"] = (
        Path(new_pair_failed) == new_gpl and new_pair_saved is False
        and not new_png.exists() and not new_gpl.exists()
        and not list(new_png.parent.glob("*.part")))

    # Exercise the real operator report + refused-save card when palette replacement fails after PNG lands.
    obj, _node = mesh_with_image("Palette refusal operator", image)
    bpy.context.view_layer.objects.active = obj
    picture, palette = target("operator-palette-refusal", with_png=False)
    palette.unlink()
    assert bpy.ops.angelo.pixel_art_export(filepath=str(picture), scale=1, write_palette=True) == {"FINISHED"}
    old_png_bytes = picture.read_bytes()
    old_palette_bytes = palette.read_bytes()
    attempts, told, patches = refusal_at_palette(picture, palette)
    message = ""
    with ExitStack() as stack:
        for p in patches:
            stack.enter_context(p)
        try:
            bpy.ops.angelo.pixel_art_export(filepath=str(picture), scale=2, write_palette=True)
        except RuntimeError as error:
            message = str(error)
    checks["operator_palette_refusal_rolls_back_and_notifies_card"] = (
        f"Couldn't save the Pixel Art export for {palette.name}." in message
        and f"Saved {picture.name}" not in message
        and [Path(p) for p in told] == [palette]
        and picture.read_bytes() == old_png_bytes
        and owned_paths.owned(str(picture))
        and palette.read_bytes() == old_palette_bytes
        and not list(picture.parent.glob("*.part")))

    # Fresh PNG race: a file arriving at the exclusive filesystem primitive itself (os.link on POSIX,
    # os.rename on Windows) must fail atomically without falling back to os.replace.
    arrived_png, arrived_gpl = target("fresh-png-arrived", with_png=False)
    approval = sibling_files.Confirmation((sibling_files.observe(arrived_gpl),))
    primitive_name = "rename" if os.name == "nt" else "link"
    real_primitive = getattr(os, primitive_name)
    real_replace = os.replace
    primitive_calls = []

    def arrive_at_primitive(src, dst, *args, **kwargs):
        if Path(dst) == arrived_png and not primitive_calls:
            primitive_calls.append(Path(dst))
            assert not arrived_png.exists()
            arrived_png.write_bytes(b"arrived at syscall")
        return real_primitive(src, dst, *args, **kwargs)

    def forbid_replace_on_arrived(src, dst, *args, **kwargs):
        if Path(dst) == arrived_png:
            raise AssertionError("fresh PNG publish must not fall back to os.replace")
        return real_replace(src, dst, *args, **kwargs)

    with mock.patch.object(os, primitive_name, side_effect=arrive_at_primitive), \
            mock.patch.object(os, "replace", side_effect=forbid_replace_on_arrived):
        try:
            px.export("Tiles", image, str(arrived_png), 2, str(arrived_gpl), approval)
        except sibling_files.EntryChanged:
            arrived_refused = True
        else:
            arrived_refused = False
    checks["fresh_png_arrived_file_not_overwritten"] = (
        primitive_calls == [arrived_png] and arrived_refused
        and arrived_png.read_bytes() == b"arrived at syscall"
        and arrived_gpl.read_bytes() == OLD_PALETTE
        and not list(arrived_png.parent.glob("*.part")))


def native_descriptor_count_flat_across_reexports(image):
    import _bpy
    guard = getattr(_bpy, "_angelo_guard", None)
    if os.name == "posix":
        assert owned_paths._GUARD is not None and guard is owned_paths._GUARD, "native guard is required on POSIX"
        assert owned_paths._OWN is not None, "native own_path is required on POSIX"
        assert px._RETIRE_FILES is not None, "native retire_owned_files is required on POSIX"
        fd_dir = "/dev/fd" if sys.platform == "darwin" else "/proc/self/fd"
        assert os.path.isdir(fd_dir), f"descriptor directory {fd_dir} is required on POSIX"

        def count_fds():
            count = len(os.listdir(fd_dir))
            assert isinstance(count, int) and count > 0, f"invalid fd count: {count}"
            return count
    else:
        count_fds = None

    folder = OUT / "fd-flat"
    folder.mkdir()
    picture = folder / "tiles.png"
    palette = folder / "tiles.gpl"
    owned_paths.vouch(str(picture))
    px.export("Tiles", image, str(picture), 2, str(palette))
    assert owned_paths.owned(str(palette))

    before = count_fds() if count_fds else None

    # (a) 50 consecutive paired re-exports (Angelo owns palette and replaces it unasked).
    for _ in range(50):
        px.export("Tiles", image, str(picture), 2, str(palette))
    after_50 = count_fds() if count_fds else None
    owned_after_50 = owned_paths.owned(str(palette))

    # (b) 20 external delete/replace cycles between exports (10 deletes + 10 external replacements).
    for i in range(10):
        picture.unlink()
        palette.unlink()
        px.export("Tiles", image, str(picture), 2, str(palette))
    for i in range(10):
        ext_png = folder / f"ext-{i}.png"
        ext_gpl = folder / f"ext-{i}.gpl"
        ext_png.write_bytes(OLD_PNG)
        ext_gpl.write_bytes(OLD_PALETTE)
        ext_png.replace(picture)
        ext_gpl.replace(palette)
        approval = sibling_files.Confirmation((sibling_files.observe(palette),))
        px.export("Tiles", image, str(picture), 2, str(palette), approval)
    after_20_external = count_fds() if count_fds else None
    owned_after_ext = owned_paths.owned(str(palette))

    # (c) 20 refused exports (10 palette-refused + 10 PNG-refused): assert every refusal actually raised Refused.
    real_replace = shared_replace.replace

    def refuse_target(victim):
        def _fail(source, target, *args, **kwargs):
            if Path(target) == victim:
                raise shared_replace.Refused(errno.EACCES, "fixture: held", target)
            return real_replace(source, target, *args, **kwargs)
        return _fail

    refused_count = 0
    for victim in (palette, picture):
        for _ in range(10):
            with mock.patch.object(shared_replace, "replace", side_effect=refuse_target(victim)):
                try:
                    px.export("Tiles", image, str(picture), 2, str(palette))
                except shared_replace.Refused:
                    refused_count += 1
                else:
                    raise AssertionError(f"expected Refused for {victim.name}")
    assert refused_count == 20, f"expected 20 refusals, got {refused_count}"
    after_20_refused = count_fds() if count_fds else None
    owned_after_refused = owned_paths.owned(str(palette))

    # (d) 200 distinct live exports (400 live owned files) + re-export one pair + external unlink batch reap.
    many_dir = folder / "many-live"
    many_dir.mkdir()
    owned_paths.vouch(str(many_dir), folder=True)
    many_pairs = []
    for i in range(200):
        mp = many_dir / f"asset-{i:03d}.png"
        mg = many_dir / f"asset-{i:03d}.gpl"
        px.export("Tiles", image, str(mp), 1, str(mg))
        many_pairs.append((mp, mg))
    before_many_reexport = count_fds() if count_fds else None
    px.export("Tiles", image, str(many_pairs[0][0]), 1, str(many_pairs[0][1]))
    after_many_reexport = count_fds() if count_fds else None
    all_many_owned = all(owned_paths.owned(str(mp)) and owned_paths.owned(str(mg)) for mp, mg in many_pairs)
    for mp, mg in many_pairs:
        mp.unlink()
        mg.unlink()
    px.export("Tiles", image, str(picture), 2, str(palette))
    after_many_cleanup = count_fds() if count_fds else None

    dir_refused = True
    if os.name == "posix":
        sub = folder / "owned-sub"
        sub.mkdir()
        sub_stat = os.lstat(sub)
        assert owned_paths.own(str(sub))
        dir_refused = (guard.retire_owned_file(sub_stat.st_dev, sub_stat.st_ino) is False
                       and guard.retire_owned_files([(sub_stat.st_dev, sub_stat.st_ino)]) == [])
        sub.rmdir()
        assert guard.retire_owned_directory(str(sub), sub_stat.st_dev, sub_stat.st_ino) is True

    after_dir_cleanup = count_fds() if count_fds else None
    print(f"FD_COUNTS: before={before} after_50_ok={after_50} after_20_external={after_20_external} "
          f"after_20_refused={after_20_refused} before_200_reexport={before_many_reexport} "
          f"after_200_reexport={after_many_reexport} after_200_cleanup={after_many_cleanup} "
          f"after_dir_cleanup={after_dir_cleanup} refused_count={refused_count} "
          f"owned_50={owned_after_50} owned_ext={owned_after_ext} owned_refused={owned_after_refused} "
          f"all_200_owned={all_many_owned}")
    checks["native_descriptors_flat_across_reexports_and_refusals"] = (
        owned_after_50 and owned_after_ext and owned_after_refused and all_many_owned and dir_refused
        and refused_count == 20
        and (count_fds is None or (after_50 == before and after_20_external == before
                                   and after_20_refused == before
                                   and after_many_reexport == before_many_reexport
                                   and after_many_cleanup == before and after_dir_cleanup == before)))


def mesh_with_image(name, image):
    mesh = bpy.data.meshes.new(name)
    corners = ((0, 0), (1, 0), (1, 1), (0, 1))
    mesh.from_pydata([(u, v, 0) for u, v in corners], [], [(0, 1, 2, 3)])
    uv = mesh.uv_layers.new(name=pixel_art.UV_MAP)
    uv.active_render = True
    for corner, point in zip(uv.uv, corners):
        corner.vector = point
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.collection.objects.link(obj)
    material = bpy.data.materials.new(name)
    nodes = material.node_tree.nodes
    node = nodes.new("ShaderNodeTexImage")
    node.image = image
    node.interpolation = "Closest"
    material.node_tree.links.new(node.outputs["Color"], nodes["Principled BSDF"].inputs["Base Color"])
    nodes.active = node
    mesh.materials.append(material)
    return obj, node


def hard_links_refused_before_reservation(image):
    def contents(folder):
        files = {}
        for path in folder.iterdir():
            stat = path.stat()
            files[path.name] = (path.read_bytes(), stat.st_dev, stat.st_ino, stat.st_nlink)
        return files

    obj, _node = mesh_with_image("Hard-linked outputs", image)
    bpy.context.view_layer.objects.active = obj
    for label, link_png, paired in (("linked-png", True, False), ("linked-png-with-palette", True, True),
                                    ("linked-palette", False, True)):
        picture, palette = target(label, with_png=link_png)
        linked = picture if link_png else palette
        if link_png and paired:
            palette.unlink()
        alias = linked.with_stem("alias")
        os.link(linked, alias)
        before = contents(linked.parent)
        assert before[linked.name] == before[alias.name] and before[linked.name][-1] == 2
        message = ""
        with mock.patch.object(sibling_files, "reserve", side_effect=AssertionError("a path was reserved")):
            try:
                bpy.ops.angelo.pixel_art_export(filepath=str(picture), scale=2, write_palette=paired)
            except RuntimeError as error:
                message = str(error)
        checks[label] = (f"Cannot replace {linked.name} because it has multiple hard links." in message
                         and before == contents(linked.parent))


def rgba_bytes(values):
    return np.rint(np.clip(values, 0, 1) * 255).astype(np.uint8)


def check_colour_reads(label, image, expected):
    obj, _node = mesh_with_image(label, image)
    bpy.context.view_layer.objects.active = obj
    bpy.context.view_layer.update()
    path = OUT / (label + ".png")
    owned_paths.vouch(str(path))
    assert bpy.ops.angelo.pixel_art_export(filepath=str(path)) == {"FINISHED"}
    saved = bpy.data.images.load(str(path), check_existing=False)
    assert tuple(saved.size) == tuple(image.size)
    actual = np.empty(expected.size, dtype=np.float32)
    saved.pixels.foreach_get(actual)
    actual = rgba_bytes(actual.reshape(expected.shape))
    checks[label + "_png"] = np.array_equal(actual, expected)

    assert bpy.ops.angelo.pixel_art_check() == {"FINISHED"}
    receipt = json.loads(bpy.context.window_manager.angelo_pixel_art_receipt)
    opaque = expected[..., 3] > 127
    palette = {"#" + rgb.tobytes().hex() for rgb in expected[opaque, :3]}
    lines = path.with_suffix(".gpl").read_text(encoding="utf-8").splitlines()
    checks[label + "_palettes"] = (receipt["image_uid"] == image.session_uid
                                  and receipt["texels_painted"] == int(np.count_nonzero(opaque))
                                  and set(receipt["sampled_colours"]) == palette
                                  and {line.split()[-1] for line in lines[4:]} == palette)

    bpy.context.tool_settings.image_paint.palette = bpy.data.palettes.new(label + " Picks")
    width, height = image.size
    canvas = paint.TexelCanvas(image, repeat=False)
    picked = np.empty_like(expected[..., :3])
    for y, x in np.ndindex(height, width):
        hit = canvas.hit(((x + 0.5) / width, (y + 0.5) / height))
        paint.take(bpy.context, canvas.read(hit))
        picked[y, x] = rgba_bytes(paint.ink(bpy.context))
    checks[label + "_pick"] = np.array_equal(picked, actual[..., :3])


def shared_colour_reads():
    # r4: a non-sRGB byte canvas must be interpreted before quantization. Use two input gamuts and distinct texels.
    stored = np.array([[[31, 81, 122, 255], [93, 27, 204, 191], [35, 137, 88, 64]],
                       [[167, 123, 40, 207], [20, 29, 77, 255], [48, 192, 216, 223]]], dtype=np.uint8)
    straight_float = np.array([[[0.03, 0.30, 0.45, 1], [0.78, 0.18, 1.10, 0.8], [0.26, 0.09, 0.53, 0.25]],
                               [[0.13, 0.39, 0.97, 0.25], [0.003, 0.51, 0.26, 1], [0.7, 0.013, 0.2, 0.625]]],
                              dtype=np.float32)
    cases = (
        ("linear-rec709-byte", "Linear Rec.709", Color.from_rec709_linear_to_scene_linear, False, False),
        ("linear-rec2020-byte", "Linear Rec.2020", Color.from_rec2020_linear_to_scene_linear, False, False),
        ("srgb-byte", None, None, False, False),
        ("byte-data", None, None, False, True),
        ("float-colour", None, None, True, False),
        ("float-data", None, None, True, True),
    )
    for label, space, to_linear, floating, data in cases:
        straight = straight_float if floating else stored.astype(np.float32) / 255
        height, width, _channels = straight.shape
        image = bpy.data.images.new(label, width, height, alpha=True, float_buffer=floating, is_data=data)
        values = straight.copy()
        if floating:
            values[..., :3] *= values[..., 3:4]
        elif space is not None:
            image.colorspace_settings.name = space
            assert image.colorspace_settings.name == space
        elif not data:
            color_spaces.mark_srgb(image.colorspace_settings)
        assert image.is_float == floating and image.colorspace_settings.is_data == data
        image.pixels.foreach_set(values.ravel())

        expected = rgba_bytes(straight)
        if to_linear is not None:
            for y, x in np.ndindex(height, width):
                color = to_linear(Color(straight[y, x, :3]))
                expected[y, x, :3] = rgba_bytes(tuple(color.from_scene_linear_to_srgb()))
            assert not np.array_equal(expected[..., :3], stored[..., :3])
        elif floating and not data:
            # Independently reproduce the former float export's working-space conversion and sRGB curve.
            for y, x in np.ndindex(height, width):
                color = Color(straight[y, x, :3]).from_scene_linear_to_rec709_linear()
                linear = np.clip(tuple(color), 0, 1)
                srgb = np.where(linear <= 0.0031308, linear * 12.92, 1.055 * linear ** (1 / 2.4) - 0.055)
                expected[y, x, :3] = rgba_bytes(srgb)
        check_colour_reads(label, image, expected)


def rollback_failure_is_reported(image):
    from contextlib import ExitStack
    picture, palette = target("restore-refused", with_png=False)
    palette.unlink()
    px.export("Tiles", image, str(picture), 1, str(palette))   # Set up an Angelo-created palette.
    previous = picture.read_bytes()
    obj, _node = mesh_with_image("Restore refused", image)
    bpy.context.view_layer.objects.active = obj
    attempts, _told, patches = refusal_at_palette(picture, palette, refuse_restore=True)
    with ExitStack() as stack:
        for p in patches:
            stack.enter_context(p)
        try:
            bpy.ops.angelo.pixel_art_export(filepath=str(picture), scale=2)
        except RuntimeError as error:
            message = str(error)
        else:
            message = ""
    leftovers = list(picture.parent.glob("*.part"))
    checks["restore_failure_names_outputs_and_keeps_the_previous_png"] = (
        attempts[0] == picture and palette in attempts and attempts[-1] == picture
        and "Couldn't restore or clean up the Pixel Art export" in message
        and picture.name in message and palette.name in message and len(leftovers) == 1
        and leftovers[0].name in message and leftovers[0].read_bytes() == previous)

    # Second-actor concurrent edit at PNG between PNG publish and palette failure must not be clobbered.
    concurrent_png, concurrent_gpl = target("concurrent-png-edit", with_png=True)
    approval = sibling_files.Confirmation((sibling_files.observe(concurrent_gpl),))
    real_replace = shared_replace.replace

    def interloper_then_refuse(source, destination, *args, **kwargs):
        if Path(destination) == concurrent_gpl:
            other = concurrent_png.parent / "other.png"
            other.write_bytes(b"concurrent actor png")
            other.replace(concurrent_png)
            raise shared_replace.Refused(errno.EACCES, "fixture: palette held", destination)
        return real_replace(source, destination, *args, **kwargs)

    with mock.patch.object(shared_replace, "replace", side_effect=interloper_then_refuse):
        try:
            px.export("Tiles", image, str(concurrent_png), 2, str(concurrent_gpl), approval)
        except px.RecoveryFailed as error:
            left = list(concurrent_png.parent.glob("*.part"))
            checks["second_actor_png_not_clobbered_by_rollback"] = (
                concurrent_png.read_bytes() == b"concurrent actor png"
                and concurrent_gpl.read_bytes() == OLD_PALETTE
                and len(left) == 1 and left[0].read_bytes() == OLD_PNG
                and str(concurrent_png) in error.paths and str(left[0]) in error.paths)
        else:
            checks["second_actor_png_not_clobbered_by_rollback"] = False


def failed_removal_is_reported(image):
    picture, palette = target("new-palette-kept")
    palette.unlink()
    remove = shared_replace.remove
    publish_new = shared_replace.publish_new
    tripped = [False]

    def cannot_remove(path, **kwargs):
        if Path(path) == palette:
            raise OSError(errno.EACCES, "fixture: cleanup cannot remove the new palette", path)
        return remove(path, **kwargs)

    # New palettes stage to a .part file and publish to `palette` during colours.publish(); fail once right
    # after `palette` lands on disk (works on both POSIX os.link+os.unlink and Windows os.rename) so rollback
    # must reconcile `palette`, hit `cannot_remove`, and report RecoveryFailed.
    def fail_after_palette_publish(source, destination, *args, **kwargs):
        result = publish_new(source, destination, *args, **kwargs)
        if not tripped[0] and Path(destination) == palette and palette.is_file():
            tripped[0] = True
            raise OSError(errno.EIO, "fixture: publish fault after palette appeared", source)
        return result

    with mock.patch.object(shared_replace, "publish_new", side_effect=fail_after_palette_publish), \
            mock.patch.object(shared_replace, "remove", side_effect=cannot_remove):
        try:
            px.export("Tiles", image, str(picture), 2, str(palette))
        except px.RecoveryFailed as error:
            checks["new_palette_cleanup_failure_names_the_file"] = (
                str(palette) in error.failures and picture.read_bytes() == OLD_PNG
                and palette.is_file() and not list(picture.parent.glob("*.part")))
        else:
            checks["new_palette_cleanup_failure_names_the_file"] = False


def refuses_before_a_reservation():
    picture = OUT / "unreadable.png"
    # A lazy file Image can exist without any buffer. Use an independent test double for the oversize boundary
    # so the fixture does not allocate the giant texture it expects to be refused.
    image = bpy.data.images.new("Unloaded", 1, 1)
    image.source = 'FILE'
    image.filepath = str(OUT / "missing.png")
    with mock.patch.object(sibling_files, "reserve", side_effect=AssertionError("a path was reserved")):
        for label, source, expected in (("empty_buffer", image, px.UnreadableImage),
                                        ("over_area_budget", SimpleNamespace(size=(8192, 4096)), px.TooLarge)):
            try:
                px.export("Tiles", source, str(picture), 1, str(picture.with_suffix(".gpl")))
            except expected:
                checks[label] = not picture.exists()
            else:
                checks[label] = False


def source_identity(image):
    obj, node = mesh_with_image("Pinned source", image)
    other = bpy.data.images.new("Other texture", 4, 4)
    alternate, _node = mesh_with_image("Other object", other)
    bpy.context.view_layer.objects.active = alternate
    pick = OUT / "pinned.png"
    owned_paths.vouch(str(pick))
    args = dict(source_object_uid=obj.session_uid, source_image_uid=image.session_uid, write_palette=False)
    bpy.ops.angelo.pixel_art_export(filepath=str(pick), **args)
    receipt = json.loads(bpy.context.window_manager.angelo_pixel_art_receipt)
    checks["pinned_source_ignores_another_active_texture"] = receipt["object"] == obj.name and receipt["size"] == list(image.size)

    # Review r2bc (c) S1: Make numbers its map (PixelArt.001) when an attribute holds the name; Export follows the
    # texture's UV Map node rather than the literal name.
    numbered, numbered_node = mesh_with_image("Numbered map", image)
    numbered.data.uv_layers[0].name = "PixelArt.001"
    numbered.data.uv_layers.new(name="Detail UV").active_render = True
    tree = numbered_node.id_data   # The material's node tree.
    mapping = tree.nodes.new("ShaderNodeUVMap")
    mapping.uv_map = "PixelArt.001"
    reroute = tree.nodes.new("NodeReroute")   # Through a reroute, as an artist may tidy the shader.
    tree.links.new(mapping.outputs["UV"], reroute.inputs[0])
    tree.links.new(reroute.outputs[0], numbered_node.inputs["Vector"])
    pick = OUT / "numbered.png"
    owned_paths.vouch(str(pick))
    bpy.ops.angelo.pixel_art_export(filepath=str(pick), source_object_uid=numbered.session_uid,
                                    source_image_uid=image.session_uid, write_palette=False)
    receipt = json.loads(bpy.context.window_manager.angelo_pixel_art_receipt)
    checks["numbered_pixel_art_map_exports"] = receipt["object"] == numbered.name and pick.exists()

    for label, change in (("reassigned_image", lambda: setattr(node, "image", other)),
                          ("removed_object", lambda: bpy.data.objects.remove(obj, do_unlink=True))):
        change()
        refused = OUT / (label + ".png")
        owned_paths.vouch(str(refused))
        try:
            bpy.ops.angelo.pixel_art_export(filepath=str(refused), **args)
        except RuntimeError as error:
            checks[label] = "The mesh or its Pixel Art texture changed" in str(error) and not refused.exists()
        else:
            checks[label] = False


def palette_bands():
    count = px.COLOUR_BAND + 3
    rgba = np.empty((1, count, 4), dtype=np.uint8)
    rgba[:] = (12, 96, 30, 255)
    rgba[0, -3:] = ((90, 160, 10, 127), (45, 56, 61, 128), (12, 96, 30, 255))
    out = io.BytesIO()
    px._write_palette(out, "Swatches", rgba)
    lines = out.getvalue().decode("utf-8").splitlines()
    checks["palette_deduplicates_across_bands_and_uses_opaque_texels"] = (
        lines[:4] == ["GIMP Palette", "Name: Swatches", "Columns: 8", "#"]
        and [line.split()[-1] for line in lines[4:]] == ["#2d383d", "#0c601e"])


error = None
try:
    assert bpy.app.background and "--factory-startup" in sys.argv
    if not hasattr(bpy.types.WindowManager, "angelo_pixel_art_receipt"):   # The add-on is not enabled under
        bpy.types.WindowManager.angelo_pixel_art_receipt = bpy.props.StringProperty(   # --factory-startup.
            options={"SKIP_SAVE", "HIDDEN"})
    for cls in (px.ANGELO_OT_pixel_art_export, pixel_art_ui.ANGELO_OT_pixel_art_check):
        if not hasattr(bpy.types, cls.__name__):
            bpy.utils.register_class(cls)
    image = bpy.data.images.new("Tiles", 19, 11, alpha=True)
    hard_links_refused_before_reservation(image)
    after_second_replacement_refused(image)
    rollback_failure_is_reported(image)
    failed_removal_is_reported(image)
    native_descriptor_count_flat_across_reexports(image)
    refuses_before_a_reservation()
    source_identity(image)
    palette_bands()
    shared_colour_reads()
except Exception:
    error = traceback.format_exc()
finally:
    success = error is None and bool(checks) and all(checks.values())
    REPORT.write_text(json.dumps({"success": success, "checks": checks, "error": error}, indent=2), encoding="utf-8")
assert success, error or [name for name, passed in checks.items() if not passed]
