#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0+
#
# Copyright (C) 2026 Gildas Le Nadan
"""
Unit tests for steamos_wled_bridge.py, in two parts:

1. The pure helper functions - linear_from_delay(), apply_gamma(), and
   dial_response(). No dependency on threads, sockets, or the kernel
   module; exactly where several real bugs found while testing against
   actual hardware/Steam lived (a falsy-zero fallback silently
   replacing brightness_scale=0 with full brightness, gamma applied in
   the wrong direction, a curve shape steep at one end instead of the
   other).

2. Each EffectRenderer subclass's frame_at() method (the per-frame
   color computation, factored out of _run()'s loop specifically to
   make this possible without threads/sleep) against a header fixture
   that mirrors the kernel's ACTUAL sw_probe() initialization - see
   KERNEL_PROBE_DEFAULTS below. This exists because of a real
   regression: breath_level is never initialized by the kernel (stays
   0 until something writes it, unlike brightness_scale which starts
   at 255), and code that treated its untouched 0 the same as a
   deliberate brightness_scale=0 made breathe permanently black. These
   tests pin down that distinction so it can't silently break again.

run() itself (the blocking read loop) is not covered - meaningfully
testing that would need a real or simulated kernel module either way,
for much less payoff.

Run with:
    cd bridge && python3 -m unittest -v
"""

import math
import unittest

from steamos_wled_bridge import (
    DELAY_MIN,
    DELAY_MAX,
    EFFECT_MANUAL,
    GAMMA,
    apply_gamma,
    dial_response,
    linear_from_delay,
    BreathRenderer,
    PatrolRenderer,
    RainbowRenderer,
)


class TestLinearFromDelay(unittest.TestCase):
    def test_endpoints(self):
        self.assertEqual(linear_from_delay(DELAY_MIN, 1, 15), 1)
        self.assertEqual(linear_from_delay(DELAY_MAX, 1, 15), 15)

    def test_midpoint(self):
        mid = (DELAY_MIN + DELAY_MAX) / 2
        self.assertEqual(linear_from_delay(mid, 1, 15), 8)

    def test_reversed_direction(self):
        """Callers pass args in whichever order matches their effect's
        direction (e.g. patrol/rainbow: higher delay = slower)."""
        self.assertEqual(linear_from_delay(DELAY_MIN, 15, 1), 15)
        self.assertEqual(linear_from_delay(DELAY_MAX, 15, 1), 1)

    def test_clamps_out_of_range_delay(self):
        self.assertEqual(linear_from_delay(-5, 1, 15), 1)
        self.assertEqual(linear_from_delay(1000, 1, 15), 15)

    def test_none_falls_back_to_midpoint(self):
        mid = (DELAY_MIN + DELAY_MAX) / 2
        self.assertEqual(linear_from_delay(None, 1, 15), linear_from_delay(mid, 1, 15))


class TestApplyGamma(unittest.TestCase):
    """Forward gamma (exponent > 1) - corrects a *shape* that varies
    over time/space (a fade, a pulse envelope) so it doesn't look like
    it blinks. Should suppress low values relative to linear."""

    def test_endpoints(self):
        self.assertEqual(apply_gamma(0), 0)
        self.assertEqual(apply_gamma(1), 1)

    def test_suppresses_midrange_relative_to_linear(self):
        # This is the direction that makes a linear fade look smooth
        # instead of "popping on" - see PatrolRenderer's history.
        self.assertLess(apply_gamma(0.5), 0.5)

    def test_matches_configured_gamma(self):
        self.assertAlmostEqual(apply_gamma(0.5), 0.5 ** GAMMA)

    def test_monotonically_increasing(self):
        samples = [i / 100 for i in range(101)]
        outputs = [apply_gamma(s) for s in samples]
        self.assertEqual(outputs, sorted(outputs))


class TestDialResponse(unittest.TestCase):
    """Inverse gamma (exponent < 1) - corrects a static user-set dial
    (brightness_scale, breath_level), the OPPOSITE direction from
    apply_gamma(). Should boost low values relative to linear, since a
    plain linear fraction made everything below brightness_scale=55/255
    look completely black (see BreathRenderer's history)."""

    def test_endpoints(self):
        self.assertEqual(dial_response(0), 0)
        self.assertEqual(dial_response(1), 1)

    def test_zero_stays_zero_not_silently_replaced(self):
        # Regression guard for the specific bug: brightness_scale=0 was
        # getting turned into 255 (full brightness) by an `x or 255`
        # fallback upstream. That bug lived in the call sites, not in
        # this function, but this pins down the one behavior those call
        # sites must never contradict: zero in, zero out.
        self.assertEqual(dial_response(0.0), 0.0)

    def test_boosts_low_value_reported_as_black(self):
        # brightness_scale=55 (of 255) was reported as indistinguishable
        # from black under a plain linear mapping. The corrected curve
        # must lift this well above a "basically invisible" fraction.
        low = 55 / 255
        self.assertGreater(dial_response(low), 0.4)

    def test_boosts_midrange_relative_to_linear(self):
        self.assertGreater(dial_response(0.5), 0.5)

    def test_matches_configured_gamma(self):
        self.assertAlmostEqual(dial_response(0.5), 0.5 ** (1.0 / GAMMA))

    def test_monotonically_increasing(self):
        samples = [i / 100 for i in range(101)]
        outputs = [dial_response(s) for s in samples]
        self.assertEqual(outputs, sorted(outputs))

    def test_inverse_of_apply_gamma(self):
        for x in (0.1, 0.3, 0.5, 0.7, 0.9):
            self.assertAlmostEqual(dial_response(apply_gamma(x)), x)
            self.assertAlmostEqual(apply_gamma(dial_response(x)), x)


