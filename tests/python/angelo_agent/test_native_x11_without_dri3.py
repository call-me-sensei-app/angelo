# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""On an X server without DRI3 (Xvfb, Xvnc, xrdp's Xorg), Vulkan presents with a device that can: Mesa's GPU drivers
present to X11 only through DRI3 and, without it, send a DRI3 request that makes libxcb end Blender's own connection,
so they are left out and Mesa's CPU driver or another vendor's still presents. And an X11 message box, which waits for
a click, also says its text on the terminal, so a display nobody watches never shows a silent hang.

Source-level: lane D's AMD leg proves it under Xvfb on the GPU (2.2.0, V620, RADV Mesa 25.2.8: the session ended
before the first frame; OpenGL capped at 3.3 by the image's own Mesa showed "Unsupported hardware" and waited).
"""
import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
GHOST = ROOT / "intern/ghost/intern"


def _active(name):
    source = (GHOST / name).read_text(encoding="utf-8")
    source = re.sub(r"/\*.*?\*/", "", source, flags=re.S)
    return re.sub(r"//[^\n]*", "", source)


def _function(source, signature):
    start = source.index(signature)
    body = source.index("{", source.index(")", start))
    depth, i = 0, body
    while True:
        depth += {"{": 1, "}": -1}.get(source[i], 0)
        if depth == 0:
            return source[body:i + 1]
        i += 1


class VulkanWithoutDri3(unittest.TestCase):
    def setUp(self):
        self.source = _active("GHOST_ContextVK.cc")

    def test_the_rule_is_mesas_gpu_drivers_never_its_cpu_one(self):
        rule = _function(self.source, "static bool presents_only_through_dri3(")
        self.assertIn("VK_PHYSICAL_DEVICE_TYPE_CPU", rule)
        self.assertRegex(rule, r'driverInfo,\s*"Mesa ",\s*5\)\s*==\s*0')
        # A rule on one vendor or one driver would leave the others to end the session.
        self.assertNotRegex(rule, r"VK_DRIVER_ID_|vendorID|deviceID|RADV|radv")

    def test_selection_leaves_those_devices_out_only_without_dri3(self):
        select = _function(self.source, "bool select_physical_device(")
        self.assertRegex(select, r"if \(x11_without_dri3 && presents_only_through_dri3\(device_vk\)\)\s*\{[^}]*continue;")

    def test_the_server_is_asked_on_x11_and_the_answer_reaches_selection(self):
        query = re.search(r"x11_without_dri3 = !XQueryExtension\(\s*display_,\s*\"DRI3\"", self.source)
        self.assertIsNotNone(query, "the X server is never asked for DRI3")
        guard = self.source.rindex("if (", 0, query.start())
        self.assertIn("platform_ == GHOST_kVulkanPlatformX11", self.source[guard:query.start()])
        self.assertRegex(self.source[query.end():],
                         r"^[\s\S]*?select_physical_device\(\s*preferred_device_,\s*required_device_extensions,\s*"
                         r"x11_without_dri3\)")


class MessageBoxSaysItsText(unittest.TestCase):
    def test_the_text_reaches_stderr_before_the_box_waits(self):
        box = _function(_active("GHOST_SystemX11.cc"), "GHOST_TSuccess GHOST_SystemX11::showMessageBox(")
        said = re.search(r"fprintf\(stderr,[^;]*title,\s*message", box)
        self.assertIsNotNone(said, "the message box never writes its text to stderr")
        self.assertLess(said.start(), box.index("XNextEvent"))


if __name__ == "__main__":
    unittest.main()
