# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Read the production bake writer's samples and native channel types independently."""

import suite_isolation  # noqa: F401

import struct
import tempfile
import unittest
from pathlib import Path

import numpy

from test_native_bake_maps import _unzip, read_png
from angelo_agent import bake_maps_extra as extra, bake_maps_write, job_store


def _png(path):
    width, height, depth, colour, rows, _chunks = read_png(path.read_bytes())
    channels = {0: 1, 2: 3, 4: 2, 6: 4}[colour]
    integers = rows.view(">u2") if depth == 16 else rows
    pixels = integers.reshape(height, width, channels)[::-1].astype(numpy.float64) / (2 ** depth - 1)
    return pixels, (f"uint{depth}",) * channels


def _exr(path):
    """The single-part ZIP scanline EXRs produced by the texture-set writer."""
    data = path.read_bytes()
    assert data[:4] == b"\x76\x2f\x31\x01"
    position, attributes = 8, {}
    while data[position]:
        end = data.index(b"\0", position)
        name = data[position:end]
        position = data.index(b"\0", end + 1) + 1   # Attribute type.
        size, = struct.unpack_from("<I", data, position)
        position += 4
        attributes[name] = data[position:position + size]
        position += size
    assert attributes[b"compression"] == b"\x03"
    x0, y0, x1, y1 = struct.unpack("<iiii", attributes[b"dataWindow"])
    width, height = x1 - x0 + 1, y1 - y0 + 1
    channel_list = attributes[b"channels"]
    channels, kinds = [], []
    channel_offset = 0
    while channel_list[channel_offset]:
        end = channel_list.index(b"\0", channel_offset)
        channels.append(channel_list[channel_offset:end].decode("ascii"))
        kind, _, x_sampling, y_sampling = struct.unpack_from("<iB3xii", channel_list, end + 1)
        assert (x_sampling, y_sampling) == (1, 1)
        kinds.append(kind)
        channel_offset = end + 17
    assert len(set(kinds)) == 1, f"Mixed channel types in {path.name}: {kinds}"
    sample_type, dtype = {0: ("uint", "<u4"), 1: ("half", "<f2"), 2: ("float", "<f4")}[kinds[0]]
    order = sorted(range(len(channels)), key=lambda index: "YRGBA".index(channels[index]))
    block_count = (height + 15) // 16
    offsets = struct.unpack_from(f"<{block_count}Q", data, position + 1)
    pixels = numpy.empty((height, width, len(channels)), dtype=dtype)
    for offset in offsets:
        y, size = struct.unpack_from("<iI", data, offset)
        row = y - y0
        lines = min(16, height - row)
        body = data[offset + 8:offset + 8 + size]
        raw_size = lines * len(channels) * width * pixels.itemsize
        raw = body if size == raw_size else _unzip(body)
        planar = numpy.frombuffer(raw, dtype=dtype).reshape(lines, len(channels), width)
        pixels[row:row + lines] = planar[:, order].transpose(0, 2, 1)
    return pixels[::-1], (sample_type,) * len(channels)


def read_baked_file(path):
    """Bottom-up pixels with every stored component and each channel's native sample type."""
    try:
        import OpenImageIO as oiio
    except ImportError:
        return _png(path) if path.suffix == ".png" else _exr(path)
    source = oiio.ImageInput.open(str(path))
    assert source is not None, f"Can't open {path.name}"
    try:
        spec = source.spec()
        formats = list(spec.channelformats) or [spec.format] * spec.nchannels
        pixels = source.read_image(0, 0, 0, spec.nchannels, "float")
        assert pixels is not None, f"Can't read {path.name}"
        return pixels.reshape(spec.height, spec.width, spec.nchannels)[::-1], tuple(map(str, formats))
    finally:
        source.close()


def srgb_decode(codes):
    return numpy.where(codes <= 0.04045, codes / 12.92, ((codes + 0.055) / 1.055) ** 2.4)


class BakeFileTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def write(self, sums, image_format, **settings):
        height, width, _ = next(iter(sums.values())).shape
        return bake_maps_write.write_set({
            "target": "Panel", "stem": "Panel", "tiles": [], "size": (width, height),
            "sums": {channel: [(None, values)] for channel, values in sums.items()}, "channels": list(sums),
            "folder": str(self.folder), "request": {"packing": "SEPARATE", "format": image_format, **settings},
        })

    def test_default_exr_keeps_signed_vectors_and_hdr_lighting_as_float32(self):
        vector = extra.node_channel("VECTOR", "Direction")
        light = extra.light_channel("COMBINED", ("EMIT",))
        vectors = numpy.array([[[-3.125, 0.03125, 2.5], [1.125, -0.625, 4.0]],
                               [[-7.25, -0.75, 0.0], [-6.0, 9.0, -2.25]]], dtype=numpy.float32)
        lights = numpy.array([[[66000, 120000, 0.125], [1000000, 5, 0]],
                              [[0.03125, 16, 79000], [1.0, 2.5, 32]]], dtype=numpy.float32)
        entries, facts = self.write({vector: vectors, light: lights}, "OPEN_EXR")
        self.assertNotIn("stored", facts)
        expected = {"Direction": vectors, "CombinedEmit": lights}
        self.assertEqual({entry["map"] for entry in entries}, expected.keys())
        for entry in entries:
            with self.subTest(map=entry["map"]):
                samples, types = read_baked_file(self.folder / entry["file"])
                self.assertEqual(types, ("float",) * 3)
                self.assertEqual(entry["depth"], 32)
                numpy.testing.assert_array_equal(samples, expected[entry["map"]])

        record = job_store.new_record("j1", "chat", "call", {"kind": "BAKE_MAPS"}, now=0)
        record.update(status="done", receipt={"outputs": entries})
        self.assertEqual(job_store.context_entry(record)["outputs"], entries)

    def test_explicit_exr_half_keeps_a_single_float_channel(self):
        channel = extra.node_channel("VALUE", "Mask")
        values = numpy.array([[[-0.5], [0.125], [2.0]]], dtype=numpy.float32)
        (entry,), _facts = self.write({channel: values}, "OPEN_EXR", depth=16)
        samples, types = read_baked_file(self.folder / entry["file"])
        self.assertEqual((entry["depth"], types), (16, ("half",)))
        numpy.testing.assert_array_equal(samples, values)

    def test_png_decoded_error_stays_within_quantization_for_large_signed_ranges(self):
        values = numpy.array([[[-0.94, 0.13, 0.825], [0.0, 0.74, -0.32]],
                              [[0.58, -0.83, 0.79], [-0.73, -0.5, 0.40]]], dtype=numpy.float64)
        values = (values * numpy.finfo(numpy.float32).max).astype(numpy.float32)
        signed = extra.node_channel("VECTOR", "LargeVector")
        light = extra.light_channel("COMBINED", ("EMIT",))
        for channel, depth, colour, settings in ((signed, 8, False, {}), (light, 16, True, {}),
                                                  (signed, 16, False, {"depth": 16})):
            with self.subTest(channel=channel, depth=depth), numpy.errstate(over="raise", invalid="raise"):
                (entry,), facts = self.write({channel: values}, "PNG", **settings)
                samples, types = read_baked_file(self.folder / entry["file"])
                self.assertEqual((entry["depth"], types), (depth, (f"uint{depth}",) * 3))
                stored = facts["stored"][entry["map"]]
                self.assertEqual(stored["offset"], float(values.min()))
                self.assertEqual(stored["scale"], float(values.max()) - float(values.min()))
                self.assertGreater(stored["scale"], float(numpy.finfo(numpy.float32).max))
                samples = samples.astype(numpy.float64)
                linear = srgb_decode(samples) if colour else samples
                decoded = linear * stored["scale"] + stored["offset"]
                # Half a code step, scaled by the largest slope of the inverse transfer, plus float32 arithmetic.
                slope = 2.4 / 1.055 if colour else 1.0   # A Python float: the bound is computed in float64.
                bound = stored["scale"] * slope * (0.5 / (2 ** depth - 1) + 4 * float(numpy.finfo(numpy.float32).eps))
                numpy.testing.assert_allclose(decoded, values, rtol=0, atol=bound)


if __name__ == "__main__":
    unittest.main()