# Mirrors kernel/steamos_wled.c's sw_probe() exactly: only these three
# fields are explicitly initialized (enabled=1, effect_index=MANUAL,
# brightness_scale=255) - everything else starts at 0 via
# devm_kzalloc and stays there until something writes to it. If the
# kernel side ever changes what it initializes, this fixture must be
# updated to match, or these tests stop meaning anything.
KERNEL_PROBE_DEFAULTS = {
    "enabled": 1,
    "effect_index": EFFECT_MANUAL,
    "delay": 0,
    "breath_offset": 0,
    "breath_level": 0,
    "patrol_num": 0,
    "color_shift": 0,
    "brightness_scale": 255,
}

NUM_LEDS = 18
WHITE = [(255, 255, 255)] * NUM_LEDS


def kernel_default_header(**overrides):
    """A header dict matching a freshly-probed kernel module (see
    KERNEL_PROBE_DEFAULTS) with specific fields overridden for a test."""
    header = dict(KERNEL_PROBE_DEFAULTS)
    header.update(overrides)
    return header


def is_all_black(frame):
    return all(c == (0, 0, 0) for c in frame)


def any_frame_visible(renderer, header, rgb, num_samples=53, max_elapsed=30.7):
    """Samples frame_at() across a generous, deliberately non-round
    time window (53 samples, 30.7s) so the sampling can't accidentally
    alias with a renderer's own period/speed and always land on the
    same phase - and returns whether ANY sample shows a lit pixel. This
    is a coarse "does this ever render something visible" check, not an
    exhaustive proof, which is all that's needed to catch a renderer
    that's gone permanently black."""
    for i in range(num_samples):
        elapsed = i * max_elapsed / num_samples
        if not is_all_black(renderer.frame_at(header, rgb, elapsed)):
            return True
    return False


class TestBreathRendererFrames(unittest.TestCase):
    def setUp(self):
        self.renderer = BreathRenderer(sender=None, num_leds=NUM_LEDS)

    def test_fresh_kernel_state_is_visible(self):
        """Regression guard: breath_level=0 in a freshly-probed module
        means "never touched", not "user wants zero peak" - this must
        NOT render permanently black."""
        header = kernel_default_header()
        self.assertTrue(any_frame_visible(self.renderer, header, WHITE))

    def test_brightness_scale_zero_is_honored_as_off(self):
        """Unlike breath_level, brightness_scale=0 is always a
        deliberate write (the kernel initializes it to 255), so this
        one really must render fully black."""
        header = kernel_default_header(brightness_scale=0)
        self.assertFalse(any_frame_visible(self.renderer, header, WHITE))


class TestPatrolRendererFrames(unittest.TestCase):
    def setUp(self):
        self.renderer = PatrolRenderer(sender=None, num_leds=NUM_LEDS)

    def test_fresh_kernel_state_is_visible(self):
        """Regression guard: patrol_num=0 in a freshly-probed module
        means "never touched", not "user wants zero width" - this must
        still render a visible pulse somewhere in its sweep."""
        header = kernel_default_header()
        self.assertTrue(any_frame_visible(self.renderer, header, WHITE))

    def test_brightness_scale_zero_is_honored_as_off(self):
        header = kernel_default_header(brightness_scale=0)
        self.assertFalse(any_frame_visible(self.renderer, header, WHITE))


class TestRainbowRendererFrames(unittest.TestCase):
    def setUp(self):
        self.renderer = RainbowRenderer(sender=None, num_leds=NUM_LEDS)

    def test_fresh_kernel_state_is_visible(self):
        header = kernel_default_header()
        self.assertTrue(any_frame_visible(self.renderer, header, WHITE))

    def test_brightness_scale_zero_is_honored_as_off(self):
        header = kernel_default_header(brightness_scale=0)
        self.assertFalse(any_frame_visible(self.renderer, header, WHITE))


if __name__ == "__main__":
    unittest.main()
