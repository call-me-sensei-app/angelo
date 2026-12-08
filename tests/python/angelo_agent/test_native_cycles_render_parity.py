# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Cycles renders like Blender by default (doc/angelo/render_engines.rst, "Cycles renders like Blender"). No Blender:
Cycles' add-on, sync and session are read as source.

The pixels themselves are pinned by the render tests' reference images (``ctest -R cycles_``); this pins the contract
around them:

* The denoiser-coupled early stop is an explicit setting, off by default, in every layer that carries it (the add-on
  property, the Integrator socket) and synced for final renders only. The session changes the adaptive sampling only
  inside that setting's branch, and nothing else (an environment variable, a build flag) turns it on.
* Path termination keeps Blender's continuation probability, the shadow-ray setup draws no Russian-roulette number
  of its own, and the ray offset off a triangle always runs Blender's self-intersection test.
* A change made from Python tags the scene (the property's update callback), so it reaches a Persistent Data render.
  What the setting does when on is unit tested in C++ (``intern/cycles/test/integrator_denoise_early_stop_test.cpp``).
* The setting's label and tooltip are in Angelo's catalogue (``sources.EXTRA_MSGIDS``), since Blender's has neither.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
CYCLES = ROOT / "intern/cycles"
sys.path.insert(0, str(ROOT / "scripts/angelo"))
from i18n import sources  # noqa: E402

PROPERTY = "use_denoise_early_stop"


def read(relative):
    return (CYCLES / relative).read_text(encoding="utf-8")


def strip_comments(code):
    return re.sub(r"/\*.*?\*/|//[^\n]*", "", code, flags=re.S)


def function_body(code, signature):
    """The braces-balanced body of the first C++ function whose definition starts with ``signature``."""
    start = code.index(signature)
    open_brace = code.index("{", start)
    depth = 0
    for index in range(open_brace, len(code)):
        depth += {"{": 1, "}": -1}.get(code[index], 0)
        if depth == 0:
            return code[open_brace + 1:index]
    raise AssertionError("unbalanced " + signature)


def property_call():
    module = ast.parse(read("blender/addon/properties.py"))
    for node in ast.walk(module):
        if isinstance(node, ast.AnnAssign) and getattr(node.target, "id", None) == PROPERTY:
            return node.annotation
    raise AssertionError(PROPERTY + " is not a Cycles property")


def keyword(call, name):
    return ast.literal_eval(next(k.value for k in call.keywords if k.arg == name))


class OptInTests(unittest.TestCase):
    def test_the_property_is_off_by_default(self):
        call = property_call()
        self.assertEqual(call.func.id, "BoolProperty")
        self.assertIs(keyword(call, "default"), False)

    def test_the_integrator_socket_is_off_by_default(self):
        self.assertIn('SOCKET_BOOLEAN(use_denoise_early_stop, "Use Denoise Early Stop", false);',
                      read("scene/integrator.cpp"))

    def test_sync_sets_it_for_final_renders_only(self):
        sync = strip_comments(read("blender/sync.cpp"))
        calls = re.findall(r"set_use_denoise_early_stop\(([^;]*)\);", sync)
        self.assertEqual(len(calls), 1, calls)
        self.assertRegex(calls[0], r"^!preview && get_boolean\(cscene, \"use_denoise_early_stop\"\)\)?$")

    def test_the_session_changes_adaptive_sampling_only_behind_the_setting(self):
        session = strip_comments(read("session/session.cpp"))
        update = function_body(session, "RenderWork Session::run_update_for_next_iteration()")
        self.assertNotIn("getenv", update)
        branch = re.search(r"if \(scene->integrator->get_use_denoise_early_stop\(\)\) \{\s*"
                           r"apply_denoise_early_stop\(adaptive_sampling, denoise_params\);\s*\}", update)
        self.assertIsNotNone(branch, "the early stop must be applied only inside the setting's branch")
        between = update[update.index("get_adaptive_sampling()"):update.index("set_adaptive_sampling(")]
        outside = between.replace(branch.group(0), "")
        self.assertNotRegex(outside, r"adaptive_sampling\.\w+\s*=", "adaptive sampling changed outside the setting")
        self.assertEqual(session.count("apply_denoise_early_stop("), 2)  # its definition and the one call

    def test_nothing_else_turns_it_on(self):
        # The policy and the code that applies it read no environment variable (R2 turned it on unless
        # CYCLES_DISABLE_DENOISE_ADAPTIVE was set); other diagnostics elsewhere in Cycles are not this feature's.
        session = strip_comments(read("session/session.cpp"))
        for name, body in (("apply_denoise_early_stop", function_body(
                               session, "void Session::apply_denoise_early_stop(")),
                           ("denoise_early_stop.cpp", strip_comments(read("integrator/denoise_early_stop.cpp")))):
            with self.subTest(code=name):
                self.assertNotIn("getenv", body)
        self.assertNotIn("CYCLES_DISABLE_DENOISE_ADAPTIVE", read("session/session.cpp"))

    def test_a_change_from_python_tags_the_scene(self):
        # A Python-defined property without an update callback tags nothing when a script sets it, so with
        # Persistent Data the next render would keep the old value.
        call = property_call()
        update = next(k.value for k in call.keywords if k.arg == "update")
        module = ast.parse(read("blender/addon/properties.py"))
        function = next(n for n in module.body if isinstance(n, ast.FunctionDef) and n.name == update.id)
        calls = [ast.unparse(n.func) for n in ast.walk(function) if isinstance(n, ast.Call)]
        self.assertIn("self.id_data.update_tag", calls)

    def test_the_policy_is_unit_tested(self):
        self.assertIn("integrator_denoise_early_stop_test.cpp", read("test/CMakeLists.txt"))
        self.assertIn("denoise_early_stop.cpp", read("integrator/CMakeLists.txt"))


class KernelTests(unittest.TestCase):
    def test_path_termination_keeps_blenders_continuation_probability(self):
        code = strip_comments(read("kernel/integrator/path_state.h"))
        body = function_body(code, "ccl_device_inline float path_state_continuation_probability(")
        self.assertTrue(body.rstrip().endswith("return min(sqrtf(reduce_max(fabs(throughput))), 1.0f);"), body)
        self.assertNotIn("bounce", body.split("Spectrum throughput")[1])

    def test_the_ray_offset_always_runs_blenders_self_intersection_test(self):
        # A triangle hit returns the unshifted origin only when the watertight self-test against that triangle
        # passes (an interior-barycentric shortcut is not equivalent after the object transform's round trip).
        code = strip_comments(read("kernel/integrator/shade_surface.h"))
        body = function_body(code, "ccl_device_forceinline float3 integrate_surface_ray_offset(")
        self.assertEqual(body.count("return ray_P;"), 2, body)
        self.assertNotRegex(body, r"sd->u\s*>")
        self.assertRegex(body, r"if \(ray_triangle_intersect_self\([^)]*\)\) \{\s*return ray_P;\s*\}\s*"
                               r"return ray_offset\(ray_P, sd->Ng\);\s*$")

    def test_shadow_rays_draw_no_russian_roulette_of_their_own(self):
        code = strip_comments(read("kernel/integrator/shade_surface.h"))
        self.assertNotIn("PRNG_LIGHT_TERMINATE", code)
        self.assertNotIn("light_tree_shadow_rr_threshold", strip_comments(read("kernel/data_template.h")))



class DenoisedResultTests(unittest.TestCase):
    """Deferred-items audit #136: the pass a render shows is denoised only when the denoise that made it succeeded. A
    denoiser fails rarely (out of memory, a device error), so the rule is pinned at the source: every place that marks
    a denoised result current takes it from that denoise's own return value, and nothing else sets it."""

    def test_the_denoised_result_is_the_denoisers_own_answer(self):
        code = strip_comments(read("integrator/path_trace.cpp"))
        sets = re.findall(r"render_state_\.has_denoised_result\s*=\s*([^;]+);", code)
        self.assertEqual(len([value for value in sets if value.strip() == "false"]), 2, sets)   # reset, full frame
        current = [value for value in sets if value.strip() != "false"]
        self.assertEqual(len(current), 2, sets)   # the progressive denoise and the full frame's
        for value in current:
            # The whole right-hand side is one denoise_buffer() call: nothing before or after it, so an earlier
            # success can't be kept (``... || has_denoised_result``, a ternary) once a later denoise fails.
            value = value.strip()
            self.assertTrue(value.startswith("denoiser_->denoise_buffer("), value)
            depth, end = 0, None
            for index, char in enumerate(value):
                depth += {"(": 1, ")": -1}.get(char, 0)
                if char == ")" and depth == 0:
                    end = index
                    break
            self.assertEqual(end, len(value) - 1, value)
        self.assertNotRegex(code, r"has_denoised_result\s*=\s*true")
        self.assertNotRegex(code, r"has_denoised_result\s*\|=")

    def test_a_gpu_denoise_succeeds_only_when_its_passes_are_delivered(self):
        # DenoiserGPU's answer is what the flag above takes: it may not end in an unconditional success; the copy of
        # its passes back from the denoiser device, and the denoiser device's recorded error, decide it. (Transfers
        # on other devices are outside it: doc/angelo/render_engines.rst states that limit.)
        code = strip_comments(read("integrator/denoiser_gpu.cpp"))
        body = function_body(code, "bool DenoiserGPU::denoise_buffer(")
        self.assertNotRegex(body, r"return true;\s*$")
        self.assertTrue(body.rstrip().endswith("return !denoiser_device->have_error();"), body[-200:])
        self.assertIn("!local_render_buffers.copy_from_device() || denoiser_device->have_error()", body)

class CatalogueTests(unittest.TestCase):
    def test_label_and_tooltip_are_in_angelos_catalogue(self):
        call = property_call()
        extra = {msgid for _context, msgid, _origin in sources.EXTRA_MSGIDS}
        for name in ("name", "description"):
            with self.subTest(text=name):
                self.assertIn(keyword(call, name), extra)


if __name__ == "__main__":
    unittest.main()
